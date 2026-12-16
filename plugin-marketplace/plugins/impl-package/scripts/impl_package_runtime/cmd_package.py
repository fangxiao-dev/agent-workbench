"""package-level, amendment and render commands (format 3.7)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import package_model
from . import override as override_util
from . import retro as retro_util
from .acceptance import _acceptance_status, _render_progress
from .attempt_store import (
    _approve_ticket,
    _best_effort_result,
    _ensure_execution_record,
    _execution_record_path,
    _lifecycle_from_state,
    _read_execution_records,
    _ticket_snapshot,
    _write_attempt_archive,
)
from .cmd_evidence import _assert_mutable
from .cmd_gate import _owner_summary
from .gate_facts import terminal_delta_reviews
from .journey_evidence import _package_relative_artifact
from .plan_tickets import (
    _contract_baseline,
    _package_relative,
    _ticket_documents,
    _ticket_dependencies,
    _working_tree_blobs,
)
from .state_core import (
    FORMAT_VERSION,
    Lifecycle,
    PACKAGE_ID_RE,
    STATE_PATH,
    StateError,
    TERMINAL_VERDICTS,
    _is_ancestor,
    _load_json,
    _repo_relative,
    _repo_root,
    _run_git,
    _utc_timestamp,
    _validate_commit,
    _write_json,
)
from .validate_state import (
    _public,
    _validate_state,
    ready_tickets,
)


def command_archive_attempt(package: Path, attempt: str, revision: str) -> dict[str, Any]:
    state = _load_json(package / STATE_PATH)
    summary = _validate_state(package, state, projections=False)
    history = next((row for row in summary["_history"] if row["id"] == attempt), None)
    if history is None or not isinstance(history.get("gate"), dict) or history["gate"].get("verdict") not in TERMINAL_VERDICTS:
        raise StateError(f"Attempt {attempt} is not frozen in current history")
    repo = _repo_root(package)
    resolved = _validate_commit(repo, revision)
    state_path = (package / STATE_PATH).resolve().relative_to(repo).as_posix()
    try:
        historical = json.loads(_run_git(repo, "show", f"{resolved}:{state_path}"))
    except json.JSONDecodeError as exc:
        raise StateError(f"invalid historical state at {resolved}") from exc
    if not isinstance(historical, dict):
        raise StateError(f"historical state at {resolved} must be an object")
    historical_attempt = historical.get("attempt")
    if not isinstance(historical_attempt, dict) or historical_attempt.get("id") != attempt:
        raise StateError(f"historical state at {resolved} does not belong to Attempt {attempt}")
    tickets = _ticket_snapshot(historical.get("tickets"))
    document_ids = {document["id"] for document in _ticket_documents(package, attempt)}
    if set(tickets) != document_ids:
        raise StateError(f"historical Ticket state does not match Attempt {attempt} Ticket files")
    created = _write_attempt_archive(package, attempt, tickets)
    return {"attempt": attempt, "revision": resolved, "idempotent": not created}


def _reconcile_active_attempt(package: Path, current: dict[str, Any], model: package_model.PackageModel, attempt: str) -> dict[str, Any]:
    """Re-run of init on the active Attempt: add re-cut Tickets; never drop a Ticket."""
    recorded = current["attempt"].get("plan")
    if isinstance(recorded, str) and _repo_relative(_repo_root(package), recorded, "plan", must_exist=False) != model.plan["path"]:
        raise StateError(
            f"--plan {model.plan['path']} 与 state 记录的 Plan 不同：{recorded}；请运行 "
            f"`package init --attempt {attempt} --plan {recorded}`"
        )
    candidate = json.loads(json.dumps(current, ensure_ascii=False))
    tickets = candidate.get("tickets")
    added: list[str] = []
    if isinstance(tickets, dict):
        identifiers = [document["id"] for document in model.tickets]
        missing = sorted(set(tickets) - set(identifiers))
        if missing:
            raise StateError(
                f"state 中的 Ticket 在 tickets/ 中找不到：{', '.join(missing)}；init 不删票，"
                "请保留票文件，需要废弃时用 `ticket retire`"
            )
        added = [identifier for identifier in identifiers if identifier not in tickets]
        tickets.update({identifier: {"state": "PENDING"} for identifier in added})
    changed = bool(added)
    summary = _validate_state(package, candidate, projections=False)
    unreleased = [
        f"{identifier}（依赖新增的 {dependency}）"
        for identifier, edges in summary["_ticketDependencies"].items()
        if candidate["tickets"][identifier]["state"] == "SATISFIED"
        for kind, dependency in edges
        if kind in {"implementation", "acceptance"} and dependency in added
    ]
    if unreleased:
        raise StateError(
            f"已 SATISFIED 的 Ticket 新增了未释放入边：{', '.join(unreleased)}；先从这些票中撤掉该依赖行并运行 "
            "`package init`，再对它们运行 `ticket needs-revalidation <id> --expect SATISFIED --invalidated-by <reason>`，然后恢复依赖行"
        )
    if changed:
        _write_json(package / STATE_PATH, candidate)
    for document in model.tickets:
        _approve_ticket(package, document)
    result = _public(_validate_state(package, candidate, projections=True))
    if changed:
        result.update({"addedTickets": added})
    return result


def command_init(package: Path, attempt: str, plan: str) -> dict[str, Any]:
    if PACKAGE_ID_RE.fullmatch(package.name) is None:
        raise StateError("package directory must use an immutable date-prefixed ID")
    repo = _repo_root(package)
    plan_rel = _repo_relative(repo, plan, "plan", must_exist=False)
    plan_path = repo / plan_rel.split("#", 1)[0]
    if not plan_path.exists():
        raise StateError(
            f"plan does not exist: {plan_rel}；--plan 必须是相对仓库根的路径，"
            f"例如 {_package_relative(repo, package)}/<attempt>.patch-plan.yaml"
        )
    try:
        plan_path.resolve().relative_to(package.resolve())
    except ValueError as exc:
        raise StateError("current plan must be inside the package") from exc
    model = package_model.check_spec(package)
    if model.plan.get("path") != plan_rel.split("#", 1)[0]:
        raise StateError(f"--plan {plan_rel} does not match the loaded plan {model.plan.get('path')}")
    if model.plan["attemptId"] != attempt:
        raise StateError("--attempt does not match the plan Attempt ID")
    if model.plan["bundleReview"]["ownerApproval"]["status"] != "approved":
        raise StateError("package init requires plan.yaml bundleReview.ownerApproval.status=approved")
    path = package / STATE_PATH
    if path.exists():
        current = _load_json(path)
        recorded = current.get("attempt")
        current_id = recorded.get("id") if isinstance(recorded, dict) else None
        lifecycle = _lifecycle_from_state(current, current_id)
        if isinstance(recorded, dict) and current_id == attempt and not lifecycle.frozen:
            return _reconcile_active_attempt(package, current, model, attempt)
        if current_id == attempt:
            for document in model.tickets:
                _approve_ticket(package, document)
            return _public(_validate_state(package, current, projections=True))
        if not lifecycle.frozen:
            raise StateError("current Attempt is not terminal; refusing to replace state")
        _write_attempt_archive(package, current_id, current["tickets"])
        previous = current["attemptHistory"]
    else:
        previous = []
    history = list(previous)
    history.append({
        "id": attempt,
        "plan": model.plan["path"],
        "gate": None,
        "executionRecord": f"execution/{attempt}/execution-record.jsonl",
    })
    state: dict[str, Any] = {
        "formatVersion": FORMAT_VERSION,
        "attempt": {"id": attempt, "plan": model.plan["path"]},
        "attemptHistory": history,
        "tickets": {document["id"]: {"state": "PENDING"} for document in model.tickets},
        "evidenceIndex": {},
        "activeCheckpoints": {},
        "acceptance": {"contractBaseline": _contract_baseline(package, repo), "amendments": []},
    }
    execution_record = _execution_record_path(package, attempt)
    created_execution_record = not execution_record.exists()
    if created_execution_record:
        _ensure_execution_record(package, attempt)
    try:
        _validate_state(package, state, projections=False)
        _write_json(path, state)
        for document in model.tickets:
            _approve_ticket(package, document)
        summary = _validate_state(package, state, projections=True)
    except Exception:
        if created_execution_record and execution_record.exists():
            execution_record.unlink()
        raise
    return _public(summary)


def command_check_spec(
    package: Path,
    spec_value: str | None = None,
    acceptance_value: str | None = None,
) -> dict[str, Any]:
    """Validate the 3.7 contract bundle without state (read-only)."""
    model = package_model.check_spec(package, spec=spec_value, acceptance=acceptance_value)
    spec_rel = model.spec["repoPath"]
    acceptance_rel = model.spec["acceptanceRepoPath"]
    return {
        "spec": spec_rel,
        "acceptance": acceptance_rel,
        "valid": True,
        "journeys": len(model.acceptance["journeys"]),
        "steps": len(model.acceptance["steps"]),
        "rules": len(model.acceptance["rules"]),
        "suites": len(model.acceptance["suites"]),
    }


def _validate_findings(
    model: package_model.PackageModel,
    repo: Path,
    package: Path,
    comparison_commit: str,
) -> list[dict[str, Any]]:
    from .plan_tickets import _arrival_findings, _contract_amendment_findings, _post_gate_pending_findings

    state = model.state or {}
    acceptance_state = state.get("acceptance", {})
    findings: list[dict[str, Any]] = []
    findings.extend(_contract_amendment_findings(package, repo, acceptance_state))
    for ticket in model.tickets:
        if not ticket["arrivalPaths"]:
            findings.append({
                "code": "ticket-arrival-path-absent",
                "ticket": ticket["id"],
                "path": ticket["path"],
            })
    findings.extend(_arrival_findings(repo, package, model, comparison_commit))
    findings.extend(_post_gate_pending_findings({
        "_lifecycle": _lifecycle_from_state(state, state.get("attempt", {}).get("id")),
        "_acceptance": acceptance_state,
    }))
    return findings


def command_validate(package: Path, commit: str | None, *, check_arrival_paths: bool = True) -> dict[str, Any]:
    """Read-only validation of a 3.7 package with state (no progress projection check)."""
    repo = _repo_root(package)
    resolved = _validate_commit(repo, commit) if commit else None
    path = package / STATE_PATH
    if not path.exists():
        result: dict[str, Any] = {"active": False, "reason": "no-active-attempt", "commit": resolved}
        if check_arrival_paths:
            result["findings"] = []
        return result
    model = package_model.load(package)
    state = _load_json(path)
    summary = _validate_state(package, state, projections=True)
    state_tickets = state.get("tickets", {})
    result = {
        "formatVersion": FORMAT_VERSION,
        "attempt": state.get("attempt", {}).get("id"),
        "lifecycle": summary["lifecycle"],
        "predecessors": model.plan.get("predecessors", []),
        "composition": {"tickets": True, "dag": False},
        "tasks": 0,
        "tickets": len(model.tickets),
        "readyTickets": ready_tickets(model.dependencies, state_tickets) if state_tickets else [],
        "gate": summary["gate"],
    }
    if check_arrival_paths:
        comparison_commit = resolved or _run_git(repo, "rev-parse", "HEAD")
        result["findings"] = _validate_findings(model, repo, package, comparison_commit)
        result["comparisonCommit"] = comparison_commit
    result.update({"active": True, "commit": resolved})
    return result


def command_refresh_progress(package: Path) -> dict[str, Any]:
    raise StateError(
        "package refresh-progress is retired in format 3.7; progress is no longer stored. "
        f"Render on demand instead: python impl_package_state.py --package \"{package}\" package render --view progress"
    )


def command_render(package: Path, view: str, attempt: str | None = None) -> str:
    """Read-only render to stdout: progress | gate | execution-record."""
    if view not in {"progress", "gate", "execution-record"}:
        raise StateError(f"unknown render view: {view}; expected progress, gate, or execution-record")
    state_path = package / STATE_PATH
    if not state_path.is_file():
        raise StateError("state.json does not exist; run package init first")
    state = _load_json(state_path)
    summary = _validate_state(package, state, projections=False)
    target = attempt or summary["attempt"]
    history = summary["_history"]
    row = next((item for item in history if item.get("id") == target), None)
    if row is None:
        raise StateError(f"unknown Attempt: {target}")
    if view == "progress":
        return _render_progress(package, state, summary, attempt=target)
    if view == "execution-record":
        record_path = _execution_record_path(package, target)
        if not record_path.is_file():
            raise StateError(f"execution record not found for Attempt {target}: execution/{target}/execution-record.jsonl")
        records = _read_execution_records(package, target, strict=True)
        lines = [f"# Execution Record · {target}", ""]
        for record in records:
            lines.append(f"## {record['id']} · {record['purpose']}")
            lines.append("")
            lines.append(f"- Subject: {record['subject']}")
            lines.append(f"- Title: {record['title']}")
            if record.get("nextAction") is not None:
                lines.append(f"- Next action: {record['nextAction']}")
            lines.extend(["", "### Evidence", ""])
            evidence = record.get("evidence") or []
            if evidence:
                lines.extend(f"- {item}" for item in evidence)
            else:
                lines.append("- none")
            lines.extend(["", "### Content", "", record["content"], ""])
        return "\n".join(lines).rstrip() + "\n"
    if view == "gate":
        gate = row.get("gate")
        if not isinstance(gate, dict):
            raise StateError(f"Attempt {target} has no Gate record")
        comparison_commit = gate["comparisonCommit"]
        try:
            model = package_model.load(package, at=comparison_commit)
        except StateError:
            model = summary["_model"]
        status = _acceptance_status(
            package,
            model,
            state,
            comparison_commit,
            attempt_active=gate["verdict"] not in TERMINAL_VERDICTS,
        )
        lines = [
            "# Gate\n",
            f"- Verdict: {gate['verdict']}\n",
            f"- Attempt: {target}\n",
            f"- Comparison commit: {comparison_commit}\n",
            f"- Reason: {gate['reason']}\n",
            "\n",
        ]
        try:
            retro_data = retro_util.collect(package, target)
        except Exception:
            retro_data = None
        lines.extend(_owner_summary(
            status, comparison_commit, gate["verdict"], gate["reason"],
            override_util.trail_escapes(package, target), terminal_delta_reviews(package, target),
            retro_data,
        ))
        lines.append("\n## Evidence\n")
        if gate.get("evidence"):
            lines.extend(f"- {item}\n" for item in gate["evidence"])
        else:
            lines.append("- none\n")
        lines.append("\n## Durable Deltas\n")
        if gate.get("durableDeltas"):
            lines.extend(f"- {item['deltaId']}: {item['statement']}\n" for item in gate["durableDeltas"])
        else:
            lines.extend(("- none\n", f"- Reason: {gate.get('noDurableDeltaReason') or 'none'}\n"))
        return "".join(lines)
    raise StateError(f"unknown render view: {view}")


AMENDMENT_CONTRACT_FILES = package_model.CONTRACT_FILES


def _amendment_post_gate(summary: dict[str, Any], *, requested: bool = True) -> bool:
    """Amendments stay editable after a terminal Gate pass (text-only corrections); any other frozen Attempt stays closed."""
    lifecycle: Lifecycle = summary["_lifecycle"]
    if not lifecycle.frozen:
        return False
    if lifecycle.gate_verdict == "pass" and requested:
        return True
    hint = "; pass --post-gate to register a text-only correction after a Gate pass" if lifecycle.gate_verdict == "pass" else ""
    raise StateError(f"Attempt {summary['attempt']} is frozen by terminal Gate {lifecycle.gate_verdict}{hint}")


def _post_gate_spec_drift(frozen: package_model.PackageModel, current: package_model.PackageModel) -> list[str]:
    """Wording may change; anything Gate evidence binds to (steps, entries, suites, rule bindings) may not."""
    def steps(model: package_model.PackageModel) -> dict[str, Any]:
        return {
            key: {field: value for field, value in row.items() if field != "expected"}
            for key, row in model.acceptance["steps"].items()
        }
    frozen_suites = [{k: v for k, v in suite.items()} for suite in frozen.acceptance["suites"]]
    current_suites = [{k: v for k, v in suite.items()} for suite in current.acceptance["suites"]]
    return [name for name, same in (
        ("Journey steps", steps(frozen) == steps(current)),
        ("Required Suites", frozen_suites == current_suites),
        ("Rule-to-Suite bindings", {r["id"]: r["suiteId"] for r in frozen.acceptance["rules"]} == {r["id"]: r["suiteId"] for r in current.acceptance["rules"]}),
    ) if not same]


def command_amendment_add(
    package: Path,
    identifier: str,
    summary_text: str,
    affected: list[str],
    artifact: str | None = None,
    tickets: list[str] | None = None,
    post_gate: bool = False,
) -> dict[str, Any]:
    state = _load_json(package / STATE_PATH)
    summary = _validate_state(package, state, projections=False)
    frozen = _amendment_post_gate(summary, requested=post_gate)
    if not isinstance(identifier, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", identifier) is None:
        raise StateError("amendment --id must be non-empty identifier text")
    if not isinstance(summary_text, str) or not summary_text.strip():
        raise StateError("amendment --summary must be non-empty")
    if not affected:
        raise StateError("amendment requires at least one --affected path")
    normalized_affected = [
        _package_relative_artifact(package, value, "amendment affected", must_exist=False)
        for value in affected
    ]
    if any("#" in value for value in normalized_affected) or len(set(normalized_affected)) != len(normalized_affected):
        raise StateError("amendment affected paths must be unique package-relative paths without anchors")
    wrong = [value for value in normalized_affected if value not in AMENDMENT_CONTRACT_FILES]
    if wrong:
        raise StateError(
            f"amendment --affected must name changed contract files ({', '.join(AMENDMENT_CONTRACT_FILES)}), got: {', '.join(wrong)}; "
            "repeat --affected once per file, and record impacted Tickets with --tickets"
        )
    missing_files = [value for value in normalized_affected if not (package / value).is_file()]
    if missing_files:
        raise StateError(f"amendment --affected names a contract file that does not exist: {', '.join(missing_files)}")
    ticket_ids = list(dict.fromkeys(item.strip() for item in (tickets or [])))
    unknown_tickets = [item for item in ticket_ids if item not in state["tickets"]]
    if unknown_tickets:
        raise StateError(f"amendment --tickets names unknown Ticket(s): {', '.join(unknown_tickets)}")
    repo = _repo_root(package)
    if frozen and set(normalized_affected) & {"spec.md", "acceptance.yaml"}:
        gate = summary["_lifecycle"].gate or {}
        try:
            frozen_model = package_model.load(package, at=gate.get("comparisonCommit"))
        except StateError as exc:
            raise StateError(f"cannot read frozen contract for post-Gate drift check: {exc}") from exc
        drift = _post_gate_spec_drift(frozen_model, summary["_model"])
        if drift:
            raise StateError(
                f"post-Gate amendment may change only wording; contract differs from the Gate contract in: {', '.join(drift)}; "
                "a change to what Gate evidence binds to needs a new Attempt"
            )
    affected_blobs = _working_tree_blobs(repo, package, normalized_affected)
    row = {
        "id": identifier,
        "summary": summary_text.strip(),
        "affected": normalized_affected,
        "affectedBlobs": {name: affected_blobs.get(name) for name in normalized_affected},
        "artifact": _package_relative_artifact(package, artifact or normalized_affected[0], "amendment artifact", must_exist=True),
        "status": "PENDING",
        "createdAt": _utc_timestamp(),
    }
    if ticket_ids:
        row["tickets"] = ticket_ids
    amendments = state["acceptance"]["amendments"]
    current = next((item for item in amendments if item["id"] == identifier), None)
    if current is not None:
        if any(current.get(key) != row[key] for key in row if key not in {"status", "createdAt"}):
            raise StateError(f"amendment {identifier} already exists with different content; use a new id")
        return {"id": identifier, "status": current["status"], "idempotent": True}
    candidate = json.loads(json.dumps(state, ensure_ascii=False))
    candidate["acceptance"]["amendments"].append(row)
    _validate_state(package, candidate, projections=False)
    _write_json(package / STATE_PATH, candidate)
    _best_effort_result(package, summary["attempt"], {
        "subject": f"amendment:{identifier}", "transition": "amendment", "id": identifier,
        "from": None, "to": "PENDING", "outcome": "PENDING", **({"postGate": True} if frozen else {}),
    })
    return {"id": identifier, "status": "PENDING", "idempotent": False}


def command_amendment_confirm(
    package: Path,
    identifier: str,
    confirmed_by: str,
    confirmed_revision: str | None,
) -> dict[str, Any]:
    state = _load_json(package / STATE_PATH)
    summary = _validate_state(package, state, projections=False)
    frozen = _amendment_post_gate(summary)
    if not isinstance(confirmed_by, str) or not confirmed_by.strip():
        raise StateError("--confirmed-by must be non-empty")
    repo = _repo_root(package)
    head = _run_git(repo, "rev-parse", "HEAD")
    revision = _validate_commit(repo, confirmed_revision or head)
    if not _is_ancestor(repo, revision, head):
        raise StateError("--confirmed-revision must be an ancestor of current HEAD")
    current = next((item for item in state["acceptance"]["amendments"] if item["id"] == identifier), None)
    if current is None:
        raise StateError(f"unknown amendment: {identifier}")
    successor = next((row["id"] for row in state["acceptance"]["amendments"] if identifier in row.get("supersedes", [])), None)
    if successor is not None:
        raise StateError(f"amendment {identifier} is superseded by {successor}; confirm {successor} instead")
    current_blobs = current.get("affectedBlobs", {})
    current_working_blobs = _working_tree_blobs(repo, package, current["affected"])
    changed = [
        path for path in current["affected"]
        if current_blobs.get(path) != current_working_blobs.get(path)
    ]
    if changed:
        raise StateError(f"amendment {identifier} no longer matches affected file contents: {', '.join(changed)}; "
            f"register a new amendment covering the current contract files, run `amendment supersede --id {identifier} --by <new id>`, and confirm the new one")
    if current["status"] == "CONFIRMED":
        if current["confirmedBy"] == confirmed_by.strip() and current["confirmedRevision"] == revision:
            return {"id": identifier, "status": "CONFIRMED", "idempotent": True}
        raise StateError(f"amendment {identifier} already has a different confirmation")
    if current["status"] != "PENDING":
        raise StateError(f"amendment {identifier} is {current['status']}; only PENDING amendments can be confirmed")
    candidate = json.loads(json.dumps(state, ensure_ascii=False))
    row = next(item for item in candidate["acceptance"]["amendments"] if item["id"] == identifier)
    row.update({"status": "CONFIRMED", "confirmedBy": confirmed_by.strip(), "confirmedRevision": revision, "confirmedAt": _utc_timestamp()})
    _validate_state(package, candidate, projections=False)
    _write_json(package / STATE_PATH, candidate)
    _best_effort_result(package, summary["attempt"], {
        "subject": f"amendment:{identifier}", "transition": "amendment", "id": identifier,
        "from": "PENDING", "to": "CONFIRMED", "outcome": "CONFIRMED", **({"postGate": True} if frozen else {}),
    })
    return {"id": identifier, "status": "CONFIRMED", "idempotent": False}


def _amendment_transition(package: Path, mutate: Any, subject_id: str, to: str, outcome_extra: dict[str, Any]) -> dict[str, Any]:
    state = _load_json(package / STATE_PATH)
    summary = _validate_state(package, state, projections=False)
    frozen = _amendment_post_gate(summary)
    candidate = json.loads(json.dumps(state, ensure_ascii=False))
    idempotent = mutate(candidate["acceptance"]["amendments"])
    if idempotent:
        return {"id": subject_id, "status": to, "idempotent": True}
    _validate_state(package, candidate, projections=False)
    _write_json(package / STATE_PATH, candidate)
    _best_effort_result(package, summary["attempt"], {
        "subject": f"amendment:{subject_id}", "transition": "amendment", "id": subject_id,
        "from": "PENDING", "to": to, "outcome": to, **outcome_extra, **({"postGate": True} if frozen else {}),
    })
    return {"id": subject_id, "status": to, "idempotent": False, **outcome_extra}


def command_amendment_supersede(package: Path, identifier: str, by: str) -> dict[str, Any]:
    """Mark an existing amendment as covered by a later one; superseded amendments no longer block the Gate."""
    def mutate(amendments: list[dict[str, Any]]) -> bool:
        old = next((row for row in amendments if row["id"] == identifier), None)
        new = next((row for row in amendments if row["id"] == by), None)
        if old is None or new is None or identifier == by:
            raise StateError(f"amendment supersede needs two distinct existing amendments: --id {identifier} --by {by}")
        if identifier in new.get("supersedes", []):
            return True
        if old["status"] != "PENDING":
            raise StateError(f"amendment {identifier} is {old['status']}; only PENDING amendments can be superseded")
        if new["status"] == "WITHDRAWN":
            raise StateError(f"amendment {by} is WITHDRAWN and cannot supersede {identifier}")
        missing = [path for path in old["affected"] if path in AMENDMENT_CONTRACT_FILES and path not in new["affected"]]
        if missing:
            raise StateError(f"amendment {by} must also list affected {', '.join(missing)} so that superseded {identifier} stays covered")
        new["supersedes"] = [*new.get("supersedes", []), identifier]
        return False
    return _amendment_transition(package, mutate, identifier, "SUPERSEDED", {"supersededBy": by})


def command_amendment_withdraw(package: Path, identifier: str, reason: str) -> dict[str, Any]:
    """Withdraw a PENDING amendment that no longer applies; it stays in state for the audit trail but never blocks the Gate."""
    if not isinstance(reason, str) or not reason.strip():
        raise StateError("amendment withdraw --reason must be non-empty")

    def mutate(amendments: list[dict[str, Any]]) -> bool:
        row = next((item for item in amendments if item["id"] == identifier), None)
        if row is None:
            raise StateError(f"unknown amendment: {identifier}")
        if row["status"] == "WITHDRAWN":
            return True
        if row["status"] != "PENDING":
            raise StateError(f"amendment {identifier} is {row['status']}; only PENDING amendments can be withdrawn")
        row.update({"status": "WITHDRAWN", "withdrawnReason": reason.strip(), "withdrawnAt": _utc_timestamp()})
        return False
    return _amendment_transition(package, mutate, identifier, "WITHDRAWN", {"reason": reason.strip()})


def command_sync_predecessors(package: Path) -> dict[str, Any]:
    raise StateError(
        "package sync-predecessors is retired in format 3.7: predecessors live only in plan.yaml "
        "and are no longer copied into state.json"
    )
