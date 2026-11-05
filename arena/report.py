"""Render an arena result as Markdown."""
from __future__ import annotations

from typing import Iterable

from .ranking import ConfigSummary, decide, rank, summarise
from .runner import RunRecord
from .task import TaskSpec


def credits(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 100:
        return f"{value:,.0f}"
    if value >= 1:
        return f"{value:.2f}"
    return f"{value:.3f}"


def seconds(value: float | None) -> str:
    if value is None:
        return "-"
    if value >= 60:
        m, s = divmod(int(round(value)), 60)
        return f"{m}m {s:02d}s"
    return f"{value:.1f}s"


def count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _notes(s: ConfigSummary) -> str:
    notes = []
    if s.timeouts:
        notes.append(f"{s.timeouts} hit the time cap")
    if s.findings:
        notes.append(f"{s.findings} finding{'s' if s.findings != 1 else ''}, not scored")
    return "; ".join(notes)


def table(ranked: list[ConfigSummary]) -> list[str]:
    lines = [
        "| # | Harness | Model | Passed | At least | Gate | Cost / run | Median wall | Tool calls | Calls failed "
        "| Fresh in | Cached in | Output | Notes |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for i, s in enumerate(ranked, 1):
        passed = f"{s.passed}/{s.scored}" if s.scored else "-"
        low = f"{s.pass_rate_low:.0%}" if s.pass_rate_low is not None else "-"
        lines.append(
            f"| {i} | {s.harness} | {s.model} | {passed} | {low} | {'pass' if s.qualified else 'FAIL'} "
            f"| {credits(s.cost_mean)} | {seconds(s.wall_median)} | {s.tool_calls} "
            f"| {s.tool_calls_failed} | {count(s.fresh_in)} | {count(s.cached_in)} "
            f"| {count(s.out)} | {_notes(s)} |"
        )
    return lines


def render(
    task: TaskSpec,
    records: Iterable[RunRecord],
    min_pass_rate: float = 1.0,
    title: str | None = None,
) -> str:
    records = list(records)
    summaries = summarise(records, min_pass_rate)
    ranked = rank(summaries)
    decision = decide(summaries)
    runs = max((s.runs for s in summaries), default=0)

    out = [f"## {title or task.id}: {task.title}", ""]
    out.append(
        f"{len(summaries)} configurations x {runs} runs. Every run was staged from input "
        f"fingerprint `{task.fingerprint()}` with a {task.time_cap_s:.0f}s time cap and graded by "
        f"{len(task.checks)} deterministic checks. Gate: pass rate >= {min_pass_rate:.0%} with every "
        "run scored. 'At least' is the 95% lower bound on the pass rate. Cost is in credits; time "
        "is simulated."
    )
    out.append("")
    out += table(ranked)
    out.append("")

    if decision.winner is None:
        out.append("**No configuration qualified.** Nothing is recommended, whatever it cost.")
    else:
        w = decision.winner
        out.append(
            f"**Pick: {w.harness} + {w.model}** - cheapest configuration that passed the gate "
            f"({credits(w.cost_mean)} credits, {seconds(w.wall_median)} per run)."
        )
        f = decision.fastest
        if f is not None and f.config != w.config:
            out.append(
                f"Fastest that passed: {f.harness} + {f.model} "
                f"({seconds(f.wall_median)}, {credits(f.cost_mean)} credits)."
            )
        if len(decision.frontier) > 1:
            names = ", ".join(f"{s.harness} + {s.model}" for s in decision.frontier)
            out.append(f"Cost/time frontier among qualifiers: {names}.")
        c = decision.cheapest_overall
        if decision.cheapest_is_a_trap and c is not None:
            why = f"it passed {c.passed}/{c.scored}"
            if c.findings:
                why += f" and {c.findings} of its runs were findings"
            out.append(
                f"Cheapest on the board was {c.harness} + {c.model} at {credits(c.cost_mean)} "
                f"credits, but {why}: not eligible."
            )
        qualified = [s for s in ranked if s.qualified]
        if len(qualified) > 1:
            worst = qualified[-1]
            if w.cost_mean and worst.cost_mean:
                out.append(
                    f"Among qualifiers the spread is {worst.cost_mean / w.cost_mean:,.0f}x in cost "
                    f"({credits(w.cost_mean)} to {credits(worst.cost_mean)} credits)."
                )

    findings = [r for r in records if r.status == "finding"]
    if findings:
        out += ["", "Findings (listed, not scored):", ""]
        out += [f"- {r.harness} + {r.model} run {r.run}: {r.finding}" for r in findings]
    return "\n".join(out) + "\n"
