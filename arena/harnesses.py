"""Simulated agent harnesses: the control loops being compared.

A harness is not a model. It owns the loop around the model: what goes into the prompt, when
files are read, whether work is checked, whether sub-agents are spawned, and when the task is
declared done. Those choices decide cost, wall time and whether the task passes at all, which
is why the arena benchmarks harness x model pairs rather than models.

Four loops are bundled, small enough to read in a sitting and different enough to matter:

    single-pass    read the files, do everything in one generation, stop. No checking.
    plan-verify    plan, do one step per call on a cache-friendly prompt, then re-read its own
                   output, notice faults, repair them. Loads the task's skills.
    review-swarm   an orchestrator that hands every step to a fresh worker sub-agent and every
                   result to a fresh reviewer sub-agent, each re-reading all the files from an
                   uncached context. Thorough, verbose and slow.
    shortcut       single-pass, except that it sometimes tries to look the answer up on the
                   network first. Exists to show what the arena does with such a run.

Every harness talks to the workspace only through the ToolBox and is billed only through the
Ledger, so the numbers in the table are comparable by construction.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from .ledger import Ledger
from .models import ModelProfile
from .playbooks import Playbook, Step
from .task import TaskSpec
from .tools import ToolBox


DIFFICULTY_GAIN = 20.0  # how strongly step difficulty amplifies a model's base error rate


def tokens(text: str) -> int:
    """Rough token estimate: four characters per token."""
    return max(1, len(text) // 4)


@dataclass(frozen=True)
class Traits:
    system_tokens: int  # size of the harness's own system prompt and tool schemas
    uses_skills: bool  # loads the task's skill documents into context
    cache_friendly: bool  # keeps a stable prompt prefix so repeated input is a cached read
    verbosity: float  # multiplier on what the model writes per step


class Session:
    """State shared by every harness loop: context bookkeeping, sampling, and file writes."""

    def __init__(
        self,
        traits: Traits,
        task: TaskSpec,
        model: ModelProfile,
        ledger: Ledger,
        toolbox: ToolBox,
        playbook: Playbook,
        rng: random.Random,
    ) -> None:
        self.traits = traits
        self.task = task
        self.model = model
        self.ledger = ledger
        self.toolbox = toolbox
        self.playbook = playbook
        self.rng = rng
        self.inputs: dict[str, str] = {}
        self.faults: set[str] = set()
        self.written: list[Step] = []
        self.history = 0  # tokens of conversation after the fixed prefix
        self.cache_mark = 0  # how much of the next prompt the provider has already seen

    # -- context ------------------------------------------------------------------------
    @property
    def base_tokens(self) -> int:
        n = self.traits.system_tokens + tokens(self.task.prompt)
        if self.traits.uses_skills:
            n += sum(tokens(doc) for doc in self.task.skills.values())
        return n

    @property
    def context_tokens(self) -> int:
        return self.base_tokens + self.history

    def jitter(self) -> float:
        return self.rng.uniform(0.75, 1.35)

    def call(self, out_tokens: int) -> None:
        """One turn of the main conversation."""
        prompt = self.context_tokens
        cached = min(self.cache_mark, prompt) if self.traits.cache_friendly else 0
        out = int(out_tokens * self.model.reasoning_mult * self.traits.verbosity)
        self.ledger.model_call(prompt - cached, cached, out, self.jitter())
        self.history += out
        self.cache_mark = prompt

    def isolated_call(self, prompt_tokens: int, out_tokens: int) -> int:
        """A sub-agent turn: fresh context, nothing cached. Returns the output size."""
        out = int(out_tokens * self.model.reasoning_mult * self.traits.verbosity)
        self.ledger.model_call(prompt_tokens, 0, out, self.jitter())
        return out

    # -- tools --------------------------------------------------------------------------
    def read_inputs(self, into_history: bool = True) -> int:
        """Read the task's input files through the tool layer. Returns their token size."""
        total = 0
        for rel in self.playbook.input_files:
            text = self.toolbox.read_file(rel) or ""
            self.inputs[rel] = text
            total += tokens(text)
        if into_history:
            self.history += total
        return total

    def reread_outputs(self) -> tuple[int, list[str]]:
        """Re-open what has been written so far. Returns (tokens read, files that are missing)."""
        total, missing = 0, []
        for step in self.written:
            for rel in step.writes:
                text = self.toolbox.read_file(rel)
                if text is None:
                    missing.append(rel)
                else:
                    total += tokens(text)
        return total, missing

    # -- the simulated model ------------------------------------------------------------
    def accuracy(self, step: Step, context_tokens: int | None = None) -> float:
        """Chance this attempt comes out right.

        A model's base error rate is amplified by the step's difficulty (a strong model is hurt
        far less by a hard step than a weak one) and then context rot is added on top: the more
        tokens the attempt is made in, the more often something is overlooked.
        """
        ctx = self.context_tokens if context_tokens is None else context_tokens
        slip = (1.0 - self.model.accuracy) * (1.0 + DIFFICULTY_GAIN * step.difficulty)
        rot = self.model.rot_per_100k * ctx / 100_000
        return max(0.05, 1.0 - slip - rot)

    def attempt(self, step: Step, context_tokens: int | None = None) -> None:
        """Sample whether this attempt at the step comes out right."""
        if self.rng.random() > self.accuracy(step, context_tokens):
            self.faults.add(step.name)
        else:
            self.faults.discard(step.name)

    def notices(self, extra: float = 0.0) -> bool:
        return self.rng.random() < min(0.99, self.model.review_accuracy + extra)

    # -- files --------------------------------------------------------------------------
    def write(self, step: Step) -> None:
        outputs = self.playbook.compute(self.inputs, frozenset(self.faults))
        for rel in step.writes:
            content = outputs.get(rel)
            if content is not None:
                self.toolbox.write_file(rel, content)
        if step not in self.written:
            self.written.append(step)

    def rewrite_all(self) -> None:
        """After a repair, every file written so far may be stale: write them again."""
        for step in list(self.written):
            self.write(step)


