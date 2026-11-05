"""Task specification: the one thing every configuration receives unchanged.

A task is a directory:

    tasks/<id>/task.json     prompt, allowed tools, skills, time cap, evaluation checks
    tasks/<id>/files/        files staged into every run's workspace
    tasks/<id>/skills/       skill documents offered to every harness

`TaskSpec.fingerprint()` hashes all of it. The runner stamps the fingerprint on every run
record and refuses to rank a matrix whose records disagree, which is how the arena backs the
claim that the runtime is the only thing that changed.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

TASKS_DIR = Path(__file__).resolve().parent.parent / "tasks"


@dataclass(frozen=True)
class TaskSpec:
    id: str
    title: str
    prompt: str
    tools: tuple[str, ...]
    skills: Mapping[str, str]  # skill name -> document text
    files: Mapping[str, bytes]  # workspace-relative path -> content
    checks: tuple[Mapping[str, Any], ...]
    time_cap_s: float

    def fingerprint(self) -> str:
        """Stable hash of everything a configuration is given and graded against."""
        h = hashlib.sha256()

        def feed(label: str, payload: bytes) -> None:
            h.update(label.encode())
            h.update(len(payload).to_bytes(8, "big"))
            h.update(payload)

        feed("prompt", self.prompt.encode())
        feed("tools", json.dumps(sorted(self.tools)).encode())
        feed("time_cap", repr(float(self.time_cap_s)).encode())
        for name in sorted(self.skills):
            feed("skill:" + name, self.skills[name].encode())
        for path in sorted(self.files):
            feed("file:" + path, self.files[path])
        feed("checks", json.dumps(list(self.checks), sort_keys=True).encode())
        return h.hexdigest()[:16]


def load_task(task_id_or_path: str, tasks_dir: Path = TASKS_DIR) -> TaskSpec:
    """Load a task by id (looked up under ``tasks/``) or by directory path."""
    root = Path(task_id_or_path)
    if not (root / "task.json").is_file():
        root = tasks_dir / task_id_or_path
    spec_path = root / "task.json"
    if not spec_path.is_file():
        raise FileNotFoundError(f"no task.json for task {task_id_or_path!r} (looked in {root})")
    raw = json.loads(spec_path.read_text(encoding="utf-8"))

    files: dict[str, bytes] = {}
    files_root = root / "files"
    if files_root.is_dir():
        for p in sorted(files_root.rglob("*")):
            if p.is_file():
                files[p.relative_to(files_root).as_posix()] = p.read_bytes()

    skills: dict[str, str] = {}
    for rel in raw.get("skills", []):
        skill_path = root / rel
        skills[skill_path.stem] = skill_path.read_text(encoding="utf-8")

    return TaskSpec(
        id=raw["id"],
        title=raw.get("title", raw["id"]),
        prompt=raw["prompt"],
        tools=tuple(raw["tools"]),
        skills=skills,
        files=files,
        checks=tuple(raw["checks"]),
        time_cap_s=float(raw["time_cap_s"]),
    )


def list_tasks(tasks_dir: Path = TASKS_DIR) -> list[str]:
    return sorted(p.parent.name for p in tasks_dir.glob("*/task.json"))
