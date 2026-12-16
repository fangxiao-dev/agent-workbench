"""State validation for format 3.7 packages."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import package_model
from .attempt_store import (
    _lifecycle_from_state,
    _read_execution_records,
    _valid_successor,
)
from .journey_evidence import (
    _package_relative_artifact,
)
from .state_core import (
    ATTEMPT_ID_RE,
    DISPOSITIONS,
    FIXED_COMMIT_RE,
    FORMAT_VERSION,
    STATE_PATH,
    StateError,
    TICKET_STATES,
    _repo_relative,
    _repo_root,
    _state_format_version,
    _validate_commit,
    _validate_iso_timestamp,
    git_query_scope,
)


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


def _validate_ticket_state(
    package: Path,
    repo: Path,
    tickets: dict[str, Any],
    ticket_ids: set[str],
    attempt_id: str,
    *,
    live: bool,
    problems: package_model._Problems,
) -> None:
    file = package_model.STATE_REL
    for identifier, row in tickets.items():
        path = f"tickets.{identifier}"
        if not isinstance(row, dict) or row.get("state") not in TICKET_STATES:
            problems.add(file, path, f"invalid Ticket state record: {identifier}")
            continue
        status = row["state"]
        if status == "RETIRED":
            allowed = {"state", "disposition", "evidence"} | ({"successor"} if row.get("disposition") == "superseded" else set())
            if set(row) != allowed or row["disposition"] not in DISPOSITIONS or not isinstance(row["evidence"], str):
                problems.add(file, path, f"RETIRED Ticket {identifier} requires disposition")
                continue
            try:
                _repo_relative(repo, row["evidence"], f"RETIRED {identifier} evidence", must_exist=live)
            except StateError as exc:
                problems.add(file, f"{path}.evidence", str(exc))
            if row["disposition"] == "superseded" and not _valid_successor(package, row.get("successor"), identifier, attempt_id, ticket_ids):
                problems.add(file, path, f"RETIRED superseded Ticket {identifier} requires a valid successor (same-attempt Ticket ID or <attempt>/<ticket>)")
        elif status == "SATISFIED":
            acceptance_fields = {"revision"}
            acceptance = row.get("acceptance")
            if isinstance(acceptance, dict) and "environment" in acceptance:
                acceptance_fields.add("environment")
            if set(row) != {"state", "acceptance"} or not isinstance(acceptance, dict) or set(acceptance) != acceptance_fields:
                problems.add(file, path, f"SATISFIED Ticket {identifier} requires acceptance revision")
                continue
            try:
                _validate_commit(repo, acceptance["revision"])
            except StateError as exc:
                problems.add(file, f"{path}.acceptance.revision", str(exc))
            if "environment" in acceptance and (not isinstance(acceptance["environment"], str) or not acceptance["environment"].strip()):
                problems.add(file, f"{path}.acceptance.environment", f"SATISFIED Ticket {identifier} acceptance environment must be non-empty")
        elif status == "BLOCKED":
            if set(row) != {"state", "evidence"} or not isinstance(row["evidence"], str):
                problems.add(file, path, f"BLOCKED Ticket {identifier} requires evidence")
                continue
            try:
                _repo_relative(repo, row["evidence"], f"BLOCKED {identifier} evidence", must_exist=live)
            except StateError as exc:
                problems.add(file, f"{path}.evidence", str(exc))
        elif status == "NEEDS-REVALIDATION":
            if set(row) not in ({"state"}, {"state", "evidence"}):
                problems.add(file, path, f"invalid NEEDS-REVALIDATION record: {identifier}")
                continue
            if "evidence" in row:
                try:
                    _repo_relative(repo, row["evidence"], f"revalidation {identifier} evidence", must_exist=live)
                except StateError as exc:
                    problems.add(file, f"{path}.evidence", str(exc))
        elif set(row) != {"state"}:
            problems.add(file, path, f"invalid Ticket state record: {identifier}")


def _validate_amendments(
    package: Path,
    repo: Path,
    acceptance: dict[str, Any],
    ticket_ids: set[str],
    *,
    live: bool,
    problems: package_model._Problems,
) -> None:
    file = package_model.STATE_REL
    amendments = acceptance.get("amendments", [])
    if not isinstance(amendments, list):
        problems.add(file, "acceptance.amendments", "amendments must be a list")
        return
    ids: set[str] = set()
    for index, amendment in enumerate(amendments):
        base = f"acceptance.amendments[{index}]"
        if not isinstance(amendment, dict):
            problems.add(file, base, "amendment must be an object")
            continue
        identifier = amendment.get("id")
        if not isinstance(identifier, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", identifier) is None:
            problems.add(file, f"{base}.id", "amendment id must be unique non-empty text")
        elif identifier in ids:
            problems.add(file, f"{base}.id", f"amendment id must be unique non-empty text: {identifier}")
        else:
            ids.add(identifier)
        if not isinstance(amendment.get("summary"), str) or not amendment["summary"].strip():
            problems.add(file, f"{base}.summary", f"amendment {identifier} summary must be non-empty")
        affected = amendment.get("affected")
        if not isinstance(affected, list) or not affected:
            problems.add(file, f"{base}.affected", f"amendment {identifier} affected must be a non-empty path list")
        else:
            if len(set(affected)) != len(affected):
                problems.add(file, f"{base}.affected", f"amendment {identifier} affected paths must be unique")
            wrong = [item for item in affected if item not in package_model.CONTRACT_FILES]
            if wrong:
                problems.add(file, f"{base}.affected", f"amendment {identifier} affected paths must be contract files: {', '.join(wrong)}")
        blobs = amendment.get("affectedBlobs")
        if isinstance(blobs, dict) and isinstance(affected, list):
            if set(blobs) != set(affected):
                problems.add(file, f"{base}.affectedBlobs", f"amendment {identifier} affectedBlobs must match affected paths")
        status = amendment.get("status")
        if status == "CONFIRMED":
            if not isinstance(amendment.get("confirmedBy"), str) or not amendment["confirmedBy"].strip():
                problems.add(file, f"{base}.confirmedBy", f"amendment {identifier} confirmedBy must be non-empty")
            revision = amendment.get("confirmedRevision")
            if not isinstance(revision, str):
                problems.add(file, f"{base}.confirmedRevision", f"CONFIRMED amendment {identifier} requires confirmedRevision")
            else:
                try:
                    _validate_commit(repo, revision)
                except StateError as exc:
                    problems.add(file, f"{base}.confirmedRevision", str(exc))
        elif "confirmedAt" in amendment:
            problems.add(file, f"{base}.confirmedAt", f"non-confirmed amendment {identifier} cannot contain confirmedAt")
        if status == "WITHDRAWN":
            if not isinstance(amendment.get("withdrawnReason"), str) or not amendment["withdrawnReason"].strip():
                problems.add(file, f"{base}.withdrawnReason", "WITHDRAWN amendment requires non-empty withdrawnReason")
            if not isinstance(amendment.get("withdrawnAt"), str):
                problems.add(file, f"{base}.withdrawnAt", "WITHDRAWN amendment requires withdrawnAt")
        for field in ("createdAt", "confirmedAt", "withdrawnAt"):
            if field in amendment:
                try:
                    _validate_iso_timestamp(amendment[field], f"amendment {identifier} {field}")
                except StateError as exc:
                    problems.add(file, f"{base}.{field}", str(exc))
        try:
            amendment["artifact"] = _package_relative_artifact(
                package, amendment.get("artifact"), f"amendment {identifier} artifact", must_exist=live,
            )
        except StateError as exc:
            problems.add(file, f"{base}.artifact", str(exc))
        for ticket_id in amendment.get("tickets", []) if isinstance(amendment.get("tickets"), list) else []:
            if ticket_id not in ticket_ids:
                problems.add(file, f"{base}.tickets", f"amendment references unknown Ticket ID: {ticket_id}")
    for index, amendment in enumerate(amendments):
        if not isinstance(amendment, dict):
            continue
        for si, target in enumerate(amendment.get("supersedes", []) if isinstance(amendment.get("supersedes"), list) else []):
            if target not in ids or target == amendment.get("id"):
                problems.add(
                    file,
                    f"acceptance.amendments[{index}].supersedes[{si}]",
                    f"supersedes unknown or self amendment: {target}",
                )


def _validate_checkpoints(
    package: Path,
    repo: Path,
    checkpoints: Any,
    ticket_ids: set[str],
    *,
    live: bool,
    problems: package_model._Problems,
) -> dict[str, dict[str, Any]]:
    file = package_model.STATE_REL
    if not isinstance(checkpoints, dict):
        problems.add(file, "activeCheckpoints", "activeCheckpoints must be an object")
        return {}
    result: dict[str, dict[str, Any]] = {}
    for subject, value in checkpoints.items():
        if subject != "attempt":
            match = re.fullmatch(r"ticket:([^\s]+)", subject)
            if not match or match.group(1) not in ticket_ids:
                problems.add(file, f"activeCheckpoints.{subject}", f"invalid active checkpoint subject: {subject}")
        if not isinstance(value, dict) or set(value) != {"next", "blocker", "evidence"}:
            problems.add(file, f"activeCheckpoints.{subject}", f"activeCheckpoints[{subject}] must contain next, blocker, evidence")
            continue
        if not isinstance(value["next"], str) or not value["next"].strip():
            problems.add(file, f"activeCheckpoints.{subject}.next", f"activeCheckpoints[{subject}].next must be non-empty")
        if value["blocker"] is not None and (not isinstance(value["blocker"], str) or not value["blocker"].strip()):
            problems.add(file, f"activeCheckpoints.{subject}.blocker", f"activeCheckpoints[{subject}].blocker must be null or non-empty")
        if not isinstance(value["evidence"], list) or any(not isinstance(item, str) for item in value["evidence"]):
            problems.add(file, f"activeCheckpoints.{subject}.evidence", f"activeCheckpoints[{subject}].evidence must be a list")
            continue
        normalized_evidence: list[str] = []
        for index, item in enumerate(value["evidence"]):
            try:
                normalized_evidence.append(
                    _repo_relative(repo, item, f"checkpoint {subject} evidence", must_exist=live)
                )
            except StateError as exc:
                problems.add(file, f"activeCheckpoints.{subject}.evidence[{index}]", str(exc))
                normalized_evidence.append(item)
        result[subject] = {**value, "evidence": normalized_evidence}
    return result


def _validate_state_impl(
    package: Path,
    state: dict[str, Any],
    *,
    projections: bool = True,
    validate_live_artifacts: bool = True,
    frozen_contract_commit: str | None = None,
    repair_progress: bool = False,
) -> dict[str, Any]:
    del repair_progress
    if not isinstance(state, dict):
        raise StateError("state.json must be an object")
    _state_format_version(state)
    file_label = package_model.STATE_REL
    schema_messages = package_model.validate_schema(state, "state.schema.json", file_label)
    if schema_messages:
        raise StateError("3.7 state validation failed:\n- " + "\n- ".join(schema_messages))
    repo = _repo_root(package)
    model = package_model.check_spec(package)
    source = package_model._Source(package, None)
    problems = package_model._Problems()
    attempt_id = state["attempt"]["id"]
    lifecycle = _lifecycle_from_state(state, attempt_id)
    frozen_commit: str | None = None
    if frozen_contract_commit is not None:
        try:
            frozen_commit = _validate_commit(repo, frozen_contract_commit)
        except StateError as exc:
            problems.add(file_label, "acceptance", str(exc))
    elif lifecycle.frozen and isinstance(lifecycle.gate, dict):
        commit = lifecycle.gate.get("comparisonCommit")
        if isinstance(commit, str):
            try:
                frozen_commit = _validate_commit(repo, commit)
            except StateError as exc:
                problems.add(file_label, "attemptHistory.gate.comparisonCommit", str(exc))
    frozen_model: package_model.PackageModel | None = None
    if frozen_commit is not None:
        try:
            frozen_model = package_model.load(package, at=frozen_commit)
        except StateError as exc:
            problems.add(file_label, "acceptance", f"frozen contract at {frozen_commit[:7]} failed validation: {exc}")
    validation_model = replace(model, acceptance=frozen_model.acceptance) if frozen_model is not None else model
    plan_raw = {key: value for key, value in model.plan.items() if key not in {"path", "packagePath"}}
    normalized = package_model._check_state(
        problems,
        state,
        source,
        plan_raw or None,
        model.plan.get("path"),
        validation_model.acceptance,
        model.tickets,
        model.contract_design,
        model.package,
    )
    attempt_id = normalized["attempt"]["id"]
    state_tickets = normalized["tickets"]
    ticket_ids = set(model.tickets_by_id)
    live = validate_live_artifacts and not lifecycle.frozen and frozen_contract_commit is None and normalized.get("lifecycle") != "frozen"

    # Attempt history: unique ids, lifecycle derived (never persisted).
    history = normalized["attemptHistory"]
    history_ids = [row["id"] for row in history]
    if len(set(history_ids)) != len(history_ids):
        problems.add(file_label, "attemptHistory", "attemptHistory ids must be unique")

    _validate_ticket_state(package, repo, state_tickets, ticket_ids, attempt_id, live=live, problems=problems)
    # Superseded Tickets must not keep inbound dependency edges.
    for retired_ticket, row in state_tickets.items():
        if row.get("state") != "RETIRED" or row.get("disposition") != "superseded":
            continue
        inbound = [
            (ticket, kind)
            for ticket, edges in model.dependencies.items()
            for kind, dependency in edges
            if dependency == retired_ticket
        ]
        if inbound:
            problems.add(file_label, f"tickets.{retired_ticket}", f"superseded Ticket {retired_ticket} still has inbound edges: {inbound}")

    checkpoints = _validate_checkpoints(package, repo, normalized["activeCheckpoints"], ticket_ids, live=live, problems=problems)
    _validate_amendments(package, repo, normalized["acceptance"], ticket_ids, live=live, problems=problems)
    baseline = normalized["acceptance"]["contractBaseline"]
    if isinstance(baseline.get("head"), str):
        try:
            _validate_commit(repo, baseline["head"])
        except StateError as exc:
            problems.add(file_label, "acceptance.contractBaseline.head", str(exc))

    normalized_evidence: dict[str, list[dict[str, Any]]] = normalized["evidenceIndex"]

    if projections:
        for ticket in model.tickets:
            if ticket.get("publicationStatus") != "approved":
                problems.add(
                    file_label,
                    f"tickets.{ticket['id']}",
                    f"Ticket {ticket['id']} must be Approved (publicationStatus: approved); run package init",
                )

    # Live execution record JSONL for the current Attempt (when present).
    record_path = package / "execution" / attempt_id / "execution-record.jsonl"
    if record_path.is_file():
        try:
            _read_execution_records(package, attempt_id, strict=True)
        except StateError as exc:
            problems.add_raw(str(exc))

    temp_model = replace(validation_model, state=normalized)
    for issue in package_model.validate_contract_hard(temp_model):
        problems.add(file_label, "acceptance.contractBaseline", str(issue))
    for key, records in normalized["evidenceIndex"].items():
        for index, record in enumerate(records):
            for issue in package_model.validate_evidence_hard(temp_model, record):
                problems.add(file_label, f"evidenceIndex.{key}[{index}]", str(issue))

    problems.raise_if_any("3.7 state validation failed")

    summary = {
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
        "_info": model.plan,
        "_documents": model.tickets,
        "_tickets": model.tickets,
        "_ticketDependencies": model.dependencies,
        "_evidence": normalized_evidence,
        "_checkpoints": checkpoints,
        "_history": history,
        "_acceptance": normalized["acceptance"],
        "_journeySpec": {
            "journeys": model.acceptance["journeys"],
            "steps": model.acceptance["steps"],
            "suites": model.acceptance["suitesById"],
            "rules": model.acceptance["rules"],
        },
        "_frozenModel": frozen_model,
    }
    return summary


def _validate_state(
    package: Path,
    state: dict[str, Any],
    *,
    projections: bool = True,
    validate_live_artifacts: bool = True,
    frozen_contract_commit: str | None = None,
    repair_progress: bool = False,
) -> dict[str, Any]:
    with git_query_scope():
        return _validate_state_impl(
            package,
            state,
            projections=projections,
            validate_live_artifacts=validate_live_artifacts,
            frozen_contract_commit=frozen_contract_commit,
            repair_progress=repair_progress,
        )


def _validate_projections(package: Path, state: dict[str, Any], summary: dict[str, Any] | None = None) -> None:
    del summary
    _validate_state(package, state, projections=True)


def _refresh_projections(package: Path, state: dict[str, Any]) -> dict[str, Any]:
    """Retired: 3.7 writes no progress projection or Execution Record header; render on demand."""
    return _validate_state(package, state, projections=True)


def _public(summary: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in summary.items() if not key.startswith("_")}
