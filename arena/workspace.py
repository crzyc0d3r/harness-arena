"""An isolated workspace per run: staged inputs in, artifacts out, nothing reachable outside."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Mapping


class WorkspaceEscape(Exception):
    """A path tried to leave the workspace."""


@dataclass(frozen=True)
class Artifact:
    path: str
    bytes: int
    sha256: str
    change: str  # "created" or "modified"


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._staged: dict[str, str] = {}

    def stage(self, files: Mapping[str, bytes]) -> None:
        """Copy the task's files in and remember their hashes as the 'before' picture."""
        for rel, data in files.items():
            target = self.resolve(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self._staged[PurePosixPath(rel).as_posix()] = _digest(data)

    def resolve(self, rel: str) -> Path:
        """Map a workspace-relative path to a real one, refusing anything that escapes."""
        pure = PurePosixPath(str(rel).replace("\\", "/"))
        if pure.is_absolute() or ".." in pure.parts or (pure.parts and ":" in pure.parts[0]):
            raise WorkspaceEscape(f"path outside the workspace: {rel}")
        target = (self.root / Path(*pure.parts)).resolve()
        if target != self.root and self.root not in target.parents:
            raise WorkspaceEscape(f"path outside the workspace: {rel}")
        return target

    def list(self) -> list[str]:
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file())

    def artifacts(self) -> list[Artifact]:
        """Files the run created or changed, relative to what was staged."""
        out = []
        for rel in self.list():
            data = (self.root / rel).read_bytes()
            sha = _digest(data)
            before = self._staged.get(rel)
            if before is None:
                out.append(Artifact(rel, len(data), sha, "created"))
            elif before != sha:
                out.append(Artifact(rel, len(data), sha, "modified"))
        return out
