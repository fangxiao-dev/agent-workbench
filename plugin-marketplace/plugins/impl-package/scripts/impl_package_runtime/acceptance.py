"""Acceptance status derivation and on-demand progress rendering (format 3.7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .evidence_facts import (
    evidence_record_valid,
    evidence_revision_coverage,
)

from . import package_model
from .journey_evidence import _validate_journey_surface_evidence
from .plan_tickets import (
    _contract_amendment_findings,
    _pending_amendments,
)
from .state_core import (
    TERMINAL_VERDICTS,
    Lifecycle,
    StateError,
    _load_json,
    _repo_root,
)


def _escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _acceptance_status(
    package: Path,
    model: package_model.PackageModel,
    state: dict[str, Any],
    comparison_commit: str,
    *,
    attempt_active: bool,
) -> dict[str, Any]:
    repo = _repo_root(package)
    acceptance = model.acceptance
    steps = acceptance["steps"]
    suites_by_id = acceptance["suitesById"]
    records_by_key = state["evidenceIndex"]
    stale: set[str] = set()
    carried_rows: list[dict[str, str]] = []
    current_supporting_keys: set[str] = set()
    stale_journey_keys: dict[str, set[str]] = {}
    stale_run_setup_ids: set[str] = set()
    invalidated_setup_ids: set[str] = set()
    live_stale_setup_ids: set[str] = set()
    run_with_valid_step: set[str] = set()
    run_records: dict[tuple[str, str], list[tuple[str, dict[str, Any]]]] = {}
    run_journeys: dict[str, set[str]] = {}
    surface_validity: dict[int, bool] = {}
    first_visible = model.plan["harness"]["firstVisibleStep"]
    first_visible_records: list[dict[str, Any]] = []
    setup_validity: dict[tuple[str, str], bool] = {}

    def has_valid_run_setup(run_id: str, environment: str) -> bool:
        key = (run_id, environment)
        if key not in setup_validity:
            setup_validity[key] = any(
                evidence_record_valid(
                    record,
                    comparison_commit,
                    repo=repo,
                    package=package,
                    expected_environment=environment,
                    attempt_active=attempt_active,
                )
                for record in records_by_key.get(f"run-setup:{run_id}", [])
                if record.get("kind") == "run-setup"
            )
        return setup_validity[key]

    for evidence_key, records in records_by_key.items():
        for record in records:
            kind = record["kind"]
            expected_environment = suites_by_id[record["suiteId"]]["environment"] if kind == "suite" else None
            valid = evidence_record_valid(
                record,
                comparison_commit,
                repo=repo,
                package=package,
                expected_environment=expected_environment,
                attempt_active=attempt_active,
            )
            if kind == "journey-step":
                step = steps[record["stepId"]]
                try:
                    _validate_journey_surface_evidence(package, step, record)
                    surface_validity[id(record)] = True
                except (OSError, StateError):
                    surface_validity[id(record)] = False
                    valid = False
            if valid and record["conclusion"] == "supporting" and "carriedForward" in record:
                if evidence_revision_coverage(record, comparison_commit, repo=repo, package=package) == "carried":
                    carried_rows.append({
                        "key": evidence_key, "from": record["revision"], "to": record["carriedForward"]["to"],
                        "reason": record["carriedForward"]["reason"], "judgedBy": record["carriedForward"]["judgedBy"],
                    })
            if record["conclusion"] == "supporting":
                if not valid:
                    stale.add(evidence_key)
                    if kind == "journey-step":
                        stale_journey_keys.setdefault(evidence_key, set()).add(record["journeyId"])
                    elif kind == "run-setup":
                        stale_run_setup_ids.add(record["runId"])
                        (invalidated_setup_ids if record.get("invalidatedBy") else live_stale_setup_ids).add(record["runId"])
                elif kind != "journey-step":
                    # 同 key 后补的有效 run-setup 取代旧的已失效记录；journey-step 仍按旅程是否走通判定。
                    current_supporting_keys.add(evidence_key)
                if kind == "journey-step" and valid:
                    run_with_valid_step.add(record["runId"])
            if kind == "journey-step":
                run_records.setdefault((record["journeyId"], record["runId"]), []).append((evidence_key, record))
                run_journeys.setdefault(record["runId"], set()).add(record["journeyId"])

    journey_rows = []
    complete_journeys: set[str] = set()
    for journey in acceptance["journeys"]:
        best_reach = 0
        best_rehearsal_reach = 0
        surface_counts = {surface: 0 for surface in ("page", "file", "api", "log")}
        manual_walkthroughs: set[tuple[str, str]] = set()
        run_rows = []
        for (journey_id, _run_id), records in run_records.items():
            if journey_id != journey["id"]:
                continue
            environments = {record["environment"] for _, record in records}
            if len(environments) != 1:
                continue
            environment = next(iter(environments))
            by_step: dict[str, list[dict[str, Any]]] = {}
            for _, record in records:
                by_step.setdefault(record["stepId"], []).append(record)
            reach = 0
            rehearsal_reach = 0
            run_surface_counts = {surface: 0 for surface in ("page", "file", "api", "log")}
            valid_by_step: dict[str, list[dict[str, Any]]] = {}
            for step in journey["steps"]:
                valid_by_step[step["id"]] = [
                    record
                    for record in by_step.get(step["id"], [])
                    if surface_validity.get(id(record), False)
                    and has_valid_run_setup(_run_id, environment)
                    and evidence_record_valid(
                        record,
                        comparison_commit,
                        repo=repo,
                        package=package,
                        expected_environment=environment,
                        attempt_active=attempt_active,
                    )
                ]
                if step["id"] == first_visible["step"]:
                    try:
                        expected_surface = {"page": "page", "file": "file", "record": "log"}[step["entryType"]]
                    except KeyError:
                        expected_surface = None
                    first_visible_records.extend(
                        record for record in valid_by_step[step["id"]]
                        if record["surface"] == expected_surface
                    )
                for record in valid_by_step[step["id"]]:
                    run_surface_counts[record["surface"]] += 1
                    if record["surface"] == "page" and record.get("manualBy"):
                        manual_walkthroughs.add((step["id"], record["manualBy"]))
            for step in journey["steps"]:
                valid_records = valid_by_step[step["id"]]
                if not valid_records:
                    break
                rehearsal_reach += 1
            for step in journey["steps"]:
                valid_records = valid_by_step[step["id"]]
                if not valid_records:
                    break
                try:
                    expected_surface = {"page": "page", "file": "file", "record": "log"}[step["entryType"]]
                except KeyError:
                    expected_surface = None
                if not any(record["surface"] == expected_surface for record in valid_records):
                    break
                reach += 1
            if reach == len(journey["steps"]):
                complete_journeys.add(journey["id"])
            best_reach = max(best_reach, reach)
            best_rehearsal_reach = max(best_rehearsal_reach, rehearsal_reach)
            for surface, count in run_surface_counts.items():
                surface_counts[surface] += count
            run_rows.append({
                "runId": _run_id,
                "reach": reach,
                "rehearsalReach": rehearsal_reach,
                "surfaceCounts": run_surface_counts,
            })
        journey_rows.append({
            "id": journey["id"],
            "title": journey["title"],
            "reach": best_reach,
            "rehearsalReach": best_rehearsal_reach,
            "total": len(journey["steps"]),
            "surfaceCounts": surface_counts,
            "runs": run_rows,
            "manualWalkthroughs": [
                {"stepId": step_id, "manualBy": manual_by}
                for step_id, manual_by in sorted(manual_walkthroughs)
            ],
        })

    stale.difference_update(current_supporting_keys)
    for evidence_key, journey_ids in stale_journey_keys.items():
        if journey_ids & complete_journeys:
            stale.discard(evidence_key)
    all_journeys_complete = {journey["id"] for journey in acceptance["journeys"]} <= complete_journeys
    for run_id in stale_run_setup_ids:
        associated_journeys = run_journeys.get(run_id, set())
        superseded = bool(associated_journeys) and associated_journeys <= complete_journeys
        # 被作废且整个 run 已无有效步骤的 run-setup：已被其他 run 取代，carry-forward 又拒绝作废记录，不能让它卡住 Gate。
        dead = (
            run_id in invalidated_setup_ids and run_id not in live_stale_setup_ids and run_id not in run_with_valid_step
            and (bool(associated_journeys) or all_journeys_complete)
        )
        if superseded or dead:
            stale.discard(f"run-setup:{run_id}")

    suite_rows = []
    for suite_id, suite in suites_by_id.items():
        valid = any(
            evidence_record_valid(
                record,
                comparison_commit,
                repo=repo,
                package=package,
                expected_environment=suite["environment"],
                attempt_active=attempt_active,
            )
            for record in records_by_key.get(f"suite:{suite_id}", [])
        )
        suite_rows.append({"id": suite_id, "valid": valid})

    release_required = model.plan.get("releaseOrder") == "required"
    release_valid = any(
        evidence_record_valid(
            record,
            comparison_commit,
            repo=repo,
            package=package,
            attempt_active=attempt_active,
        )
        for record in records_by_key.get("release", [])
        if record["kind"] == "release"
    )
    state_acceptance = state["acceptance"]
    pending = _pending_amendments(state_acceptance["amendments"])
    unregistered = _contract_amendment_findings(package, repo, state_acceptance)
    first_visible_ticket = first_visible["ticketId"]
    return {
        "journeys": journey_rows,
        "suites": suite_rows,
        "staleEvidence": sorted(stale),
        "carriedForwardEvidence": carried_rows,
        "pendingAmendments": pending,
        "unregisteredAmendments": unregistered,
        "releaseRequired": release_required,
        "releaseValid": release_valid,
        "firstVisibleStep": {"step": first_visible["step"], "ticket": first_visible_ticket},
        "walkingSkeletonOverdue": (state["tickets"].get(first_visible_ticket) or {}).get("state") == "SATISFIED" and not first_visible_records,
    }


def _acceptance_status_recorded(
    package: Path,
    model: package_model.PackageModel,
    state: dict[str, Any],
    comparison_commit: str,
    *,
    attempt_active: bool,
) -> dict[str, Any]:
    """Compatibility alias for callers using the old 3.6 name."""
    return _acceptance_status(package, model, state, comparison_commit, attempt_active=attempt_active)


def _render_progress(
    package: Path,
    state: dict[str, Any],
    summary: dict[str, Any],
    attempt: str | None = None,
) -> str:
    model: package_model.PackageModel = summary["_model"]
    current = summary["attempt"]
    target = attempt or current
    history = summary["_history"]
    row = next((item for item in history if item.get("id") == target), None)
    if row is None:
        raise StateError(f"unknown Attempt: {target}")
    gate = row.get("gate") if isinstance(row.get("gate"), dict) else None
    verdict = gate.get("verdict") if gate else None
    lifecycle_value = "frozen" if verdict in TERMINAL_VERDICTS else "active"
    lifecycle = Lifecycle(target, lifecycle_value, gate)
    tickets_snapshot = state["tickets"]
    if target != current:
        archive_path = package / ".impl-package" / "attempts" / f"{target}.json"
        if archive_path.is_file():
            tickets_snapshot = _load_json(archive_path).get("tickets", {})
        else:
            tickets_snapshot = {}
        render_state = {**state, "tickets": tickets_snapshot, "evidenceIndex": {}, "activeCheckpoints": {}}
    else:
        render_state = state
    status = _acceptance_status(
        package,
        model,
        render_state,
        _head_commit(package),
        attempt_active=not lifecycle.frozen,
    )
    reaches = {row["id"]: row for row in status["journeys"]}
    blockers = [f"ticket:{key}" for key, value in tickets_snapshot.items() if value.get("state") == "BLOCKED"]
    lines = [
        f"# Attempt Progress · {target}",
        "",
        "> 由 `package render --view progress` 按需渲染，不直接编辑。",
        "",
        f"- Attempt: {target}",
        "- Composition: tickets=true, dag=false",
        f"- Lifecycle: {lifecycle.value}",
        f"- Latest gate: {lifecycle.gate_verdict}",
        f"- Blockers: {', '.join(blockers) if blockers else 'none'}",
    ]
    lines.extend(["", "## Journey Progress", ""])
    for journey in model.acceptance["journeys"]:
        progress = reaches[journey["id"]]
        total = len(journey["steps"])
        lines.append(
            f"- {journey['id']} 有效步骤走通 {progress['reach']}/{total} · "
            f"API 预演 {progress['rehearsalReach']}/{total}"
        )
    lines.extend(["", "## Required Suite Results", "", "| Suite | Kind | Scope | Latest conclusion |", "| --- | --- | --- | --- |"])
    valid_suites = {row["id"]: row["valid"] for row in status["suites"]}
    for suite_id, suite in model.acceptance["suitesById"].items():
        records = render_state["evidenceIndex"].get(f"suite:{suite_id}", [])
        latest = records[-1] if records else None
        valid = valid_suites.get(suite_id, False)
        conclusion = "supporting" if valid else ("待复验" if latest and latest["conclusion"] == "supporting" else latest["conclusion"] if latest else "none")
        if latest and latest.get("invalidatedBy") and not valid:
            conclusion = "待复验"
        lines.append(f"| {suite_id} | {suite['kind']} | {suite['scope']} | {conclusion} |")
    if not model.acceptance["suitesById"]:
        lines.append("| none | none | none | none |")
    lines.extend(["", "## Ticket Status", "", "| Ticket | State | Journey steps | Suites |", "| --- | --- | --- | --- |"])
    for identifier, ticket_state in tickets_snapshot.items():
        ticket = model.tickets_by_id.get(identifier)
        coverage = ticket["coverage"] if ticket else {"journeySteps": [], "suites": []}
        lines.append(
            f"| {identifier} | {ticket_state['state']} | {_escape(', '.join(coverage['journeySteps']) or 'none')} | "
            f"{_escape(', '.join(coverage['suites']) or 'none')} |"
        )
    lines.extend(["", "## Active Checkpoints", "", "| Subject | Status | Next action | Evidence |", "| --- | --- | --- | --- |"])
    checkpoints = render_state["activeCheckpoints"] if not lifecycle.frozen else {}
    if checkpoints:
        for subject, value in checkpoints.items():
            lines.append(f"| {subject} | active | {_escape(value['next'])} | {_escape(', '.join(value['evidence']) or 'none')} |")
    else:
        lines.append("| none | none | none | none |")
    lines.extend(["", "## Attempt History", "", "| Attempt | Lifecycle | Gate | Execution Record |", "| --- | --- | --- | --- |"])
    for item in history:
        item_gate = item.get("gate") if isinstance(item.get("gate"), dict) else None
        item_verdict = item_gate.get("verdict") if item_gate else None
        item_lifecycle = "frozen" if item_verdict in TERMINAL_VERDICTS else "active"
        lines.append(
            f"| {item['id']} | {item_lifecycle} | {item_verdict or 'open'} | {item['executionRecord']} |"
        )
    return "\n".join(lines) + "\n"


def _head_commit(package: Path) -> str:
    from .state_core import _run_git

    return _run_git(_repo_root(package), "rev-parse", "HEAD")


_v36_acceptance_status = _acceptance_status_recorded


def _validate_projections(package: Path, state: dict[str, Any], summary: dict[str, Any] | None = None) -> None:
    """3.7 has no progress/Execution Record projections; keep Ticket publication check."""
    del summary
    from .validate_state import _validate_state

    _validate_state(package, state, projections=True)
