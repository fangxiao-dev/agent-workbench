"""State, ticket, and sort-key input parsing and validation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .models import StateView, TicketInfo, TrailFact


def _canonical_fact_key(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _timestamp_sort_key(value: str | None) -> tuple[int, int, float | str]:
    if not isinstance(value, str) or not value.strip():
        return (0, 0, 0.0)
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (1, 0, parsed.astimezone(timezone.utc).timestamp())
    except ValueError:
        return (1, 1, raw)


def _sequence_sort_key(value: Any) -> tuple[int, int, float | str]:
    if value is None or isinstance(value, bool):
        return (0, 0, 0.0)
    try:
        return (1, 0, float(value))
    except (TypeError, ValueError):
        return (1, 1, str(value))


def _trail_fact_sort_key(fact: TrailFact) -> tuple[Any, ...]:
    return (_timestamp_sort_key(fact.ts), _sequence_sort_key(fact.seq), fact.row_index)


def _state_from_model(model: Any) -> StateView:
    """Build the state view from a validated 3.7 PackageModel."""
    state = getattr(model, "state", None)
    if not isinstance(state, dict):
        return StateView(None, False, "state.json 不存在", None, [])
    attempt = state.get("attempt")
    attempt_id = attempt["id"] if isinstance(attempt, dict) and isinstance(attempt.get("id"), str) else None
    tickets = state.get("tickets")
    ticket_ids = sorted(str(identifier) for identifier in tickets) if isinstance(tickets, dict) else []
    return StateView(state, True, None, attempt_id, ticket_ids)


def _state_ticket_errors(state: StateView, tickets: dict[str, TicketInfo]) -> list[str]:
    """Check the state ticket set matches the tickets/*.yaml set from the package model."""
    if not state.valid or state.raw is None:
        return []
    state_ids = set(state.raw.get("tickets", {})) if isinstance(state.raw.get("tickets"), dict) else set()
    errors: list[str] = []
    for missing in sorted(state_ids - set(tickets)):
        errors.append(f"state Ticket {missing} 缺少对应的 tickets/*.yaml")
    for extra in sorted(set(tickets) - state_ids):
        errors.append(f"tickets/*.yaml 的 Ticket {extra} 不在 state.tickets 中")
    return errors


def _tickets_from_model(model: Any) -> dict[str, TicketInfo]:
    """Build TicketInfo views from validated tickets/*.yaml in the PackageModel."""
    result: dict[str, TicketInfo] = {}
    for ticket in getattr(model, "tickets", []) or []:
        identifier = ticket["id"]
        result[identifier] = TicketInfo(
            identifier,
            ticket.get("path"),
            "",
            True,
            dependencies=list(getattr(model, "dependencies", {}).get(identifier, [])),
        )
    return result