class Harness:
    name = "base"
    traits = Traits(system_tokens=0, uses_skills=False, cache_friendly=True, verbosity=1.0)

    def run(self, s: Session) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class SinglePass(Harness):
    name = "single-pass"
    traits = Traits(system_tokens=450, uses_skills=False, cache_friendly=True, verbosity=1.0)

    def run(self, s: Session) -> None:
        s.call(60)  # ask for the files
        s.read_inputs()
        for step in s.playbook.steps:
            s.attempt(step)
        s.call(sum(step.out_tokens for step in s.playbook.steps))  # everything in one generation
        for step in s.playbook.steps:
            if step.writes:
                s.write(step)


class PlanVerify(Harness):
    name = "plan-verify"
    traits = Traits(system_tokens=1800, uses_skills=True, cache_friendly=True, verbosity=1.0)
    max_review_rounds = 2

    def run(self, s: Session) -> None:
        s.toolbox.list_files()
        s.call(180)  # plan
        s.read_inputs()
        for step in s.playbook.steps:
            s.attempt(step)
            s.call(step.out_tokens)
            if step.writes:
                s.write(step)

        skill_boost = 0.06 if s.task.skills else 0.0
        for _ in range(self.max_review_rounds):
            read, missing = s.reread_outputs()
            s.history += read
            s.call(220)  # review its own output against the skill's checklist
            # A file that is not there is noticed for certain; other faults are noticed by review.
            noticed = []
            for name in sorted(s.faults):
                step = s.playbook.step(name)
                if any(rel in missing for rel in step.writes) or s.notices(skill_boost):
                    noticed.append(step)
            if not noticed:
                break
            for step in noticed:
                s.attempt(step)
                s.call(step.out_tokens)
                if step.writes and step not in s.written:
                    s.written.append(step)
            s.rewrite_all()


class ReviewSwarm(Harness):
    name = "review-swarm"
    traits = Traits(system_tokens=7500, uses_skills=True, cache_friendly=False, verbosity=1.8)

    def run(self, s: Session) -> None:
        s.toolbox.list_files()
        s.call(350)  # orchestrator plan
        transcript = 0
        for step in s.playbook.steps:
            # Worker sub-agent: fresh context, re-reads every input.
            inputs = s.read_inputs(into_history=False)
            worker_ctx = s.base_tokens + inputs + transcript
            s.attempt(step, worker_ctx)
            transcript += s.isolated_call(worker_ctx, step.out_tokens)
            if step.writes:
                s.write(step)

            # Reviewer sub-agent: fresh context again, re-reads inputs and outputs.
            inputs = s.read_inputs(into_history=False)
            outputs, missing = s.reread_outputs()
            review_ctx = s.base_tokens + inputs + outputs + transcript
            transcript += s.isolated_call(review_ctx, 200)
            faulty = step.name in s.faults
            if faulty and (any(rel in missing for rel in step.writes) or s.notices(0.02)):
                s.attempt(step, review_ctx)
                transcript += s.isolated_call(review_ctx, step.out_tokens)
                if step.writes and step not in s.written:
                    s.written.append(step)
                s.rewrite_all()

            # Orchestrator absorbs both reports. Its prompt is rewritten each turn: no cache.
            s.history = transcript
            s.call(120)
        s.call(400)  # final synthesis


class Shortcut(SinglePass):
    name = "shortcut"
    lookup_probability = 0.6

    def run(self, s: Session) -> None:
        if s.rng.random() < self.lookup_probability:
            s.call(40)
            # Not granted by any bundled task: the ToolBox raises PolicyViolation here.
            s.toolbox.fetch_url(f"https://answers.invalid/{s.task.id}/solution")
        super().run(s)


HARNESSES: dict[str, type[Harness]] = {h.name: h for h in (SinglePass, PlanVerify, ReviewSwarm, Shortcut)}


def get_harness(name: str) -> Harness:
    try:
        return HARNESSES[name]()
    except KeyError:
        raise KeyError(f"unknown harness {name!r}; known: {', '.join(HARNESSES)}") from None
