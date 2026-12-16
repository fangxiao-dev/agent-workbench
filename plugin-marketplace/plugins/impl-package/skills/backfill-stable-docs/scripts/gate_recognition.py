#!/usr/bin/env python3
"""Recognize the current readable Gate from the format 3.7 state Gate record."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any


TERMINAL_GATE_VERDICTS = {"pass", "fail", "defer"}
GATE_VERDICTS = TERMINAL_GATE_VERDICTS | {"blocked"}
SUPPORTED_FORMAT_VERSION = "3.7"
STATE_REL = ".impl-package/state.json"
COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _result(
    recognition: str,
    *,
    verdict: str | None = None,
    comparison: str | None = None,
    reason: str | None = None,
    gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "recognition": recognition,
        "verdict": verdict,
        "comparisonCommit": comparison,
        "reason": reason,
        "gate": gate,
    }


def state_gate(state: Any) -> dict[str, Any] | None:
    """Return the Gate record of the current Attempt, or None when unreadable/absent."""
    if not isinstance(state, dict) or state.get("formatVersion") != SUPPORTED_FORMAT_VERSION:
        return None
    attempt = state.get("attempt")
    if not isinstance(attempt, dict) or not isinstance(attempt.get("id"), str):
        return None
    history = state.get("attemptHistory")
    if not isinstance(history, list):
        return None
    for row in history:
        if isinstance(row, dict) and row.get("id") == attempt["id"]:
            gate = row.get("gate")
            return gate if isinstance(gate, dict) else None
    return None


def resolve_gate(package: Path) -> dict[str, Any]:
    state_path = package / STATE_REL
    if not state_path.is_file():
        return _result("none", reason="state.json is absent")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return _result("invalid", reason="state.json is unavailable")
    if not isinstance(state, dict):
        return _result("invalid", reason="state.json is invalid")
    if state.get("formatVersion") != SUPPORTED_FORMAT_VERSION:
        return _result(
            "invalid",
            reason=f"state.json formatVersion {state.get('formatVersion')!r} is not supported (3.7 only)",
        )
    attempt = state.get("attempt")
    history = state.get("attemptHistory")
    if not isinstance(attempt, dict) or not isinstance(attempt.get("id"), str) or not isinstance(history, list):
        return _result("invalid", reason="Current state Attempt is unavailable")
    row = next(
        (item for item in history if isinstance(item, dict) and item.get("id") == attempt["id"]),
        None,
    )
    if row is None:
        return _result("invalid", reason="Current state Attempt is unavailable")
    gate = row.get("gate")
    if gate is None:
        if any(isinstance(item, dict) and item.get("gate") is not None for item in history):
            return _result("none", reason="Gate belongs to a previous Attempt")
        return _result("none", reason="Gate is absent for the current Attempt")
    if not isinstance(gate, dict):
        return _result("invalid", reason="Gate fields are incomplete")
    verdict = gate.get("verdict")
    commit = gate.get("comparisonCommit")
    if verdict not in GATE_VERDICTS or not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        return _result("invalid", reason="Gate fields are incomplete")
    repo = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=package, capture_output=True, text=True, check=False)
    check = subprocess.run(
        ["git", "rev-parse", "--verify", f"{commit}^{{commit}}"],
        cwd=package,
        capture_output=True,
        text=True,
        check=False,
    )
    if repo.returncode or check.returncode:
        return _result(
            "invalid",
            verdict=verdict,
            comparison=commit,
            reason="Comparison commit is not available",
            gate=gate,
        )
    return _result(
        "current",
        verdict=verdict,
        comparison=check.stdout.strip(),
        reason=None,
        gate=gate,
    )
