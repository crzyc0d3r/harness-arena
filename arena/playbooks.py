"""Simulation-side knowledge of how each bundled task is solved, and how it goes wrong.

A real arena would put a real model behind each harness. To stay offline and reproducible,
the simulated model works from a *playbook*: an ordered list of steps, each with the specific
mistake a model tends to make there (keeping cancelled orders, counting retries twice, ...).
The harness decides when a step is attempted, reviewed or redone; the model profile and the
context it is working in decide whether the attempt comes out right; the playbook turns the
resulting set of faults into the actual file contents, which the harness then writes through
the tool layer.

Playbooks are never part of what a configuration is given (that is `TaskSpec`) and never part
of grading (that is `checks.py`). The grader only ever sees files.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import Callable, Mapping


@dataclass(frozen=True)
class Step:
    name: str
    difficulty: float  # extra chance of a mistake on this step, on top of the model's own
    out_tokens: int  # tokens a model spends producing this step
    fault: str  # what the mistake looks like
    writes: tuple[str, ...] = ()  # files this step is responsible for writing


@dataclass(frozen=True)
class Playbook:
    task_id: str
    input_files: tuple[str, ...]
    steps: tuple[Step, ...]
    compute: Callable[[Mapping[str, str], frozenset], dict]
    """compute(inputs, faults) -> {path: content or None}. None means the file is not written."""

    def step(self, name: str) -> Step:
        return next(s for s in self.steps if s.name == name)


# --------------------------------------------------------------------------- invoice-rollup


def _invoice_compute(inputs: Mapping[str, str], faults: frozenset) -> dict:
    rows = list(csv.DictReader(io.StringIO(inputs["orders.csv"])))
    rates = json.loads(inputs["rates.json"])["to_usd"]

    if "filter_cancelled" not in faults:
        rows = [r for r in rows if r["status"] != "cancelled"]
    if "aggregate" in faults:  # off-by-one: the last row never makes it into the sum
        rows = rows[:-1]

    totals: dict[str, float] = {}
    for r in rows:
        rate = 1.0 if "convert_currency" in faults else rates[r["currency"]]
        totals[r["customer"]] = totals.get(r["customer"], 0.0) + float(r["amount"]) * rate

    if "write_summary" in faults:  # rounds to whole units instead of cents
        shown = {k: float(round(v)) for k, v in sorted(totals.items())}
    else:
        shown = {k: round(v, 2) for k, v in sorted(totals.items())}
    summary = {"currency": "USD", "order_count": len(rows), "totals": shown}

    if "write_report" in faults:  # names the first customer in the table, not the largest
        top = sorted(shown)[0]
    else:
        top = max(shown, key=lambda k: shown[k])
    lines = ["# Invoice rollup", "", f"Top customer: {top} (USD {shown[top]:.2f})", ""]
    lines += [f"- {name}: USD {value:.2f}" for name, value in shown.items()]
    return {
        "summary.json": json.dumps(summary, indent=2) + "\n",
        "report.md": "\n".join(lines) + "\n",
    }


INVOICE_ROLLUP = Playbook(
    task_id="invoice-rollup",
    input_files=("orders.csv", "rates.json"),
    steps=(
        Step("filter_cancelled", 0.03, 120, "keeps cancelled orders in the totals"),
        Step("convert_currency", 0.05, 180, "adds mixed currencies without converting"),
        Step("aggregate", 0.02, 150, "drops the last order (off-by-one)"),
        Step("write_summary", 0.02, 220, "rounds totals to whole units", writes=("summary.json",)),
        Step("write_report", 0.03, 160, "names the wrong top customer", writes=("report.md",)),
    ),
    compute=_invoice_compute,
)


# ------------------------------------------------------------------------------- log-triage


def _log_compute(inputs: Mapping[str, str], faults: frozenset) -> dict:
    owners = {k: v["owner"] for k, v in json.loads(inputs["services.json"]).items()}
    counted_levels = {"ERROR", "WARN"} if "parse_levels" in faults else {"ERROR"}

    seen: set[str] = set()
    counts: dict[str, int] = {}
    for line in inputs["app.log"].splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        stamp, level, service, req = parts[:4]
        hour = stamp[11:13]
        if "window_filter" not in faults and hour != "02":
            continue
        if level not in counted_levels:
            continue
        if "dedupe_retries" not in faults:
            if req in seen:
                continue
            seen.add(req)
        counts[service] = counts.get(service, 0) + 1

    services = {}
    for name in sorted(counts):
        errors: object = str(counts[name]) if "write_incidents" in faults else counts[name]
        owner = name if "map_owners" in faults else owners[name]
        services[name] = {"errors": errors, "owner": owner}
    incidents = {
        "window": {"start": "02:00", "end": "03:00"},
        "total_errors": sum(counts.values()),
        "services": services,
    }

    worst = max(counts, key=lambda k: (counts[k], k)) if counts else ""
    oncall = None
    if "write_oncall" not in faults and worst:  # the fault: the hand-off note is never written
        lines = [
            "# Incident summary",
            "",
            f"Page: {services[worst]['owner']} ({worst}, {counts[worst]} errors)",
            "",
        ]
        lines += [f"- {n}: {counts[n]} errors" for n in sorted(counts, key=lambda k: -counts[k])]
        oncall = "\n".join(lines) + "\n"
    return {"incidents.json": json.dumps(incidents, indent=2) + "\n", "oncall.md": oncall}


LOG_TRIAGE = Playbook(
    task_id="log-triage",
    input_files=("app.log", "services.json"),
    steps=(
        Step("window_filter", 0.04, 160, "counts lines outside the incident window"),
        Step("parse_levels", 0.03, 140, "counts WARN lines as errors"),
        Step("dedupe_retries", 0.08, 260, "counts every retry of a request"),
        Step("map_owners", 0.03, 130, "uses the service name as its owner"),
        Step("write_incidents", 0.02, 320, "writes counts as strings", writes=("incidents.json",)),
        Step("write_oncall", 0.03, 180, "never writes the hand-off note", writes=("oncall.md",)),
    ),
    compute=_log_compute,
)


PLAYBOOKS: dict[str, Playbook] = {p.task_id: p for p in (INVOICE_ROLLUP, LOG_TRIAGE)}


def get_playbook(task_id: str) -> Playbook:
    try:
        return PLAYBOOKS[task_id]
    except KeyError:
        raise KeyError(
            f"no playbook for task {task_id!r}: the simulated model only knows the bundled tasks "
            f"({', '.join(PLAYBOOKS)}). Add a playbook, or plug in a real harness adapter."
        ) from None
