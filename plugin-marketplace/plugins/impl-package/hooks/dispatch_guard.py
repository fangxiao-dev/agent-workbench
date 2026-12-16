"""Declared admission for a native Claude Agent call, then trail recording after launch."""

from __future__ import annotations

import json
import re
import shlex
import sys
import uuid
from pathlib import Path
from typing import Any


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from impl_package_runtime.cmd_evidence import _assert_mutable  # noqa: E402
from impl_package_runtime.cmd_trail import (  # noqa: E402
    _active_trail_rows,
    _validate_actual_dispatch,
    _validate_dispatch_lease,
    _validate_trail_event,
    command_lease_acquire,
    command_lease_release,
    command_trail_append,
)
from impl_package_runtime.state_core import STATE_PATH, StateError, _load_json, _write_json  # noqa: E402
from impl_package_runtime.validate_state import _validate_state  # noqa: E402


PREFIX = "impl-dispatch:"
DECLARATION_HELP = (
    "Agent prompt must start with one line: "
    "`impl-dispatch: candidate=<id> subject=<ticket:<id>|finding:<id>|attempt> "
    "mode=<investigate|implement|fix|verify> [resources=<key,key>] [override=\"<理由>\"]`"
)
DECLARATION_FIELDS = ("candidate", "subject", "mode")


def parse_declaration(prompt: str) -> dict[str, str]:
    normalized = prompt.lstrip("﻿").replace("\r\n", "\n")
    first = normalized.split("\n", 1)[0].strip()
    if not first.startswith(PREFIX):
        raise StateError(DECLARATION_HELP)
    fields: dict[str, str] = {}
    try:
        tokens = shlex.split(first[len(PREFIX):], posix=True)
    except ValueError as exc:
        raise StateError(f"invalid dispatch declaration quoting: {exc}; {DECLARATION_HELP}") from exc
    for token in tokens:
        key, separator, value = token.partition("=")
        if not separator or not key or not value:
            raise StateError(f"invalid dispatch declaration token {token!r}; {DECLARATION_HELP}")
        if key in fields:
            raise StateError(f"duplicate dispatch declaration field: {key}")
        fields[key] = value
    unknown = sorted(set(fields) - set(DECLARATION_FIELDS) - {"resources", "override"})
    if unknown:
        raise StateError(f"unknown dispatch declaration fields {unknown}; {DECLARATION_HELP}")
    missing = [field for field in DECLARATION_FIELDS if field not in fields]
    if missing:
        raise StateError(f"missing dispatch declaration fields {missing}; {DECLARATION_HELP}")
    return fields


def build_intent(fields: dict[str, str], worker: str) -> dict[str, Any]:
    resources = [item for item in fields.get("resources", "").split(",") if item]
    if "resources" in fields and not resources:
        raise StateError("dispatch declaration resources must list at least one resource key")
    return {
        "kind": "dispatch",
        "subject": fields["subject"],
        "worker": worker,
        "dispatch_id": f"claude-{uuid.uuid4().hex[:16]}",
        "candidate_id": fields["candidate"],
        "mode": fields["mode"],
        "chosen": fields["mode"],
        "resource_keys": resources,
    }


def _preflight(package: Path, intent: dict[str, Any], override: str | None = None) -> str:
    _validate_trail_event(dict(intent), dispatch_preflight=True)
    state = _load_json(package / STATE_PATH)
    summary = _validate_state(package, state, projections=False)
    _assert_mutable(summary)
    attempt = summary["attempt"]
    rows = _active_trail_rows(package, attempt)
    if any(row.get("dispatch_id") == intent["dispatch_id"] for row in rows):
        raise StateError(f"dispatch_id already exists: {intent['dispatch_id']}")
    _validate_dispatch_lease(package, attempt, intent)
    _validate_actual_dispatch(package, intent, rows, summary, override=override)
    return attempt


def _release(package: Path, intent: dict[str, Any], owner_token: str | None) -> None:
    if intent.get("lease_id") and owner_token:
        command_lease_release(package, intent["lease_id"], owner_token)


def admit(pending_path: Path, package: Path, tool_input: dict[str, Any]) -> dict[str, Any]:
    prompt = tool_input.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise StateError("Agent requires a non-empty prompt; " + DECLARATION_HELP)
    worker = tool_input.get("subagent_type")
    if not isinstance(worker, str) or not worker.strip():
        worker = "claude-agent"
    fields = parse_declaration(prompt)
    override = fields.pop("override", None)
    intent = build_intent(fields, worker.strip())
    owner_token: str | None = None
    if intent["resource_keys"]:
        lease = command_lease_acquire(package, intent["resource_keys"], intent["worker"])
        intent["lease_id"] = lease["lease_id"]
        owner_token = lease["owner_token"]
    try:
        attempt = _preflight(package, intent, override)
    except Exception:
        _release(package, intent, owner_token)
        raise
    try:
        _write_json(pending_path, {
            "package": str(package),
            "attempt": attempt,
            "intent": intent,
            "owner_token": owner_token,
        })
    except Exception:
        _release(package, intent, owner_token)
        raise
    return {"attempt": attempt, "dispatch_id": intent["dispatch_id"]}


def finish(pending_path: Path, package: Path, receipt: str | None) -> dict[str, Any]:
    if not pending_path.is_file():
        raise StateError("no pending dispatch record for this Agent call; the dispatch was not admitted")
    record = _load_json(pending_path)
    if record.get("package") != str(package):
        raise StateError("pending dispatch record belongs to a different package")
    intent = record["intent"]
    owner_token = record.get("owner_token")
    if not isinstance(receipt, str) or not receipt.strip():
        _release(package, intent, owner_token)
        pending_path.unlink(missing_ok=True)
        raise StateError("host returned no agent id; dispatch was not recorded and any lease was released")
    event = {**intent, "receipt": receipt.strip(), "outcome": "RUNNING", "returned": False}
    try:
        result = command_trail_append(package, json.dumps(event, ensure_ascii=False), admitted_attempt=record["attempt"])
    except Exception as error:
        _release(package, intent, owner_token)
        pending_path.unlink(missing_ok=True)
        raise StateError(f"host receipt {receipt.strip()} could not be recorded: {error}; any lease was released") from error
    pending_path.unlink(missing_ok=True)
    return result
