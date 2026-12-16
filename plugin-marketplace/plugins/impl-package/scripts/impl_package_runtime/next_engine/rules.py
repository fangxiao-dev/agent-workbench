"""The five next-step rules, written directly as code."""

from __future__ import annotations

from typing import Any

from .config import TERMINAL_GATE_VERDICTS
from .context import FactContext
from .models import Fact, Snapshot

STATE_MISSING_FIX = (
    "impl_package_state.py --package <package> package validate；"
    "缺失时执行 package init --attempt <attempt-id> --plan <repo-relative-plan>"
)
TERMINAL_FROZEN_FIX = "/impl-package:impl-planning create patch attempt after terminal gate"


def _attempt_context(snapshot: Snapshot) -> FactContext:
    return FactContext(snapshot, "attempt", snapshot.state.attempt_id or "attempt")


def state_missing(snapshot: Snapshot) -> dict[str, Any] | None:
    """Global blocking: state/model unreadable is fail-closed."""
    if snapshot.state.valid:
        return None
    reason = snapshot.state.error or "state.json 不存在或无法判定"
    return {"id": "state-missing", "reason": f"state.json 不可用（fail-closed）：{reason}", "fix": STATE_MISSING_FIX}


def terminal_frozen(snapshot: Snapshot) -> dict[str, Any] | None:
    """Global blocking: a terminal Gate freezes the current Attempt."""
    if not snapshot.state.valid:
        return None
    gate = snapshot.gate
    if gate.error or not gate.present or gate.verdict is None:
        return None
    if gate.attempt is not None and snapshot.state.attempt_id and gate.attempt != snapshot.state.attempt_id:
        return None
    if gate.verdict not in TERMINAL_GATE_VERDICTS:
        return None
    return {
        "id": "terminal-frozen",
        "reason": f"当前 Attempt 已有 terminal Gate（{gate.verdict}），Attempt 已冻结；新工作走 patch Attempt",
        "fix": TERMINAL_FROZEN_FIX,
    }


def multiple_ready_tickets(snapshot: Snapshot) -> list[dict[str, Any]]:
    """Action: more than one Ticket is ready to implement."""
    if not snapshot.state.valid:
        return []
    ready = _attempt_context(snapshot).ready_ticket_ids()
    if not ready.known or not isinstance(ready.value, list) or len(ready.value) <= 1:
        return []
    identifiers = sorted(str(identifier) for identifier in ready.value)
    actions = []
    for index, identifier in enumerate(identifiers):
        suffix = "（首个，其余 ready 见 alternatives）" if index == 0 else "（其余 ready Ticket）"
        actions.append({
            "id": "multiple-ready-tickets",
            "subject": f"ticket:{identifier}",
            "command": f"$dispatcher mode=implement ticket:{identifier}",
            "skill": "$dispatcher",
            "important": True,
            "reason": f"多个 ready Ticket：{', '.join(identifiers)}；按依赖、集成顺序与共享资源选择一个推进{suffix}",
        })
    return actions


def no_carrier(snapshot: Snapshot) -> list[dict[str, Any]]:
    """Action: a PENDING Ticket has no investigate carrier yet."""
    if not snapshot.state.valid:
        return []
    actions = []
    for identifier in sorted(snapshot.tickets):
        context = FactContext(snapshot, "ticket", identifier)
        row = context.state_ticket()
        if not isinstance(row, dict) or row.get("state") != "PENDING":
            continue
        carrier = context._investigation_carrier_present()
        context_clear = context._investigation_context_clear()
        if not carrier.known or not context_clear.known:
            continue
        if carrier.value is not False or context_clear.value is not True:
            continue
        actions.append({
            "id": "no-carrier",
            "subject": f"ticket:{identifier}",
            "command": "$dispatcher mode=investigate",
            "skill": "Dispatcher",
            "important": False,
            "reason": f"{identifier} 是 PENDING 且尚无 investigate 载体；先派 investigate 确认违约边界（缺失时不得把“读不到”当“无载体”）",
        })
    return actions


def walking_skeleton_overdue(snapshot: Snapshot) -> dict[str, Any] | None:
    """Reminder: the first visible step's Ticket is SATISFIED but the step has not been walked."""
    status = _attempt_context(snapshot).journey_acceptance_status()
    if status is None or isinstance(status, Fact):
        return None
    if status.get("walkingSkeletonOverdue") is not True:
        return None
    first = status.get("firstVisibleStep") if isinstance(status.get("firstVisibleStep"), dict) else {}
    return {
        "id": "walking-skeleton-overdue",
        "subject": "attempt",
        "text": (
            f"首可见步骤 {first.get('step', '?')} 的 Ticket {first.get('ticket', '?')} 已 SATISFIED，"
            "但尚无同一 run 的有效首步走查证据；按 Plan 的 Harness 新建 run 先走通该步"
        ),
    }


def evaluate(snapshot: Snapshot) -> dict[str, list[dict[str, Any]]]:
    """Evaluate all rules in priority order."""
    blocking = [item for item in (state_missing(snapshot), terminal_frozen(snapshot)) if item]
    actions = [*multiple_ready_tickets(snapshot), *no_carrier(snapshot)]
    reminders = [item for item in (walking_skeleton_overdue(snapshot),) if item]
    return {"blocking": blocking, "actions": actions, "reminders": reminders}
