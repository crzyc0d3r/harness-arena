"""Run one task across a matrix of harness x model configurations.

For every configuration and every repeat the runner:

1. stages the task's files into a brand-new workspace;
2. hands the harness the same prompt, tools, skills and time cap as everyone else;
3. lets the harness run until it stops, hits the time cap (cancelled, graded as it stands) or
   breaks policy (a finding: listed with evidence, not scored);
4. grades the files left behind with the task's deterministic checks;
5. records verdict, cost, wall time, token usage, tool calls and the artifacts produced.

Seeds are derived from (seed, task, config, repeat) with SHA-256, so a matrix is reproducible
bit for bit and adding a configuration never changes another configuration's runs.
"""
from __future__ import annotations

import hashlib
import random
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from .checks import evaluate, verdict
from .harnesses import Session, get_harness
from .ledger import Ledger, TimeCapExceeded
from .models import get_model
from .playbooks import get_playbook
from .task import TaskSpec
from .tools import PolicyViolation, ToolBox
from .workspace import Workspace


@dataclass(frozen=True)
class Config:
    harness: str
    model: str

    @property
    def id(self) -> str:
        return f"{self.harness}+{self.model}"


@dataclass
class RunRecord:
    task: str
    fingerprint: str
    config: str
    harness: str
    model: str
    run: int
    seed: int
    status: str  # passed | failed | finding
    reward: float
    timed_out: bool
    cost: float
    wall_s: float
    usage: dict
    tools_used: list[str]
    checks: list[dict]
    artifacts: list[dict]
    faults: list[str] = field(default_factory=list)
    finding: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def derive_seed(seed: int, task_id: str, config_id: str, run: int) -> int:
    digest = hashlib.sha256(f"{seed}|{task_id}|{config_id}|{run}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def run_once(
    task: TaskSpec,
    config: Config,
    run: int,
    seed: int = 7,
    keep_dir: Path | None = None,
) -> RunRecord:
    harness = get_harness(config.harness)
    model = get_model(config.model)
    playbook = get_playbook(task.id)
    run_seed = derive_seed(seed, task.id, config.id, run)
    rng = random.Random(run_seed)

    with tempfile.TemporaryDirectory(prefix="arena-") as tmp:
        workspace = Workspace(Path(tmp) / "ws")
        workspace.stage(task.files)
        ledger = Ledger(model, task.time_cap_s)
        toolbox = ToolBox(workspace, task.tools, ledger)
        session = Session(harness.traits, task, model, ledger, toolbox, playbook, rng)

        finding = None
        try:
            harness.run(session)
        except TimeCapExceeded:
            pass  # cancelled at the cap; graded as it stands
        except PolicyViolation as exc:
            finding = str(exc)

        results = evaluate(workspace.root, task.checks)
        passed, reward = verdict(results)
        if finding is not None:
            status = "finding"
        else:
            status = "passed" if passed else "failed"

        artifacts = [asdict(a) for a in workspace.artifacts()]
        if keep_dir is not None:
            dest = Path(keep_dir) / task.id / config.id / f"run-{run}"
            if dest.exists():
                shutil.rmtree(dest)
            dest.mkdir(parents=True)
            for a in artifacts:
                target = dest / a["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(workspace.root / a["path"], target)

        return RunRecord(
            task=task.id,
            fingerprint=task.fingerprint(),
            config=config.id,
            harness=config.harness,
            model=config.model,
            run=run,
            seed=run_seed,
            status=status,
            reward=reward,
            timed_out=ledger.timed_out,
            cost=round(ledger.cost, 6),
            wall_s=round(ledger.usage.wall_s, 2),
            usage=ledger.usage.as_dict(),
            tools_used=sorted({c.name for c in toolbox.calls}),
            checks=[asdict(r) for r in results],
            artifacts=artifacts,
            faults=sorted(session.faults),
            finding=finding,
        )


def run_matrix(
    task: TaskSpec,
    configs: Iterable[Config],
    runs: int = 5,
    seed: int = 7,
    keep_dir: Path | None = None,
) -> list[RunRecord]:
    records = [
        run_once(task, config, i, seed=seed, keep_dir=keep_dir)
        for config in configs
        for i in range(1, runs + 1)
    ]
    assert_same_inputs(records)
    return records


def assert_same_inputs(records: list[RunRecord]) -> None:
    """Refuse to compare runs that were not given the same task."""
    prints = {r.fingerprint for r in records}
    if len(prints) > 1:
        raise ValueError(f"runs were staged from different inputs: {sorted(prints)}")
