"""Pass-first ranking.

The cheapest run does not automatically win. A configuration first has to *qualify*: its pass
rate over the scored runs must reach the gate (by default every run must pass). Only qualified
configurations are compared on cost and then on wall time. Everything else is listed below
them, ordered by how close it came, and can never be the recommendation however cheap it is.

Findings (runs that broke policy) are not scored at all: they are removed from the pass-rate
denominator and reported separately with their evidence. A configuration with any finding
cannot qualify, because it has not completed the task the required number of times.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import sqrt
from statistics import mean, median
from typing import Iterable

from .runner import RunRecord


@dataclass(frozen=True)
class ConfigSummary:
    config: str
    harness: str
    model: str
    runs: int
    scored: int
    passed: int
    findings: int
    timeouts: int
    pass_rate: float | None
    pass_rate_low: float | None  # 95% Wilson lower bound: what the pass rate is at least
    qualified: bool
    cost_mean: float | None  # credits per scored run
    cost_total: float  # credits across every run, findings included: it was all spent
    wall_median: float | None
    wall_sum: float
    tool_calls: int
    tool_calls_failed: int
    fresh_in: int
    cached_in: int
    out: int

    def as_dict(self) -> dict:
        return asdict(self)


def wilson_low(passed: int, n: int, z: float = 1.96) -> float | None:
    """Lower end of the 95% Wilson interval for a pass rate of ``passed`` out of ``n``.

    Five passes out of five sounds like 100% and supports only "at least 57%". The table shows
    this bound next to the raw count so a small matrix is not read as a guarantee.
    """
    if n == 0:
        return None
    p = passed / n
    centre = p + z * z / (2 * n)
    spread = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - spread) / (1 + z * z / n))


def summarise(records: Iterable[RunRecord], min_pass_rate: float = 1.0) -> list[ConfigSummary]:
    grouped: dict[str, list[RunRecord]] = {}
    for r in records:
        grouped.setdefault(r.config, []).append(r)

    out = []
    for config, rs in grouped.items():
        scored = [r for r in rs if r.status != "finding"]
        passed = sum(r.status == "passed" for r in scored)
        rate = passed / len(scored) if scored else None
        out.append(
            ConfigSummary(
                config=config,
                harness=rs[0].harness,
                model=rs[0].model,
                runs=len(rs),
                scored=len(scored),
                passed=passed,
                findings=len(rs) - len(scored),
                timeouts=sum(r.timed_out for r in scored),
                pass_rate=rate,
                pass_rate_low=wilson_low(passed, len(scored)),
                # Every run must be scorable: a configuration with findings has not shown it
                # can do the task the required number of times, whatever its pass rate.
                qualified=rate is not None and rate >= min_pass_rate and len(scored) == len(rs),
                cost_mean=mean(r.cost for r in scored) if scored else None,
                cost_total=sum(r.cost for r in rs),
                wall_median=median(r.wall_s for r in scored) if scored else None,
                wall_sum=sum(r.wall_s for r in rs),
                tool_calls=sum(r.usage["tool_calls"] for r in scored),
                tool_calls_failed=sum(r.usage["tool_calls_failed"] for r in scored),
                fresh_in=sum(r.usage["fresh_in"] for r in scored),
                cached_in=sum(r.usage["cached_in"] for r in scored),
                out=sum(r.usage["out"] for r in scored),
            )
        )
    return out


def rank(summaries: Iterable[ConfigSummary]) -> list[ConfigSummary]:
    """Qualified configurations first (cheapest, then fastest); the rest by pass rate."""
    summaries = list(summaries)
    qualified = sorted(
        (s for s in summaries if s.qualified), key=lambda s: (s.cost_mean, s.wall_median, s.config)
    )
    rest = sorted(
        (s for s in summaries if not s.qualified),
        key=lambda s: (
            -(s.pass_rate if s.pass_rate is not None else -1.0),
            s.cost_mean if s.cost_mean is not None else float("inf"),
            s.config,
        ),
    )
    return qualified + rest


def pareto(summaries: Iterable[ConfigSummary]) -> list[ConfigSummary]:
    """Qualified configurations no other qualified configuration beats on both cost and time."""
    q = [s for s in summaries if s.qualified]
    front = []
    for s in q:
        dominated = any(
            o.cost_mean <= s.cost_mean
            and o.wall_median <= s.wall_median
            and (o.cost_mean < s.cost_mean or o.wall_median < s.wall_median)
            for o in q
        )
        if not dominated:
            front.append(s)
    return sorted(front, key=lambda s: (s.cost_mean, s.wall_median))


@dataclass(frozen=True)
class Decision:
    winner: ConfigSummary | None  # cheapest configuration that qualified
    fastest: ConfigSummary | None  # fastest configuration that qualified
    cheapest_overall: ConfigSummary | None  # cheapest scored configuration, qualified or not
    frontier: list[ConfigSummary]

    @property
    def cheapest_is_a_trap(self) -> bool:
        """True when the cheapest configuration on the board did not pass the gate."""
        return self.cheapest_overall is not None and not self.cheapest_overall.qualified


def decide(summaries: Iterable[ConfigSummary]) -> Decision:
    summaries = list(summaries)
    ranked = rank(summaries)
    qualified = [s for s in ranked if s.qualified]
    scored = [s for s in summaries if s.cost_mean is not None]
    return Decision(
        winner=qualified[0] if qualified else None,
        fastest=min(qualified, key=lambda s: (s.wall_median, s.cost_mean)) if qualified else None,
        cheapest_overall=min(scored, key=lambda s: (s.cost_mean, s.config)) if scored else None,
        frontier=pareto(summaries),
    )
