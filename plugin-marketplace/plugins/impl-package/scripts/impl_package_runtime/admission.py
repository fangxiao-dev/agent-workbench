"""Dispatch admission and the shared review/fact vocabulary for the runtime."""

from __future__ import annotations

import re
from difflib import get_close_matches
from typing import Any, Iterable

REVIEW_PHASE_VALUES = ("initial", "topic", "finding-closure", "terminal-final")
REVIEW_TRACK_VALUES = ("Track A", "Track B", "Track C", "Track D")
REVIEW_PHASES = frozenset(REVIEW_PHASE_VALUES)
REVIEW_TRACKS = frozenset(REVIEW_TRACK_VALUES)
ACTION_MODES = {
    "select-ready-ticket": "implement",
    "dispatch-investigate": "investigate",
    "implement-direct": "implement",
}
RETIRED_ACTION_MODES = {
    "dispatch-followup-investigate": "investigate",
    "converge-shared-dependency": "implement",
    "re-investigate": "investigate",
    "run-revalidation": "verify",
    "dispatch-work-lane-fixer": "fix",
    "dispatch-direct-fixer": "fix",
    "fresh-fix-invalid-envelope": "fix",
}
BOOL_RE = re.compile(r"^(true|false|yes|no|1|0|是|否)$", re.I)

# Facts are intentionally a closed namespace for explicit trail declarations.
FACT_KEYS = frozenset(
    {
        "review.dispatch_pending",
        "review.terminal_summary",
    }
)


LEGACY_FACT_KEYS = frozenset({"dispatch.candidates", "trail.handoff_recovery_needed", "trail.handoff_target_corrected"})


def fact_key_notice(keys: tuple[str, ...]) -> str:
    """Name the keys and, for near misses, the key that was probably meant."""
    parts = []
    for key in keys:
        close = get_close_matches(str(key), FACT_KEYS, n=1, cutoff=0.6)
        parts.append(f"{key} → 也许是 {close[0]}" if close else str(key))
    return (
        "；".join(parts)
        + "。引擎只消费封闭清单内的 key；其它事实写 evidenceIndex 或 ER judgment"
    )


describe_unknown_fact_keys = fact_key_notice


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in {0, 1}:
        return bool(value)
    if isinstance(value, str):
        match = BOOL_RE.fullmatch(value.strip())
        if match:
            return match.group(1).lower() in {"true", "yes", "1", "是"}
    return None


def _event_kind(row: dict[str, Any]) -> str:
    return str(row.get("kind", "")).lower()


def _result_event(row: dict[str, Any]) -> bool:
    return _event_kind(row) in {"result", "worker-return"}


def _event_identifier(row: dict[str, Any]) -> str | None:
    for name in ("dispatch_id", "dispatchId", "decision_id", "decisionId", "id", "seq"):
        value = row.get(name)
        if value is not None:
            return str(value)
    return None


def _dispatch_is_running(row: dict[str, Any]) -> bool:
    return (
        _event_kind(row) == "dispatch"
        and str(row.get("outcome", "")).upper() == "RUNNING"
        and _parse_bool(row.get("returned")) is False
    )


def _dispatch_returns(snapshot: Any) -> dict[str, dict[str, Any]]:
    """First attributable return wins; late copies cannot rewrite dispatch history."""
    dispatches: dict[str, dict[str, Any]] = {}
    returns: dict[str, dict[str, Any]] = {}
    return_ids: set[str] = set()
    for row in snapshot.trail.rows:
        ident = row.get("dispatch_id")
        if _dispatch_is_running(row) and isinstance(ident, str):
            dispatches.setdefault(ident, row)
        elif _result_event(row):
            if row.get("transition") == "ticket-state" or not isinstance(row.get("outcome"), str) or not row["outcome"].strip():
                continue
            of = row.get("of")
            dispatch = dispatches.get(of) if isinstance(of, str) else None
            return_id = row.get("return_id")
            if return_id is not None and (not isinstance(return_id, str) or not return_id.strip()):
                continue
            if dispatch is None or of in returns or row.get("subject") != dispatch.get("subject"):
                continue
            if isinstance(return_id, str) and return_id in return_ids:
                continue
            returns[of] = row
            if isinstance(return_id, str):
                return_ids.add(return_id)
    return returns


def candidate_subject_error(candidate: dict[str, Any], ticket_ids: Iterable[str], finding_ids: Iterable[str]) -> str | None:
    subject = candidate.get("subject")
    if not isinstance(subject, str):
        return "candidate subject must be canonical"
    if candidate.get("mode") in {"implement", "fix"} and not subject.startswith("ticket:"):
        return "implementation/fix subject must identify its owning ticket:<id>"
    if subject == "attempt":
        return None
    kind, separator, identifier = subject.partition(":")
    known = ticket_ids if kind == "ticket" else finding_ids if kind == "finding" else ()
    if not separator or not identifier or identifier not in known:
        return "candidate subject must reference an existing ticket:<id>, finding:<id>, or attempt"
    return None


def _action_mode(action: dict[str, Any]) -> str | None:
    match = re.search(r"\bmode=(investigate|implement|fix|verify|review)\b", str(action.get("do", "")))
    return match.group(1) if match else None


