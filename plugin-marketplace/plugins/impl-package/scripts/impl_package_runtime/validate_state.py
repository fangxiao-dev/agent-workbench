"""State validation adapter over the single 3.7 package model loader."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import package_model
from .state_core import FORMAT_VERSION, Lifecycle, git_query_scope


def ready_tickets(dependencies: dict[str, list[tuple[str, str]]], tickets: dict[str, Any]) -> list[str]:
    return [
        identifier
        for identifier, edges in dependencies.items()
        if identifier in tickets
        and tickets[identifier]["state"] == "PENDING"
        and all(_ticket_released(tickets, item) for kind, item in edges if kind == "implementation")
    ]


def _ticket_released(tickets: dict[str, Any], identifier: str, visiting: set[str] | None = None) -> bool:
    visiting = set() if visiting is None else visiting
    if identifier in visiting:
        return False
    visiting.add(identifier)
    row = tickets.get(identifier)
    if not isinstance(row, dict):
        return False
    if row["state"] == "SATISFIED":
        return True
    if row["state"] != "RETIRED":
        return False
    if row.get("disposition") == "waived":
        return True
    successor = row.get("successor")
    if isinstance(successor, str) and "/" in successor:
        return True  # successor lives in another Attempt; the retirement itself releases dependents
    return isinstance(successor, str) and successor in tickets and _ticket_released(tickets, successor, visiting)


def _summary(model: package_model.PackageModel) -> dict[str, Any]:
    state = model.state
    assert isinstance(state, dict)
    attempt_id = state["attempt"]["id"]
    gate = state.get("currentGate")
    lifecycle = Lifecycle(attempt_id, state.get("lifecycle", "active"), gate if isinstance(gate, dict) else None)
    state_tickets = state["tickets"]
    return {
        "formatVersion": FORMAT_VERSION,
        "attempt": attempt_id,
        "lifecycle": lifecycle.value,
        "predecessors": model.plan.get("predecessors", []),
        "composition": {"tickets": True, "dag": False},
        "tasks": 0,
        "tickets": len(state_tickets),
        "readyTickets": ready_tickets(model.dependencies, state_tickets),
        "gate": lifecycle.gate,
        "_lifecycle": lifecycle,
        "_model": model,
        "_documents": model.tickets,
        "_ticketDependencies": model.dependencies,
        "_history": state["attemptHistory"],
        "_acceptance": state["acceptance"],
    }


def _validate_state(
    package: Path,
    state: dict[str, Any],
    *,
    projections: bool = True,
    validate_live_artifacts: bool = True,
    frozen_contract_commit: str | None = None,
    repair_progress: bool = False,
) -> dict[str, Any]:
    del repair_progress
    with git_query_scope():
        model = package_model.load(
            package,
            state=state,
            projections=projections,
            validate_live_artifacts=validate_live_artifacts,
            frozen_contract_commit=frozen_contract_commit,
        )
        return _summary(model)


def _validate_projections(package: Path, state: dict[str, Any], summary: dict[str, Any] | None = None) -> None:
    del summary
    _validate_state(package, state, projections=True)


def _refresh_projections(package: Path, state: dict[str, Any]) -> dict[str, Any]:
    """Retired: 3.7 writes no progress projection or Execution Record header; render on demand."""
    return _validate_state(package, state, projections=True)


def _public(summary: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in summary.items() if not key.startswith("_")}
