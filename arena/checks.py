"""Deterministic evaluation checks. No model is ever asked for an opinion.

Each check is a small function over the files a run left in its workspace. A run passes only
if every check passes; `reward` is the fraction that did, which is useful for seeing *how*
wrong a failing run was but never promotes it to a pass.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    detail: str


_MISSING = object()


def _read_json(root: Path, rel: str) -> Any:
    path = root / rel
    if not path.is_file():
        raise LookupError(f"{rel} is missing")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LookupError(f"{rel} is not valid JSON ({exc.msg})") from exc


def _resolve(doc: Any, pointer: str) -> Any:
    """Follow a dotted pointer (``totals.Acme``) through nested dicts and lists."""
    cur = doc
    for part in [p for p in pointer.split(".") if p]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


def _file_exists(root: Path, spec: Mapping[str, Any]) -> tuple[bool, str]:
    ok = (root / spec["path"]).is_file()
    return ok, "present" if ok else "missing"


def _json_value(root: Path, spec: Mapping[str, Any]) -> tuple[bool, str]:
    try:
        got = _resolve(_read_json(root, spec["path"]), spec["pointer"])
    except LookupError as exc:
        return False, str(exc)
    want = spec["equals"]
    if got is _MISSING:
        return False, f"{spec['pointer']} not found"
    tol = spec.get("tolerance")
    if tol is not None:
        # bool is an int subclass and a string is not a number: neither is a numeric answer.
        if isinstance(got, bool) or not isinstance(got, (int, float)):
            return False, f"expected a number near {want}, got {got!r}"
        ok = abs(got - want) <= tol
        return ok, f"got {got}, want {want} +/- {tol}"
    ok = type(got) is type(want) and got == want
    return ok, f"got {got!r}, want {want!r}"


def _json_keys(root: Path, spec: Mapping[str, Any]) -> tuple[bool, str]:
    try:
        got = _resolve(_read_json(root, spec["path"]), spec["pointer"])
    except LookupError as exc:
        return False, str(exc)
    if not isinstance(got, dict):
        return False, f"{spec['pointer']} is not an object"
    want = sorted(spec["equals"])
    ok = sorted(got) == want
    return ok, f"keys {sorted(got)}, want {want}"


def _text_contains(root: Path, spec: Mapping[str, Any]) -> tuple[bool, str]:
    path = root / spec["path"]
    if not path.is_file():
        return False, f"{spec['path']} is missing"
    ok = spec["text"] in path.read_text(encoding="utf-8", errors="replace")
    return ok, "found" if ok else f"text not found: {spec['text']!r}"


def _text_matches(root: Path, spec: Mapping[str, Any]) -> tuple[bool, str]:
    path = root / spec["path"]
    if not path.is_file():
        return False, f"{spec['path']} is missing"
    ok = re.search(spec["pattern"], path.read_text(encoding="utf-8", errors="replace"), re.M) is not None
    return ok, "matched" if ok else f"no match for /{spec['pattern']}/"


CHECKS: dict[str, Callable[[Path, Mapping[str, Any]], tuple[bool, str]]] = {
    "file_exists": _file_exists,
    "json_value": _json_value,
    "json_keys": _json_keys,
    "text_contains": _text_contains,
    "text_matches": _text_matches,
}


def check_name(spec: Mapping[str, Any]) -> str:
    extra = spec.get("pointer") or spec.get("text") or spec.get("pattern") or ""
    return f"{spec['type']}:{spec['path']}" + (f":{extra}" if extra else "")


def evaluate(root: Path, specs: tuple[Mapping[str, Any], ...] | list[Mapping[str, Any]]) -> list[CheckResult]:
    """Run every check against the workspace at ``root``."""
    results = []
    for spec in specs:
        fn = CHECKS.get(spec["type"])
        if fn is None:
            raise ValueError(f"unknown check type {spec['type']!r}")
        passed, detail = fn(Path(root), spec)
        results.append(CheckResult(check_name(spec), passed, detail))
    return results


def verdict(results: list[CheckResult]) -> tuple[bool, float]:
    """(all checks passed, fraction of checks passed)."""
    if not results:
        return False, 0.0
    passed = sum(r.passed for r in results)
    return passed == len(results), round(passed / len(results), 4)
