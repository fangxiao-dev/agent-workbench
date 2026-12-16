"""Reasoned skip for ordering-only (class B) refusals: --override records a trail escape."""

from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from .attempt_store import _active_trail_rows, _append_trail
from .state_core import StateError

_HINT = '；若只是流程顺序问题，可加 --override "<理由>" 带理由跳过'
_waiver: ContextVar[str | None] = ContextVar("impl_package_ordering_waiver", default=None)


def hint() -> str:
    return _HINT


def trail_escapes(package: Path, attempt: str) -> list[dict[str, Any]]:
    return [
        row for row in _active_trail_rows(package, attempt)
        if str(row.get("kind", "")).lower() == "escape"
    ]


def record_escape(package: Path, summary: dict[str, Any], command: str, gaps: list[str], override: str) -> None:
    if summary["_lifecycle"].frozen:
        raise StateError(
            f"Attempt {summary['attempt']} is frozen by terminal Gate {summary['_lifecycle'].gate_verdict}"
        )
    attempt = summary["attempt"]
    _active_trail_rows(package, attempt)  # corrupt trail is class A: no override
    deviation = f"{command}: " + "; ".join(str(gap) for gap in gaps if str(gap).strip())
    _append_trail(package, attempt, {
        "kind": "escape",
        "subject": "attempt",
        "deviation": deviation,
        "reason": override.strip(),
    })


def apply_override(
    package: Path,
    summary: dict[str, Any],
    override: str | None,
    command: str,
    gaps: list[str],
) -> bool:
    """Record a trail escape when gaps are overridden; False means the caller must reject."""
    if not gaps:
        return True
    reason = override.strip() if isinstance(override, str) else ""
    if not reason:
        return False
    record_escape(package, summary, command, gaps, reason)
    return True


def _tolerant_trail_rows(package: Path, attempt: str) -> list[dict[str, Any]]:
    directory = package / "execution" / attempt
    path = directory / "trail.jsonl"
    sources = sorted(directory.glob("trail.[0-9][0-9][0-9].jsonl")) if directory.is_dir() else []
    sources.append(path)
    rows: list[dict[str, Any]] = []
    for source in sources:
        if not source.is_file():
            continue
        try:
            text = source.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def ordering_waived(package: Path, attempt: str | None, command: str) -> bool:
    """True when an escape for `command` is active in-process or already recorded on the trail."""
    if _waiver.get() == command:
        return True
    if not attempt:
        return False
    prefix = f"{command}:"
    return any(
        str(row.get("kind", "")).lower() == "escape" and str(row.get("deviation", "")).startswith(prefix)
        for row in _tolerant_trail_rows(package, attempt)
    )


@contextmanager
def waiver_scope(command: str):
    token = _waiver.set(command)
    try:
        yield
    finally:
        _waiver.reset(token)