def _open_dispatches(snapshot: Any) -> list[dict[str, Any]]:
    returned = _dispatch_returns(snapshot)
    return [
        {
            "dispatch_id": row.get("dispatch_id"),
            "candidate_id": row.get("candidate_id"),
            "subject": row.get("subject"),
            "mode": row.get("mode"),
            "action_id": row.get("chosen"),
            "code_delta": row.get("code_delta"),
            "reviews": row.get("reviews"),
            "review_phase": row.get("review_phase"),
            "review_track": row.get("review_track"),
            "resource_keys": list(row.get("resource_keys", [])),
            "receipt": row.get("receipt"),
        }
        for row in snapshot.trail.rows
        if _dispatch_is_running(row)
        and isinstance(row.get("dispatch_id"), str)
        and row["dispatch_id"] not in returned
    ]


def _same_candidate_work(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return bool(left.get("candidate_id") and left.get("candidate_id") == right.get("candidate_id")) or (
        left.get("subject") == right.get("subject")
        and left.get("action_id") is not None
        and left.get("action_id") == right.get("action_id")
    )


def _dispatch_blockers(snapshot: Any, item: dict[str, Any],
                        actions: list[dict[str, Any]], in_flight: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shared admission for projected candidates and actual CLI dispatches."""
    from .next_engine.context import FactContext

    blockers: list[dict[str, Any]] = []
    subject = item.get("subject")
    matched = [action for action in actions if action.get("subject") == subject
               and action.get("action_id") == item.get("action_id")]
    if any(action.get("mode") is not None and action["mode"] != item.get("mode") for action in matched):
        blockers.append({"type": "authorization", "subject": subject, "reason": "候选 mode 与对应处境动作不一致"})
    error = candidate_subject_error(item, snapshot.state.ticket_ids, snapshot.findings)
    if error:
        blockers.append({"type": "authorization", "subject": subject, "reason": error})
    elif item.get("mode") in {"implement", "fix"}:
        context = FactContext(snapshot, "ticket", subject.split(":", 1)[1])
        ticket = context.state_ticket()
        if not isinstance(ticket, dict) or ticket.get("state") != "PENDING":
            blockers.append({"type": "foundation", "subject": subject, "escapeable": True,
                             "reason": "Ticket 不是 PENDING，不能进入 implementation/fix"})
        dependency = context.dependency_released("implementation")
        if not dependency.known or not dependency.value:
            blockers.append({"type": "foundation", "subject": subject, "kind": "implementation-dependency",
                             "escapeable": True,
                             "reason": dependency.reason or "canonical implementation dependency 未释放"})
    for running in in_flight:
        same_id = item.get("candidate_id") == running.get("candidate_id")
        same_work = (_same_candidate_work(item, running)
                     and set(item.get("resource_keys") or []) == set(running.get("resource_keys") or []))
        if item.get("code_delta") is not None:
            same_work = same_work and item["code_delta"] == running.get("code_delta")
        same_work = same_work and all(item.get(key) == running.get(key) for key in ("review_phase", "review_track"))
        if same_id or same_work:
            blockers.append({"type": "resource", "subject": subject,
                             "reason": f"工作已在途：{running.get('dispatch_id')}"})
    dispatch_ids = {row.get("dispatch_id") for row in snapshot.trail.rows
                    if _event_kind(row) == "dispatch" and item.get("candidate_id")
                    and row.get("candidate_id") == item["candidate_id"]}
    if any(ident in dispatch_ids and str(returned.get("outcome", "")).upper() == "DONE"
           for ident, returned in _dispatch_returns(snapshot).items()):
        blockers.append({"type": "foundation", "subject": subject, "escapeable": True,
                         "reason": "该候选已经 DONE，不能重复派发已完成工作"})
    return blockers


def dispatch_admission(
    package: Any,
    event: dict[str, Any],
) -> list[dict[str, Any]]:
    """Check actual work against current business facts, without pre-registration."""
    from pathlib import Path

    from .next_engine import rules
    from .next_engine.package import PackageReader
    from .next_engine.snapshot import _build_snapshot

    reader = PackageReader(Path(package))
    snapshot = _build_snapshot(reader)
    if snapshot.trail.error:
        return [{
            "type": "foundation",
            "reason": (
                f"trail 记录损坏，拒绝派发：{snapshot.trail.error}；"
                "请修复错误指明文件与行号的 trail 行，或从版本备份恢复后重试"
            ),
        }]
    item = {**event, "action_id": event["chosen"]}
    actions = [
        {"subject": event["subject"], "action_id": action_id, "mode": mode}
        for action_id, mode in ACTION_MODES.items()
    ]
    actions.extend(
        {"subject": event["subject"], "action_id": action_id, "mode": mode}
        for action_id, mode in RETIRED_ACTION_MODES.items()
    )
    blockers = _dispatch_blockers(snapshot, item, actions, _open_dispatches(snapshot))
    blockers.extend({"type": "foundation", "reason": f"{entry['id']}: {entry['reason']}"} for entry in rules.evaluate(snapshot)["blocking"])
    return blockers
