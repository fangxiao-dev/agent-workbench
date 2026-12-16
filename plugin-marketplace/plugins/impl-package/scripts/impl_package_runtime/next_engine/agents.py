"""Agent pool derived from trail dispatches, plus reuse hints."""

from __future__ import annotations


def _role_for_mode(mode: object) -> str | None:
    if not isinstance(mode, str):
        return None
    return {"implement": "implementer", "fix": "fixer", "investigate": "investigator",
            "review": "reviewer", "verify": "reviewer"}.get(mode)


def _scope_for_subject(subject: object) -> str | None:
    if isinstance(subject, str) and subject.startswith("ticket:"):
        return subject.split(":", 1)[1]
    if isinstance(subject, str) and subject.strip():
        return subject
    return None


def _host_agent_id(dispatch: dict) -> str | None:
    receipt = dispatch.get("receipt")
    if isinstance(receipt, str) and receipt.strip():
        return receipt.strip()
    if isinstance(receipt, dict):
        for key in ("agent_id", "agentId", "id"):
            value = receipt.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _rows(dispatches: list[dict] | None) -> list[dict]:
    result = []
    for dispatch in dispatches or []:
        if not isinstance(dispatch, dict):
            continue
        dispatch_id = dispatch.get("dispatch_id")
        if not isinstance(dispatch_id, str) or not dispatch_id:
            continue
        agent_id = _host_agent_id(dispatch)
        result.append({
            "id": dispatch_id,
            "dispatch_id": dispatch_id,
            "candidate_id": dispatch.get("candidate_id"),
            "subject": dispatch.get("subject"),
            "mode": dispatch.get("mode"),
            "worker": dispatch.get("worker"),
            "returned": bool(dispatch.get("returned")),
            "dispatched_at": dispatch.get("dispatched_at"),
            "scope": _scope_for_subject(dispatch.get("subject")),
            "role": _role_for_mode(dispatch.get("mode")),
            "agent_id": agent_id,
            "registration_status": "confirmed" if agent_id else "unconfirmed",
            "status": "active",
            "source": "trail",
        })
    return result


def _scope_ids(value: object) -> list[str]:
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _reuse_recommendations(rows: list[dict]) -> list[dict]:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        role = row.get("role")
        if row.get("status") != "active" or not isinstance(role, str) or role.lower() not in {"implementer", "reviewer"}:
            continue
        for scope in _scope_ids(row.get("scope")):
            grouped.setdefault((scope, role), []).append(row)
    return [{"scope": scope, "role": role, "agents": agents_}
            for (scope, role), agents_ in grouped.items()]


def status_view(dispatches: list[dict] | None = None) -> dict:
    items = _rows(dispatches)
    display = [{**row, "agent_id": row.get("agent_id") or "unconfirmed"} for row in items]
    recommendation_display = [
        {"scope": item["scope"], "role": item["role"],
         "agents": [{**row, "agent_id": row.get("agent_id") or "unconfirmed"}
                    for row in item["agents"]]}
        for item in _reuse_recommendations(items)
    ]
    reviewers = [{**row, "agent_id": row.get("agent_id") or "unconfirmed"}
                 for row in items
                 if isinstance(row.get("role"), str) and row["role"].lower() == "reviewer"]
    return {"items": display,
            "active": [row for row in display if row.get("status") == "active"],
            "reuse_recommendations": recommendation_display,
            "previous_reviewers": reviewers}
