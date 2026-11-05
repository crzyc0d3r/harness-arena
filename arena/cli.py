"""Command line entry point: `python -m arena ...`."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .harnesses import HARNESSES
from .models import MODELS
from .ranking import decide, rank, summarise
from .report import credits, render, seconds
from .runner import Config, RunRecord, run_matrix
from .task import list_tasks, load_task

DEFAULT_CONFIGS = Path(__file__).resolve().parent.parent / "configs" / "default.json"


def load_configs(path: Path) -> list[Config]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Config(c["harness"], c["model"]) for c in raw["configs"]]


def select_configs(args: argparse.Namespace) -> list[Config]:
    configs = load_configs(args.configs)
    if args.harness:
        wanted = args.harness.split(",")
        configs = [c for c in configs if c.harness in wanted]
    if args.model:
        wanted = args.model.split(",")
        configs = [c for c in configs if c.model in wanted]
    if not configs:
        raise SystemExit("no configuration matches the --harness / --model filters")
    return configs


def cmd_list(_: argparse.Namespace) -> int:
    print("tasks:")
    for task_id in list_tasks():
        task = load_task(task_id)
        print(f"  {task.id:<16} {task.title}  [fingerprint {task.fingerprint()}]")
    print("harnesses:")
    for name, cls in HARNESSES.items():
        t = cls.traits
        print(
            f"  {name:<16} system={t.system_tokens} tok, skills={'yes' if t.uses_skills else 'no'}, "
            f"cache={'yes' if t.cache_friendly else 'no'}, verbosity={t.verbosity}"
        )
    print("models:")
    for m in MODELS.values():
        print(
            f"  {m.id:<16} accuracy={m.accuracy}, review={m.review_accuracy}, "
            f"credits/1M in/cached/out={m.price_in}/{m.price_cached}/{m.price_out}, "
            f"out={m.out_tps} tok/s"
        )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    task_ids = list_tasks() if args.task == "all" else [args.task]
    configs = select_configs(args)
    out_dir = Path(args.out) if args.out else None
    keep = out_dir / "artifacts" if (out_dir and args.keep_artifacts) else None
    picks = []
    for task_id in task_ids:
        task = load_task(task_id)
        records = run_matrix(task, configs, runs=args.runs, seed=args.seed, keep_dir=keep)
        text = render(task, records, args.min_pass_rate)
        print(text)
        decision = decide(summarise(records, args.min_pass_rate))
        picks.append((task.id, decision))
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "task": task.id,
                "fingerprint": task.fingerprint(),
                "seed": args.seed,
                "runs_per_config": args.runs,
                "min_pass_rate": args.min_pass_rate,
                "ranking": [s.as_dict() for s in rank(summarise(records, args.min_pass_rate))],
                "records": [r.as_dict() for r in records],
            }
            (out_dir / f"{task.id}.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            (out_dir / f"{task.id}.md").write_text(text, encoding="utf-8")

    if len(picks) > 1:
        print("## Pick by task\n")
        print("| Task | Cheapest that passed | Fastest that passed |")
        print("|---|---|---|")
        for task_id, d in picks:
            w = f"{d.winner.harness} + {d.winner.model} ({credits(d.winner.cost_mean)} cr)" if d.winner else "none"
            f = f"{d.fastest.harness} + {d.fastest.model} ({seconds(d.fastest.wall_median)})" if d.fastest else "none"
            print(f"| {task_id} | {w} | {f} |")
        print()
    if out_dir:
        print(f"results written to {out_dir}/", file=sys.stderr)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    payload = json.loads(Path(args.results).read_text(encoding="utf-8"))
    task = load_task(payload["task"])
    records = [RunRecord(**r) for r in payload["records"]]
    if task.fingerprint() != payload["fingerprint"]:
        print(
            f"warning: task {task.id} has changed since these results were recorded "
            f"({payload['fingerprint']} -> {task.fingerprint()})",
            file=sys.stderr,
        )
    gate = args.min_pass_rate if args.min_pass_rate is not None else payload.get("min_pass_rate", 1.0)
    print(render(task, records, gate))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="arena", description="Benchmark agent harnesses side by side.")
    p.add_argument("--version", action="version", version=f"arena {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="show bundled tasks, harnesses and models").set_defaults(fn=cmd_list)

    run = sub.add_parser("run", help="run a task across the configuration matrix")
    run.add_argument("--task", default="all", help="task id, task directory, or 'all' (default)")
    run.add_argument("--configs", type=Path, default=DEFAULT_CONFIGS, help="matrix JSON file")
    run.add_argument("--harness", help="keep only these harnesses (comma separated)")
    run.add_argument("--model", help="keep only these models (comma separated)")
    run.add_argument("--runs", type=int, default=5, help="repeats per configuration (default 5)")
    run.add_argument("--seed", type=int, default=7)
    run.add_argument("--min-pass-rate", type=float, default=1.0, help="gate, 0..1 (default 1.0)")
    run.add_argument("--out", help="directory for <task>.json and <task>.md")
    run.add_argument("--keep-artifacts", action="store_true", help="copy each run's files under --out")
    run.set_defaults(fn=cmd_run)

    rep = sub.add_parser("report", help="re-render a saved results file, optionally with another gate")
    rep.add_argument("results", help="path to a <task>.json written by `run --out`")
    rep.add_argument("--min-pass-rate", type=float, default=None)
    rep.set_defaults(fn=cmd_report)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)
