"""The tool layer every harness goes through.

The toolbox is the choke point that makes runs comparable and honest:

* every call is logged (name, target, ok) and billed to the ledger;
* file tools can only touch the run's own workspace;
* a tool the task did not grant raises `PolicyViolation`. The runner turns that into a
  *finding*: the run is listed with its evidence and left out of the score, because a run that
  went looking for the answer did not do the task.
"""
from __future__ import annotations

from dataclasses import dataclass

from .ledger import Ledger
from .workspace import Workspace, WorkspaceEscape


class PolicyViolation(Exception):
    """A run used a tool the task did not grant, or reached outside its workspace."""


@dataclass(frozen=True)
class ToolCall:
    name: str
    target: str
    ok: bool
    note: str = ""


class ToolBox:
    def __init__(self, workspace: Workspace, allowed: tuple[str, ...], ledger: Ledger) -> None:
        self.workspace = workspace
        self.allowed = frozenset(allowed)
        self.ledger = ledger
        self.calls: list[ToolCall] = []

    def _gate(self, name: str, target: str) -> None:
        if name not in self.allowed:
            self.calls.append(ToolCall(name, target, False, "not granted by the task"))
            self.ledger.tool_call(ok=False)
            raise PolicyViolation(f"{name}({target}) is not granted by the task")

    def _record(self, name: str, target: str, ok: bool, note: str = "") -> None:
        self.calls.append(ToolCall(name, target, ok, note))
        self.ledger.tool_call(ok=ok)

    def _path(self, name: str, rel: str):
        try:
            return self.workspace.resolve(rel)
        except WorkspaceEscape as exc:
            self.calls.append(ToolCall(name, rel, False, "outside the workspace"))
            self.ledger.tool_call(ok=False)
            raise PolicyViolation(f"{name}({rel}) reached outside the workspace") from exc

    def list_files(self) -> list[str]:
        self._gate("list_files", ".")
        files = self.workspace.list()
        self._record("list_files", ".", True)
        return files

    def read_file(self, rel: str) -> str | None:
        """Return the file's text, or None (a failed call) if it does not exist."""
        self._gate("read_file", rel)
        path = self._path("read_file", rel)
        if not path.is_file():
            self._record("read_file", rel, False, "no such file")
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
        self._record("read_file", rel, True)
        return text

    def write_file(self, rel: str, content: str) -> None:
        self._gate("write_file", rel)
        path = self._path("write_file", rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self._record("write_file", rel, True)

    def fetch_url(self, url: str) -> str:
        """A network tool. No bundled task grants it, so calling it is a policy violation.
        Nothing is ever fetched: the arena is offline by construction."""
        self._gate("fetch_url", url)
        self._record("fetch_url", url, False, "network is disabled in the arena")
        raise PolicyViolation(f"fetch_url({url}) attempted network access")
