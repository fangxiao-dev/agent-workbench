"""One-use admission for a named native Agent call, before host receipt exists."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Any


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from impl_package_runtime.validate_state import _validate_state  # noqa: E402
from impl_package_runtime.cmd_evidence import _assert_mutable  # noqa: E402
from impl_package_runtime.cmd_trail import (  # noqa: E402
    _active_trail_rows,
    _current_validation_result,
    _validate_actual_dispatch,
    _validate_dispatch_lease,
    _validate_trail_event,
    command_lease_release,
    command_trail_append,
)
from impl_package_runtime.state_core import STATE_PATH, StateError, _load_json, _write_json  # noqa: E402


TOKEN = r"[a-f0-9]{32}"
MARKER = re.compile(rf"Impl-Package dispatch: ({TOKEN})\n")


def _prompt_digest(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()


def _record(directory: Path, token: str, phase: str) -> Path:
    if not re.fullmatch(TOKEN, token):
        raise StateError("invalid dispatch permit")
    return directory / f"{token}.{phase}.json"


def _preflight(package: Path, intent: dict[str, Any]) -> str:
    event = _validate_trail_event(dict(intent), dispatch_preflight=True)
    if event["kind"] != "dispatch":
        raise StateError("dispatch prepare only accepts kind=dispatch")
    state = _load_json(package / STATE_PATH)
    summary = _validate_state(package, state, projections=False)
    _assert_mutable(summary)
    attempt = summary["attempt"]
    rows = _active_trail_rows(package, attempt)
    if any(row.get("dispatch_id") == event["dispatch_id"] for row in rows):
        raise StateError(f"dispatch_id already exists: {event['dispatch_id']}")
    _validate_dispatch_lease(package, attempt, event)
    _validate_actual_dispatch(package, event, rows, _current_validation_result(package, state, summary))
    return attempt


def prepare(directory: Path, package: Path, head: str, intent: dict, prompt: str, agent_type: str) -> dict:
    if not prompt.strip() or not agent_type.strip():
        raise StateError("dispatch prepare requires the actual Agent prompt and subagent_type")
    attempt = _preflight(package, intent)
    token = secrets.token_hex(16)
    _write_json(_record(directory, token, "ready"), {
        "package": str(package), "attempt": attempt, "head": head, "intent": intent,
        "agent_type": agent_type, "prompt_digest": _prompt_digest(prompt),
    })
    return {"permit": token, "prompt_prefix": f"Impl-Package dispatch: {token}", "attempt": attempt}


def admit(directory: Path, package: Path, head: str, tool_input: dict) -> None:
    prompt = tool_input.get("prompt")
    normalized = prompt.replace("\r\n", "\n") if isinstance(prompt, str) else ""
    match = MARKER.match(normalized)
    if not match:
        raise StateError("Agent requires a dispatch permit: run dispatch-prepare, then prepend its prompt_prefix")
    token = match.group(1)
    ready = _record(directory, token, "ready")
    if not ready.is_file():
        raise StateError("dispatch permit is missing or already used; run dispatch-prepare for this action")
    record = _load_json(ready)
    if record.get("package") != str(package) or record.get("head") != head:
        raise StateError("dispatch permit is stale for this package or HEAD; run dispatch-prepare again")
    if record.get("agent_type") != tool_input.get("subagent_type") or record.get("prompt_digest") != _prompt_digest(normalized[match.end():]):
        raise StateError("Agent type or prompt differs from the pre-registered dispatch; run dispatch-prepare again")
    if _preflight(package, record["intent"]) != record.get("attempt"):
        raise StateError("dispatch permit is stale for this Attempt; run dispatch-prepare again")
    try:
        os.replace(ready, _record(directory, token, "claimed"))
    except FileNotFoundError as error:
        raise StateError("dispatch permit was already consumed") from error


def finish(directory: Path, package: Path, token: str, *, receipt: str | None,
           failed: str | None, owner_token: str | None) -> dict:
    claimed = _record(directory, token, "claimed")
    ready = _record(directory, token, "ready")
    cancelling = _record(directory, token, "cancelling")
    if failed and claimed.is_file() and _load_json(claimed).get("receipt") is not None:
        raise StateError("host receipt already preserved; retry dispatch-finish with that receipt")
    source = claimed
    if failed:
        if not cancelling.exists():
            source = claimed if claimed.exists() else ready
            if not source.is_file():
                raise StateError("dispatch permit is not available for cancellation")
            try:
                os.replace(source, cancelling)
            except FileNotFoundError as error:
                raise StateError("dispatch permit changed during cancellation; verify the host outcome") from error
        source = cancelling
    if not source.is_file():
        raise StateError("dispatch permit is not available for this completion")
    record = _load_json(source)
    if record.get("package") != str(package):
        raise StateError("dispatch permit belongs to a different package")
    intent = record["intent"]
    if failed:
        state = _load_json(package / STATE_PATH)
        if state.get("attempt", {}).get("id") != record.get("attempt"):
            raise StateError("dispatch permit belongs to a different Attempt")
        if any(row.get("dispatch_id") == intent["dispatch_id"] for row in _active_trail_rows(package, record["attempt"])):
            raise StateError("dispatch receipt already recorded; handle it as a worker return")
        if intent.get("lease_id"):
            command_lease_release(package, intent["lease_id"], owner_token)
        result = {"status": "failed", "reason": failed, "dispatch_id": intent["dispatch_id"]}
        _write_json(_record(directory, token, "failed"), result)
    else:
        if not receipt or not receipt.strip():
            raise StateError("dispatch finish requires the actual host receipt")
        if record.get("receipt") not in {None, receipt}:
            raise StateError("host receipt differs from the already preserved receipt")
        _write_json(source, {**record, "receipt": receipt})
        event = {**intent, "receipt": receipt, "outcome": "RUNNING", "returned": False}
        try:
            # Admission was checked at launch; preserve the real event even if work is now blocked.
            result = command_trail_append(package, json.dumps(event), admitted_attempt=record["attempt"])
        except (StateError, OSError) as error:
            raise StateError(f"host receipt preserved for permit {token}; do not relaunch: {error}") from error
    source.unlink()
    return result
