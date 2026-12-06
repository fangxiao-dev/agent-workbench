"""Cross-Ticket review batches and their read-only status projection."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

from . import facts
from .facts import read_rounds_summary, review_ledgers

BATCH_STATUSES = {"open", "triaged", "closed", "superseded"}
_COVERING_STATUSES = {"open", "triaged", "closed"}


def _rows(profile: dict) -> list[dict]:
    rows = profile.get("batches", [])
    if not isinstance(rows, list):
        raise ValueError("profile batches 必须是 list")
    return rows


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _batch(profile: dict, batch_id: str) -> dict:
    for row in _rows(profile):
        if isinstance(row, dict) and row.get("batch_id") == batch_id:
            return row
    raise ValueError(f"batch 不存在：{batch_id}")


def _batch_id(value: object | None) -> str:
    return str(value).strip() if isinstance(value, str) and value.strip() else f"batch-{uuid.uuid4().hex}"


def _optional_text(values: dict, name: str) -> str | None:
    value = values.get(name)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串")
    return value or None


def _list_field(values: dict, name: str) -> list[str]:
    value = values.get(name, [])
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{name} 必须是字符串数组")
    return [item.strip() for item in value]


def register(profile: dict, values: dict) -> dict:
    batch_id = _batch_id(values.get("batch_id"))
    if any(isinstance(row, dict) and row.get("batch_id") == batch_id for row in _rows(profile)):
        raise ValueError(f"batch_id 已存在：{batch_id}")
    snapshot_kind = values.get("snapshot_kind", "integrated")
    status = values.get("status", "open")
    if snapshot_kind not in {"integrated", "isolated"}:
        raise ValueError(f"snapshot_kind 无效：{snapshot_kind}")
    if status not in BATCH_STATUSES:
        raise ValueError(f"batch status 无效：{status}")
    ticket_notes = values.get("ticket_notes", {})
    if not isinstance(ticket_notes, dict) or any(not isinstance(key, str) or not isinstance(note, str)
                                                  for key, note in ticket_notes.items()):
        raise ValueError("ticket_notes 必须是字符串到字符串的 object")
    record = {
        "batch_id": batch_id,
        "tickets": _list_field(values, "tickets"),
        "returns": _list_field(values, "returns"),
        "reviewed_head": _optional_text(values, "reviewed_head"),
        "snapshot_kind": snapshot_kind,
        "review_run_id": _optional_text(values, "review_run_id"),
        "rounds_file": _optional_text(values, "rounds_file"),
        "status": status,
        "ticket_notes": dict(ticket_notes),
        "note": values.get("note") or "",
    }
    if not isinstance(record["note"], str):
        raise ValueError("note 必须是字符串")
    _rows(profile).append(record)
    return dict(record)


def update(profile: dict, batch_id: str, changes: dict) -> dict:
    allowed = {"tickets", "returns", "reviewed_head", "snapshot_kind", "review_run_id",
               "rounds_file", "status", "ticket_notes", "note"}
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"不支持的 batch 字段：{', '.join(sorted(unknown))}")
    record = _batch(profile, batch_id)
    if "status" in changes and changes["status"] not in BATCH_STATUSES:
        raise ValueError(f"batch status 无效：{changes['status']}")
    if "snapshot_kind" in changes and changes["snapshot_kind"] not in {"integrated", "isolated"}:
        raise ValueError(f"snapshot_kind 无效：{changes['snapshot_kind']}")
    for name in ("tickets", "returns"):
        if name in changes:
            changes[name] = _list_field(changes, name)
    for name in ("reviewed_head", "review_run_id", "rounds_file"):
        if name in changes:
            changes[name] = _optional_text(changes, name)
    if "ticket_notes" in changes:
        notes = changes["ticket_notes"]
        if not isinstance(notes, dict) or any(not isinstance(key, str) or not isinstance(note, str)
                                               for key, note in notes.items()):
            raise ValueError("ticket_notes 必须是字符串到字符串的 object")
        changes = {**changes, "ticket_notes": {**record.get("ticket_notes", {}), **notes}}
    if "note" in changes and not isinstance(changes["note"], str):
        raise ValueError("note 必须是字符串")
    record.update(changes)
    return dict(record)


def close(profile: dict, batch_id: str) -> dict:
    return update(profile, batch_id, {"status": "closed"})


def list_batches(profile: dict) -> list[dict]:
    return [dict(row) for row in _rows(profile) if isinstance(row, dict)]


def _return_id(item: object) -> str | None:
    if not isinstance(item, dict):
        return None
    value = item.get("return_id") or item.get("candidate_id")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _current_head(package: str | Path) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(Path(package).expanduser().absolute()),
                                 "rev-parse", "HEAD"], capture_output=True, text=True,
                                check=True, timeout=3)
        head = result.stdout.strip()
        return head or None
    except (OSError, subprocess.SubprocessError):
        return None


def _head_covered(package: Path, return_head: object, reviewed_head: object, warnings: list[str] | None = None) -> bool:
    """A return belongs to a ledger when its head is an ancestor of (or equal to) the reviewed head."""
    if not isinstance(return_head, str) or not isinstance(reviewed_head, str):
        return True
    try:
        result = subprocess.run(
            ["git", "-C", str(package), "merge-base", "--is-ancestor", return_head, reviewed_head],
            capture_output=True, text=True, check=False, timeout=15,
        )
        # shortcut: non-git fixtures fall back to ticket match; a real repo with an unknown SHA does not.
        if result.returncode not in (0, 1):
            probe = subprocess.run(["git", "-C", str(package), "rev-parse", "--git-dir"],
                                   capture_output=True, text=True, check=False, timeout=15)
            return probe.returncode != 0
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as error:
        if warnings is not None:
            reason = "超时" if isinstance(error, subprocess.TimeoutExpired) else f"失败：{error}"
            warnings.append(f"Git 祖先关系检查{reason}：{return_head} → {reviewed_head}；按未覆盖处理")
        return False


def _state_evidence(package: Path) -> tuple[dict, dict]:
    state = (facts.read_package_state(package)[0] or {})
    return state, state.get("evidenceIndex") if isinstance(state.get("evidenceIndex"), dict) else {}


def _batch_exported(package: Path, row: dict) -> bool:
    summary = row.get("rounds_summary") or {}
    group, review_round, tickets = summary.get("group"), summary.get("review_round"), _strings(row.get("tickets"))
    if not group or not isinstance(review_round, int) or not tickets:
        return False
    _state, index = _state_evidence(package)
    return all(
        any(isinstance(record, dict) and record.get("kind") == "review"
            and record.get("reviewGroup") == group and record.get("reviewRound") == review_round
            for record in index.get(f"review:{ticket}", []) or [])
        for ticket in tickets
    )


def _tickets_satisfied(package: Path, tickets: list[str]) -> bool:
    state, _index = _state_evidence(package)
    rows = state.get("tickets") if isinstance(state.get("tickets"), dict) else {}
    return bool(tickets) and all((rows.get(ticket) or {}).get("state") == "SATISFIED" for ticket in tickets)


def _rounds(package: Path, rounds_file: str) -> dict:
    path = Path(rounds_file).expanduser()
    if not path.is_absolute():
        path = package / path
    try:
        return read_rounds_summary(path)
    except Exception as error:
        return {"path": str(path), "status": "undetermined", "group": None, "round": None,
                "phase": None, "open_seq": 0, "closed": False, "tracks": [],
                "open_findings": [], "open_findings_count": 0, "converged": False,
                "review_state": None, "review_group_state": None, "review_next": None,
                "review_alternatives": [],
                "reasons": [f"无法读取批次 rounds 摘要：{error}"]}


def _path_key(package: Path, value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value).expanduser()
    return str((path if path.is_absolute() else package / path).resolve())


def _return_ticket(item: object) -> str | None:
    subject = item.get("subject") if isinstance(item, dict) else None
    return subject.split(":", 1)[1] if isinstance(subject, str) and subject.startswith("ticket:") else None


def _implicit_batches(profile: dict, pending: list[dict], package: Path,
                      known_returns: list[dict] | None = None, warnings: list[str] | None = None) -> list[dict]:
    """One batch per ledger in the review directories; a manual batch register is optional extra information."""
    referenced = {_path_key(package, row.get("rounds_file") or (row.get("rounds_summary") or {}).get("path"))
                  for row in list_batches(profile)}
    tickets_by_return = {}
    for item in [*pending, *(known_returns or [])]:
        if not isinstance(item, dict):
            continue
        return_id, ticket = _return_id(item), _return_ticket(item)
        code_delta = item.get("code_delta") if isinstance(item.get("code_delta"), dict) else {}
        if return_id:
            tickets_by_return[return_id] = (ticket, code_delta.get("head"))
    rows = []
    for ledger in review_ledgers(package):
        rounds_key = _path_key(package, ledger["rounds_path"])
        if not rounds_key or rounds_key in referenced:
            continue
        tickets = ledger["tickets"]
        returns = [
            return_id for return_id, (ticket, head) in tickets_by_return.items()
            if return_id and ticket in tickets and _head_covered(package, head, ledger.get("reviewed_head"), warnings)
        ]
        summary = ledger["rounds_summary"]
        rows.append({
            "batch_id": f"ledger-{Path(ledger['rounds_path']).stem}",
            "tickets": tickets,
            "returns": returns,
            "reviewed_head": ledger.get("reviewed_head"),
            "snapshot_kind": "integrated",
            "rounds_file": ledger["rounds_path"],
            "rounds_summary": summary,
            "status": "closed" if summary.get("converged") else "open",
            "ticket_notes": {},
            "note": "",
            "implicit": True,
        })
    return rows


def status_view(profile: dict, pending_returns: list[dict], package: str | Path,
                known_returns: list[dict] | None = None) -> dict:
    """Resolve return coverage and attach per-batch rounds and snapshot warnings."""
    root = Path(package).expanduser().absolute()
    pending = [item for item in pending_returns if isinstance(item, dict)]
    warnings: list[str] = []
    raw_batches = list_batches(profile) + _implicit_batches(profile, pending, root, known_returns, warnings)
    coverage: dict[str, str] = {}
    for row in raw_batches:
        batch_id = row.get("batch_id")
        if row.get("status") not in _COVERING_STATUSES or not isinstance(batch_id, str) or not batch_id.strip():
            continue
        for return_id in _strings(row.get("returns")):
            coverage.setdefault(return_id, batch_id)

    current_head = _current_head(root)
    views = []
    for row in raw_batches:
        batch_id = row.get("batch_id")
        if not isinstance(batch_id, str):
            continue
        view = dict(row)
        view["tickets"] = _strings(row.get("tickets"))
        view["returns"] = _strings(row.get("returns"))
        view["covered_returns"] = [return_id for return_id in view["returns"]
                                   if coverage.get(return_id) == batch_id
                                   and any(_return_id(item) == return_id for item in pending)]
        view["rounds_summary"] = _rounds(root, row["rounds_file"]) if isinstance(row.get("rounds_file"), str) and row["rounds_file"] else None
        summary = view["rounds_summary"] or {}
        if summary.get("topic") and view.get("status") != "superseded":
            view["status"] = "closed" if summary.get("review_state") == "exported" else "open"
        view["current_head"] = current_head
        view["head_drift"] = bool(current_head and isinstance(row.get("reviewed_head"), str)
                                  and row["reviewed_head"] and row["reviewed_head"] != current_head)
        alerts = []
        quiet_drift = view["head_drift"] and (_batch_exported(root, view) or _tickets_satisfied(root, view["tickets"]))
        if row.get("status") != "superseded":
            if view.get("snapshot_kind") == "isolated":
                alerts.append("隔离快照审阅：核对影响范围、确认集成后等价后处理；等价可用 evidence carry-forward 承接旧证据，否则按核对结果重新登记。")
            if view["head_drift"] and not quiet_drift:
                alerts.append(f"审阅 HEAD {row['reviewed_head']} 与当前 HEAD {current_head} 不同：核对影响范围、确认等价后处理；等价可用 evidence carry-forward 承接旧证据，否则按核对结果重新登记。")
        view["alerts"] = alerts
        views.append(view)

    assignments = [{"return_id": return_id, "batch_id": batch_id}
                   for return_id, batch_id in coverage.items()
                   if any(_return_id(item) == return_id for item in pending)]
    uncovered = [item for item in pending if _return_id(item) not in coverage]
    return {"items": views, "uncovered_returns": uncovered,
            "return_assignments": assignments, "current_head": current_head, "warnings": warnings}
