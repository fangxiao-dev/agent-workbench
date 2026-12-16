"""Record how the parent's state-changing command relates to the suggested next step.

Record only: nothing here feeds `derive_next` or changes what a command does.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

from review_commands import find_finding, open_defaults, require_latest_group, triage_round
from review_ledger import validate_ledger_path
from review_next import derive_next
from review_state import (
    build_report_facts,
    chain_view,
    load,
    save,
    state_path,
)

DEVIATION_HINT = "本步偏离建议；以后偏离时可加 --reason 说明"


def signature(ledger: Path, raw: dict) -> dict:
    """One action with the executor's defaults filled in; offered and actual commands share this."""
    if raw["command"] == "open":
        group, phase, succeeds, tracks = open_defaults(
            ledger, raw.get("group"), raw.get("phase"), raw.get("succeeds"), raw.get("track"))
        value = {"command": "open", "group": group, "phase": phase, "succeeds": succeeds,
                 "tracks": sorted(spec.partition("=")[0].strip() for spec in tracks)}
    elif raw["command"] == "triage":
        action = raw["action"]
        group = require_latest_group(ledger, raw.get("group"))
        value = {"command": f"triage {action}", "group": group}
        if action in ("add", "done", "verify"):
            number = raw.get("round")
            if number is None:
                finding = find_finding(ledger, group, raw.get("id"))[2] if action == "verify" else None
                number = triage_round(ledger, group, action, None, finding)["round"]
            value["round"] = number
        if action != "done":
            value["id"] = (raw.get("id") or "").strip() or None
        if action == "add":
            value["candidate"] = raw.get("candidate")
        if action == "fixed":
            value["self-verified"] = bool(raw.get("self_verified"))
    else:
        value = {"command": raw["command"], "apply": bool(raw.get("apply"))}
    return {key: item for key, item in value.items() if item is not None and item is not False}


def _classify(args) -> dict:
    ledger = validate_ledger_path(args.ledger, args.package)
    rounds, findings, done = chain_view(ledger)
    actions: dict = {}
    decision = derive_next(ledger, rounds, findings, build_report_facts(ledger, rounds), done, actions)
    action = signature(ledger, vars(args))
    offered = signature(ledger, actions[decision["next"]]) if decision["next"] else None
    if action == offered:
        choice = "next"
    elif any(action == signature(ledger, actions[line]) for line in decision["alternatives"] or []):
        choice = "alternative"
    else:
        choice = "deviation"
    row = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "state": decision["state"],
           "group": decision["group"], "action": action, "choice": choice, "offeredNext": offered}
    reason = (getattr(args, "reason", None) or "").strip()
    override = (getattr(args, "override", None) or "").strip()
    if reason:
        row["reason"] = reason
    if override:
        row["override"] = override
        row.setdefault("reason", override)
    return {"ledger": ledger, "row": row}


def snapshot_decision(args) -> dict | None:
    """Classify before anything is written; None for commands that are not recorded."""
    if not (
        args.command in ("open", "triage")
        or (args.command == "export" and (args.apply or getattr(args, "override", None)))
        or (args.command == "record" and getattr(args, "override", None))
    ):
        return None
    try:
        return _classify(args)
    except Exception as error:  # recording must never stop the command
        return {"error": error}


def record_decision(snapshot: dict | None) -> None:
    """Append the row after the command succeeded."""
    if snapshot is None:
        return
    if "error" in snapshot:
        print(f"warning: 判断快照失败，本次不记录：{snapshot['error']}", file=sys.stderr)
        return
    row = snapshot["row"]
    if row["choice"] == "deviation" and "reason" not in row:
        print(DEVIATION_HINT, file=sys.stderr)
    try:
        path = state_path(snapshot["ledger"])
        state = load(path)
        state.setdefault("decisions", []).append(row)
        save(path, state)
    except Exception as error:  # the state change already stands
        print(f"warning: 状态已更新，判断记录写入失败：{error}", file=sys.stderr)
