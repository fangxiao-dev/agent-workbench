"""Journey evidence normalisation and validation (format 3.7)."""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from . import override as override_util
from .evidence_facts import (
    carried_forward_error,
    evidence_artifact_base,
    evidence_record_valid,
    review_home_relative,
)

from .state_core import (
    CONCLUSIONS,
    COMMIT_RE,
    TERMINAL_VERDICTS,
    StateError,
    TIMINGS,
    _is_ancestor,
    _validate_commit,
    _validate_iso_timestamp,
    _run_git_result,
)


# 复验路由：R1 文案/格式，R2 状态显隐，R3 因果链（见 run-acceptance）。
REVERIFY_ROUTES = ("R1", "R2", "R3")
ENTRY_SURFACES = {"page": "page", "file": "file", "record": "log"}


def _expected_surface(step: dict[str, Any]) -> str:
    return ENTRY_SURFACES[step["entryType"]]


def _evidence_artifact(package: Path, value: Any, field: str, *, must_exist: bool, local_ok: bool = False, allow_review_home: bool = False) -> str:
    """Review artifacts may live outside the package; review-home paths are checked syntactically only."""
    if isinstance(value, str) and value.strip().startswith("review-home:"):
        if not allow_review_home:
            raise StateError(f"{field}: review-home: paths are only valid for review evidence")
        if review_home_relative(value) is None:
            raise StateError(f"{field} must be a relative review-home path without '..': {value!r}")
        return value.strip().replace("\\", "/")
    return _package_relative_artifact(package, value, field, must_exist=must_exist, local_ok=local_ok)


def _package_relative_artifact(package: Path, value: Any, field: str, *, must_exist: bool, local_ok: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StateError(f"{field} must be a non-empty package-relative path")
    raw = value.strip().replace("\\", "/")
    path_value, separator, anchor_value = raw.partition("#")
    path = PurePosixPath(path_value)
    if path.is_absolute() or re.match(r"^[A-Za-z]:", raw) or raw.startswith("//") or ".." in path.parts or str(path) in {"", "."}:
        raise StateError(f"{field} must be package-relative: {value!r}")
    base = evidence_artifact_base(package, path) if local_ok else package
    resolved = (base / Path(*path.parts)).resolve()
    try:
        resolved.relative_to(base.resolve())
    except ValueError as exc:
        raise StateError(f"{field} escapes the package: {value!r}") from exc
    if must_exist and not resolved.exists():
        hint = "；截图若写在当前 worktree，先跑 evidence collect-qa --run <runId> 移到主工作区" if path.parts[:2] == ("output", "qa") else ""
        raise StateError(f"{field} does not exist: {path.as_posix()}{hint}")
    anchor = f"#{anchor_value}" if separator else ""
    return path.as_posix() + anchor


def _trace_action_method(event: dict[str, Any]) -> str | None:
    actions = {"click", "tap", "check", "press", "fill"}
    pending: list[Any] = [event]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                if key.casefold() in {"method", "apiname", "type", "name"} and isinstance(child, str):
                    method = child.rsplit(".", 1)[-1].casefold()
                    if method in actions:
                        return method
                if isinstance(child, (dict, list)):
                    pending.append(child)
        elif isinstance(value, list):
            pending.extend(value)
    return None


def _trace_action_description(event: dict[str, Any]) -> str:
    descriptors: list[str] = []
    pending: list[Any] = [event]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                if key.casefold() in {"selector", "params", "locator", "description", "locatordescription", "locator_description"}:
                    descriptors.append(child if isinstance(child, str) else json.dumps(child, ensure_ascii=False, sort_keys=True))
                elif isinstance(child, (dict, list)):
                    pending.append(child)
        elif isinstance(value, list):
            pending.extend(value)
    return " ".join(descriptors)


def _playwright_trace_actions(path: Path, control: str) -> tuple[bool, list[str]]:
    actions: list[str] = []
    found = False
    trace_files = 0
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if info.is_dir() or PurePosixPath(info.filename).suffix.casefold() != ".trace":
                    continue
                trace_files += 1
                with archive.open(info) as stream:
                    for line_number, line in enumerate(stream, start=1):
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                            raise StateError(f"Playwright trace JSONL 无法解析：{info.filename}:{line_number}: {exc}") from exc
                        if not isinstance(event, dict):
                            raise StateError(f"Playwright trace JSONL 事件必须是 object：{info.filename}:{line_number}")
                        method = _trace_action_method(event)
                        if method is None:
                            continue
                        description = _trace_action_description(event)
                        actions.append((method + (f" {description}" if description else ""))[:240])
                        if control.casefold() in description.casefold():
                            found = True
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError) as exc:
        raise StateError(f"Playwright trace 无法解析：{exc}") from exc
    if not trace_files:
        raise StateError("Playwright trace ZIP 未包含 *.trace JSONL 文件")
    return found, actions


def _validate_journey_surface_evidence(
    package: Path, step: dict[str, Any], record: dict[str, Any], *, live: bool = True,
) -> str | None:
    surface = record.get("surface")
    if surface not in {"page", "file", "api", "log"}:
        raise StateError("Journey evidence surface must be page, file, api, or log")
    artifact = record.get("artifact")
    relative = PurePosixPath(str(artifact).replace("\\", "/").partition("#")[0])
    base = evidence_artifact_base(package, relative)
    path = (base / Path(*relative.parts)).resolve()
    try:
        path.relative_to(base.resolve())
    except ValueError as exc:
        raise StateError("Journey evidence artifact must be package-relative") from exc

    if surface == "api":
        if "manualBy" in record or "artifactSha256" in record:
            raise StateError("API Journey evidence cannot include manualBy or artifactSha256")
        return None

    expected_surface = _expected_surface(step)
    if surface != expected_surface:
        raise StateError(f"Journey step {step['id']} entry type {step['entryType']} requires surface={expected_surface}")
    if live and not path.is_file():
        raise StateError(f"Journey {surface} artifact must be an existing package file: {record['artifact']}")

    if surface == "log":
        if "manualBy" in record or "artifactSha256" in record:
            raise StateError("log Journey evidence cannot include manualBy or artifactSha256")
        return None

    suffix = path.suffix.casefold()
    if surface == "page":
        if "artifactSha256" in record:
            raise StateError("page Journey evidence cannot include artifactSha256")
        if "testFile" in record or "testCase" in record:
            # R1 复验不截图：artifact 是组件测试的原始输出，记录写明测试文件与用例名。
            if record.get("route") != "R1":
                raise StateError("testFile/testCase (component test output as page evidence) is only valid with route R1")
            for field in ("testFile", "testCase"):
                if not isinstance(record.get(field), str) or not record[field].strip():
                    raise StateError(f"R1 test-output evidence requires a non-empty {field}")
            if "manualBy" in record:
                raise StateError("R1 test-output evidence cannot include manualBy")
            return None
        if "manualBy" in record:
            manual_by = record["manualBy"]
            if not isinstance(manual_by, str) or not manual_by.strip():
                raise StateError("manualBy must be a non-empty string")
            if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
                raise StateError(
                    "manualBy requires a package image artifact (.png, .jpg, .jpeg, .webp)；"
                    "截图不提交：放被 git 忽略的 output/qa/<runId>/，artifact 直接写该本地路径"
                )
            record["manualBy"] = manual_by.strip()
            return None
        if suffix != ".zip":
            raise StateError(
                "page Journey evidence requires a Playwright trace .zip or manualBy plus a package image "
                "(.png/.jpg/.jpeg/.webp；截图可放被 git 忽略的 output/qa/<runId>/)"
            )
        if not live:
            return None
        found, actions = _playwright_trace_actions(path, step["control"])
        if not found:
            actual = "; ".join(actions[:5]) or "none"
            raise StateError(
                f"Playwright trace must contain a click/tap/check/press/fill action for control "
                f"{step['control']!r}; actual actions: {actual}"
            )
        return None

    if "manualBy" in record:
        raise StateError("file Journey evidence cannot include manualBy")
    if suffix in {".md", ".txt", ".log"}:
        raise StateError(
            "file Journey artifact must not use .md, .txt, or .log；"
            "放该步产出的文件或接口返回本体（如 .json/.csv/.xlsx/.pdf）"
        )
    if not live:
        return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    recorded_digest = record.get("artifactSha256")
    if recorded_digest is not None and recorded_digest != digest:
        raise StateError("file Journey artifact sha256 does not match artifactSha256")
    return digest


def _validate_review_identity(record: dict[str, Any], context: str) -> None:
    """reviewGroup/reviewRound identify one exported review; old records may omit them."""
    if "reviewGroup" in record and (not isinstance(record["reviewGroup"], str) or not record["reviewGroup"].strip()):
        raise StateError(f"{context} reviewGroup must be non-empty text")
    if "reviewRound" in record and (type(record["reviewRound"]) is not int or record["reviewRound"] < 1):
        raise StateError(f"{context} reviewRound must be a positive integer")


def _evidence_field_error(kind: str, required: set[str], allowed: set[str], record: dict[str, Any]) -> str:
    missing = sorted(required - set(record))
    unknown = sorted(set(record) - allowed)
    return (
        f"3.7 {kind} evidence record has missing or unknown fields: "
        f"missing: {', '.join(missing) or '-'}; unknown: {', '.join(unknown) or '-'}"
    )


def _commit_or_error(repo: Path, value: Any, label: str) -> str:
    if not isinstance(value, str) or COMMIT_RE.fullmatch(value) is None:
        raise StateError(f"{label} must be a Git commit ID: {value!r}")
    return _validate_commit(repo, value)


def _is_live(model: Any) -> bool:
    """Hard artifact/trace checks only run against the working tree of an active Attempt."""
    if getattr(model, "at", None):
        return False
    state = getattr(model, "state", None)
    return not (isinstance(state, dict) and state.get("lifecycle") == "frozen")


def _comparison_commit(model: Any) -> str | None:
    state = getattr(model, "state", None)
    if isinstance(state, dict):
        attempt_id = state.get("attempt", {}).get("id") if isinstance(state.get("attempt"), dict) else None
        row = next(
            (item for item in state.get("attemptHistory", []) if isinstance(item, dict) and item.get("id") == attempt_id),
            None,
        )
        gate = row.get("gate") if isinstance(row, dict) else None
        if isinstance(gate, dict) and gate.get("verdict") in TERMINAL_VERDICTS:
            commit = gate.get("comparisonCommit")
            if isinstance(commit, str) and COMMIT_RE.fullmatch(commit):
                code, stdout, _ = _run_git_result(model.repo_root, "rev-parse", "--verify", f"{commit}^{{commit}}")
                if code == 0 and stdout.strip():
                    return stdout.strip()
    if getattr(model, "at", None):
        return model.at
    code, stdout, _ = _run_git_result(model.repo_root, "rev-parse", "--verify", "HEAD^{commit}")
    return stdout.strip() if code == 0 and stdout.strip() else None


def validate_evidence_record_hard(model: Any, record: dict[str, Any]) -> list[str]:
    """Per-record hard checks on a 3.7 evidence record (artifact, revision, surface/trace rules)."""
    if not isinstance(record, dict):
        return []
    package: Path = model.package_dir
    repo: Path = model.repo_root
    state = model.state or {}
    live = _is_live(model)
    comparison = _comparison_commit(model)
    kind = record.get("kind")
    issues: list[str] = []

    resolved_revision: str | None = None
    try:
        resolved_revision = _commit_or_error(repo, record.get("revision"), "evidence revision")
    except StateError as exc:
        issues.append(str(exc))
    if kind in {"journey-step", "run-setup", "suite"} and resolved_revision and comparison:
        if not _is_ancestor(repo, resolved_revision, comparison):
            issues.append(
                f"{kind} evidence revision {resolved_revision[:7]} is not an ancestor of comparison commit {comparison[:7]}"
            )

    carried = record.get("carriedForward")
    if carried is not None:
        error = carried_forward_error(carried)
        if error:
            issues.append(error)
        else:
            try:
                _commit_or_error(repo, carried["to"], "carriedForward.to")
            except StateError as exc:
                issues.append(str(exc))
    if "recordedAt" in record:
        try:
            _validate_iso_timestamp(record["recordedAt"], "evidence recordedAt")
        except StateError as exc:
            issues.append(str(exc))

    try:
        _evidence_artifact(
            package, record.get("artifact"), "evidence artifact",
            must_exist=live, local_ok=True, allow_review_home=kind == "review",
        )
    except StateError as exc:
        issues.append(str(exc))

    if kind == "journey-step":
        step = model.acceptance.get("steps", {}).get(record.get("stepId"))
        if step is not None:
            try:
                digest = _validate_journey_surface_evidence(package, step, dict(record), live=live)
            except StateError as exc:
                issues.append(str(exc))
            else:
                if record.get("surface") == "file":
                    recorded = record.get("artifactSha256")
                    if not isinstance(recorded, str) or re.fullmatch(r"[0-9a-f]{64}", recorded) is None:
                        issues.append("file surface requires artifactSha256 (64 lowercase hex)")
                    elif live and digest is not None and digest != recorded:
                        issues.append("file artifact sha256 does not match artifactSha256")
        if record.get("surface") != "file" and "artifactSha256" in record:
            issues.append("artifactSha256 is only valid for file surface")
        elif record.get("surface") == "file" and "artifactSha256" not in record:
            issues.append("file surface requires artifactSha256")
    elif kind == "run-setup":
        envs = {
            item.get("environment")
            for item in (state.get("evidenceIndex", {}).get(f"run-setup:{record.get('runId')}", []) or [])
            if isinstance(item, dict) and item.get("kind") == "run-setup"
        }
        if len(envs) > 1:
            issues.append(f"run-setup {record.get('runId')} must use one environment")
    elif kind == "review":
        try:
            _validate_review_identity(record, "review evidence")
        except StateError as exc:
            issues.append(str(exc))
    return issues


def _journey_step_records(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        record
        for records in (state.get("evidenceIndex") or {}).values()
        if isinstance(records, list)
        for record in records
        if isinstance(record, dict) and record.get("kind") == "journey-step"
    ]


def validate_evidence_index_hard(model: Any) -> list[str]:
    """Cross-record hard checks over the whole evidence index (run-setup, run env, handoff chain)."""
    state = model.state or {}
    acceptance = model.acceptance or {}
    steps = acceptance.get("steps", {})
    journeys = {journey["id"]: journey for journey in acceptance.get("journeys", [])}
    repo: Path = model.repo_root
    package: Path = model.package_dir
    index = state.get("evidenceIndex") or {}
    issues: list[str] = []

    all_records = [
        record
        for records in index.values()
        if isinstance(records, list)
        for record in records
        if isinstance(record, dict)
    ]
    setups_by_run: dict[str, list[dict[str, Any]]] = {}
    for record in all_records:
        if record.get("kind") == "run-setup":
            setups_by_run.setdefault(str(record.get("runId")), []).append(record)

    journey_steps = _journey_step_records(state)
    steps_by_run: dict[str, list[dict[str, Any]]] = {}
    for record in journey_steps:
        steps_by_run.setdefault(str(record.get("runId")), []).append(record)

    # One environment per run-setup runId.
    for run_id, setups in sorted(setups_by_run.items()):
        environments = {record.get("environment") for record in setups}
        if len(environments) > 1:
            issues.append(f"run-setup {run_id} must use one environment")

    comparison = _comparison_commit(model)
    attempt_row = state.get("attempt") if isinstance(state, dict) else None
    attempt_id = attempt_row.get("id") if isinstance(attempt_row, dict) else None
    waived = override_util.ordering_waived(package, attempt_id, "evidence add")

    def setup_is_usable(setup: dict[str, Any], environment: str) -> bool:
        if setup.get("kind") != "run-setup" or setup.get("environment") != environment:
            return False
        revision = setup.get("revision")
        if not isinstance(revision, str) or COMMIT_RE.fullmatch(revision) is None:
            return False
        if comparison is None:
            return True
        try:
            resolved = _validate_commit(repo, revision)
            return _is_ancestor(repo, resolved, comparison)
        except StateError:
            return False

    # One Journey and environment per run; every Journey run needs a usable run-setup.
    for run_id, records in sorted(steps_by_run.items()):
        identities = {(record.get("journeyId"), record.get("environment")) for record in records}
        if len(identities) > 1:
            issues.append(f"Journey run {run_id} must use one Journey and environment")
        environments = {record.get("environment") for record in records if isinstance(record.get("environment"), str)}
        setups = setups_by_run.get(run_id, [])
        if not waived:
            if not setups:
                issues.append(f"Journey runs missing run-setup: {run_id}")
            elif not any(setup.get("environment") in environments for setup in setups):
                issues.append(f"Journey run-setup environment must match its Journey run: {run_id}")
            elif not any(setup_is_usable(setup, setup.get("environment")) for setup in setups if setup.get("environment") in environments):
                issues.append(f"Journey run {run_id} 缺少有效 run-setup（revision 不是 comparison commit 的 ancestor）")

    # Handoff chain and ordering within each (runId, journeyId).
    records_by_run_journey: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in journey_steps:
        records_by_run_journey.setdefault((str(record.get("runId")), str(record.get("journeyId"))), []).append(record)

    for (run_id, journey_id), records in sorted(records_by_run_journey.items()):
        if waived:
            continue
        journey = journeys.get(journey_id)
        if journey is None:
            continue
        ordered_steps = journey["steps"]
        positions = {step["id"]: index for index, step in enumerate(ordered_steps)}
        by_position: dict[int, list[dict[str, Any]]] = {}
        for record in records:
            if record.get("stepId") in positions:
                by_position.setdefault(positions[record["stepId"]], []).append(record)

        for record in records:
            step_id = record.get("stepId")
            if step_id not in positions:
                continue
            position = positions[step_id]
            step = ordered_steps[position]
            handoff = step.get("handoff")
            chained = position > 0 and handoff is not None
            if not chained:
                continue
            previous_step = ordered_steps[position - 1]
            previous_records = by_position.get(position - 1, [])
            usable_previous = [
                item for item in previous_records
                if item.get("conclusion") == "supporting" and not item.get("invalidatedBy")
            ]
            context = f"Journey {journey_id} 第 {position + 1} 步 {step_id} 承接‘{handoff}’"
            if usable_previous:
                previous_record = usable_previous[-1]
                previous_output = previous_record.get("outputRef")
                if not isinstance(previous_output, str) or not previous_output.strip():
                    issues.append(
                        f"{context}无法核对：第 {position} 步 {previous_step['id']} 缺少 outputRef，"
                        "期望值为上一条记录的 outputRef"
                    )
                    continue
                actual_input = record.get("inputRef")
                if not isinstance(actual_input, str) or not actual_input.strip():
                    issues.append(
                        f"{context}缺少 inputRef；期望值为 {previous_output!r}，需与 {previous_step['id']} 的 outputRef 完全相等"
                    )
                elif actual_input != previous_output:
                    issues.append(
                        f"{context}的 inputRef 与 {previous_step['id']} outputRef 不一致；"
                        f"期望值为 {previous_output!r}，实际为 {actual_input!r}"
                    )
                continue
            if previous_records:
                issues.append(f"Journey run {run_id} cannot continue after a failed or invalidated step")
                continue
            inherited = record.get("inputRef")
            ok = isinstance(inherited, str) and any(
                item.get("runId") != run_id
                and item.get("journeyId") == journey_id
                and item.get("stepId") == previous_step["id"]
                and item.get("conclusion") == "supporting"
                and not item.get("invalidatedBy")
                and item.get("outputRef") == inherited
                for item in journey_steps
            )
            if not ok:
                issues.append(
                    f"Journey run {run_id} must start at {ordered_steps[0]['id']} 或承接为 null 的步骤；"
                    f"从有承接的步骤 {step_id} 起步时 inputRef 须等于其他 run 上一步 {previous_step['id']} 的 outputRef"
                )

        # First visible step object (outputRef of the journey's first step) must be new per run.
        first_step = ordered_steps[0]
        for record in records:
            if record.get("stepId") != first_step["id"]:
                continue
            output_ref = record.get("outputRef")
            if not isinstance(output_ref, str) or not output_ref.strip():
                continue
            for other_run, other_records in steps_by_run.items():
                if other_run == run_id:
                    continue
                if any(
                    output_ref in {other.get("inputRef"), other.get("outputRef")}
                    for other in other_records
                ):
                    issues.append(
                        f"第 1 步产出的对象 {output_ref!r} 已在 run {other_run} 中出现，"
                        f"每次 run 需新建业务对象；给 outputRef/inputRef 加 runId 前缀"
                    )

    # Global missing run-setup summary (kept for parity with 3.6 diagnostics).
    missing_setups = sorted(
        set(steps_by_run) - set(setups_by_run)
    )
    if missing_setups and not waived and not any("Journey runs missing run-setup" in issue for issue in issues):
        issues.append("Journey runs missing run-setup: " + ", ".join(missing_setups))
    return issues


def _validate_journey_evidence_index(
    package: Path,
    repo: Path,
    index: Any,
    acceptance: dict[str, Any],
    ticket_ids: set[str],
    *,
    live: bool,
) -> dict[str, list[dict[str, Any]]]:
    """Semantic validation and normalisation of a 3.7 evidenceIndex."""
    if not isinstance(index, dict):
        raise StateError("3.7 evidenceIndex must be an object keyed by evidenceKey")
    normalized: dict[str, list[dict[str, Any]]] = {}
    run_environments: dict[str, tuple[str, str]] = {}
    run_setup_environments: dict[str, str] = {}
    journey_run_environments: dict[str, str] = {}
    setup_run_ids: set[str] = set()
    journey_run_ids: set[str] = set()
    steps = acceptance["steps"]
    suites = acceptance["suitesById"]
    base_fields = {"kind", "artifact", "revision", "environment", "conclusion"}
    fields_by_kind = {
        "journey-step": {"runId", "journeyId", "stepId", "actor", "entry", "surface"},
        "run-setup": {"runId"},
        "suite": {"suiteId"},
        "review": {"ticket"},
        "release": set(),
    }
    optional_fields_by_kind = {
        "journey-step": {"inputRef", "outputRef", "manualBy", "artifactSha256", "route", "testFile", "testCase"},
        "review": {"reviewGroup", "reviewRound"},
    }
    for evidence_key, records in index.items():
        if not isinstance(evidence_key, str) or not evidence_key or not isinstance(records, list):
            raise StateError(f"evidenceIndex[{evidence_key}] must map an evidenceKey to a list")
        normalized[evidence_key] = []
        for record in records:
            if not isinstance(record, dict):
                raise StateError(f"evidenceIndex[{evidence_key}] record must be an object")
            kind = record.get("kind")
            if not isinstance(kind, str) or kind not in fields_by_kind:
                raise StateError(f"evidenceIndex[{evidence_key}] has invalid kind")
            required = base_fields | fields_by_kind[kind]
            allowed = required | optional_fields_by_kind.get(kind, set()) | {"invalidatedBy", "timing", "recordedAt", "carriedForward"}
            if not required <= set(record) or set(record) - allowed:
                raise StateError(f"evidenceIndex[{evidence_key}] " + _evidence_field_error(kind, required, allowed, record))
            if "carriedForward" in record and (message := carried_forward_error(record["carriedForward"])):
                raise StateError(f"evidenceIndex[{evidence_key}] {message}")
            if not isinstance(record["conclusion"], str) or record["conclusion"] not in CONCLUSIONS:
                raise StateError(f"evidenceIndex[{evidence_key}] has invalid conclusion")
            if "timing" in record and (not isinstance(record["timing"], str) or record["timing"] not in TIMINGS):
                raise StateError(f"evidenceIndex[{evidence_key}] has invalid timing")
            if "recordedAt" in record:
                _validate_iso_timestamp(record["recordedAt"], f"evidenceIndex[{evidence_key}] recordedAt")
            invalidated_by = record.get("invalidatedBy")
            if "invalidatedBy" in record and invalidated_by is not None and (not isinstance(invalidated_by, str) or not invalidated_by.strip()):
                raise StateError(f"evidenceIndex[{evidence_key}] invalidatedBy must be text or null")
            normalized_artifact = _evidence_artifact(
                package,
                record["artifact"],
                f"evidence {evidence_key}",
                must_exist=live,
                local_ok=True,
                allow_review_home=kind == "review",
            )
            for field in ("revision", "environment"):
                if not isinstance(record[field], str) or not record[field].strip():
                    raise StateError(f"evidence {evidence_key} {field} must be non-empty")
            copy = dict(record)
            copy["artifact"] = normalized_artifact
            copy["revision"] = _commit_or_error(repo, record["revision"], f"evidence {evidence_key} revision")
            if "carriedForward" in record:
                copy["carriedForward"] = {**record["carriedForward"], "to": _commit_or_error(repo, record["carriedForward"]["to"], f"evidence {evidence_key} carriedForward.to")}
            if kind == "journey-step":
                run_id, journey_id, step_id, entry = (record[field] for field in ("runId", "journeyId", "stepId", "entry"))
                if not all(isinstance(value, str) and value.strip() for value in (run_id, journey_id, step_id, entry)):
                    raise StateError(f"evidenceIndex[{evidence_key}] Journey fields must be non-empty strings")
                for field in ("inputRef", "outputRef"):
                    if field in record and (not isinstance(record[field], str) or not record[field].strip()):
                        raise StateError(f"evidenceIndex[{evidence_key}] {field} must be a non-empty business object identifier")
                if "route" in record and record["route"] not in REVERIFY_ROUTES:
                    raise StateError(f"evidenceIndex[{evidence_key}] route must be one of {', '.join(REVERIFY_ROUTES)}")
                if evidence_key != f"journey:{run_id}:{step_id}":
                    raise StateError(f"evidenceIndex[{evidence_key}] must use journey:<runId>:<stepId>")
                step = steps.get(step_id)
                if step is None or step["journeyId"] != journey_id:
                    raise StateError(f"evidenceIndex[{evidence_key}] references unknown Journey step: {journey_id}/{step_id}")
                if entry != step["operationEntry"]:
                    raise StateError(f"evidenceIndex[{evidence_key}] entry does not match the Spec operationEntry")
                if record.get("actor") != step["role"]:
                    raise StateError(
                        f"Journey evidence actor 与 Spec 不一致：实际为 {record.get('actor')!r}，"
                        f"Spec Journey 表 {journey_id}/{step_id} 允许的角色为 {step['role']!r}；走查人写在 manualBy"
                    )
                surface = record["surface"]
                if surface not in {"page", "file", "api", "log"}:
                    raise StateError(f"evidenceIndex[{evidence_key}] surface must be page, file, api, or log")
                if surface != "api" and surface != _expected_surface(step):
                    raise StateError(
                        f"Journey step {step_id} entry type {step['entryType']} requires surface={_expected_surface(step)}"
                    )
                digest = _validate_journey_surface_evidence(package, step, copy, live=live)
                if surface == "file":
                    if not isinstance(record.get("artifactSha256"), str) or re.fullmatch(r"[0-9a-f]{64}", record["artifactSha256"]) is None:
                        raise StateError(f"evidenceIndex[{evidence_key}] file surface requires artifactSha256")
                    if live and digest != record["artifactSha256"]:
                        raise StateError(f"evidenceIndex[{evidence_key}] file artifact sha256 does not match artifactSha256")
                elif "artifactSha256" in record:
                    raise StateError(f"evidenceIndex[{evidence_key}] artifactSha256 is only valid for file surface")
                environment_tuple = (journey_id, record["environment"])
                previous = run_environments.setdefault(run_id, environment_tuple)
                if previous != environment_tuple:
                    raise StateError(f"Journey run {run_id} must use one Journey and environment")
                journey_run_ids.add(run_id)
                journey_run_environments[run_id] = record["environment"]
            elif kind == "run-setup":
                run_id = record["runId"]
                if not isinstance(run_id, str) or not run_id.strip():
                    raise StateError(f"evidenceIndex[{evidence_key}] run-setup runId must be non-empty")
                if evidence_key != f"run-setup:{run_id}":
                    raise StateError(f"evidenceIndex[{evidence_key}] must use run-setup:<runId>")
                setup_run_ids.add(run_id)
                previous_environment = run_setup_environments.setdefault(run_id, record["environment"])
                if previous_environment != record["environment"]:
                    raise StateError(f"run-setup {run_id} must use one environment")
            elif kind == "suite":
                suite_id = record["suiteId"]
                if not isinstance(suite_id, str) or suite_id not in suites:
                    raise StateError(f"evidenceIndex[{evidence_key}] references unknown suite")
                if evidence_key != f"suite:{suite_id}":
                    raise StateError(f"evidenceIndex[{evidence_key}] must use suite:<suiteId>")
                expected_environment = suites[suite_id]["environment"]
                if record["environment"] != expected_environment:
                    raise StateError(
                        f"evidenceIndex[{evidence_key}] environment 与 Spec 不一致："
                        f"Spec Suite {suite_id} 要求 {expected_environment!r}，实际为 {record['environment']!r}；"
                        "environment 须与 Spec 逐字一致"
                    )
            elif kind == "review":
                ticket = record["ticket"]
                if not isinstance(ticket, str) or (ticket != "package" and ticket not in ticket_ids):
                    raise StateError(f"evidenceIndex[{evidence_key}] review ticket must be a known Ticket or package")
                if evidence_key != f"review:{ticket}":
                    raise StateError(f"evidenceIndex[{evidence_key}] must use review:<ticket>")
                _validate_review_identity(record, f"evidenceIndex[{evidence_key}]")
            elif evidence_key != "release":
                raise StateError("release evidence key must be release")
            normalized[evidence_key].append(copy)
    missing_setups = sorted(journey_run_ids - setup_run_ids)
    if missing_setups:
        raise StateError("Journey runs missing run-setup: " + ", ".join(missing_setups))
    mismatched_setups = sorted(
        run_id for run_id in journey_run_ids
        if run_setup_environments.get(run_id) != journey_run_environments.get(run_id)
    )
    if mismatched_setups:
        raise StateError("Journey run-setup environment must match its Journey run: " + ", ".join(mismatched_setups))
    return normalized


def _normalize_journey_evidence(
    package: Path,
    repo: Path,
    summary: dict[str, Any],
    state: dict[str, Any],
    comparison_commit: str,
    payload: Any,
    *,
    allow_ordering: bool = False,
    skipped: list[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    if not isinstance(payload, dict):
        raise StateError("evidence record must be an object")
    kind = payload.get("kind")
    fields_by_kind = {
        "journey-step": {"runId", "journeyId", "stepId", "actor", "entry", "surface"},
        "run-setup": {"runId"},
        "suite": {"suiteId"},
        "review": {"ticket"},
        "release": set(),
    }
    optional_fields_by_kind = {
        "journey-step": {"inputRef", "outputRef", "manualBy", "route", "testFile", "testCase"},
        "review": {"reviewGroup", "reviewRound"},
    }
    if not isinstance(kind, str) or kind not in fields_by_kind:
        raise StateError("3.7 evidence kind must be journey-step, run-setup, suite, review, or release")
    required = {"kind", "artifact", "revision", "environment", "conclusion"} | fields_by_kind[kind]
    allowed = required | optional_fields_by_kind.get(kind, set()) | {"evidenceKey", "invalidatedBy", "timing", "recordedAt"}
    if not required <= set(payload) or set(payload) - allowed:
        raise StateError(_evidence_field_error(kind, required, allowed, payload))
    record = {field: value for field, value in payload.items() if field != "evidenceKey"}
    if not isinstance(record["conclusion"], str) or record["conclusion"] not in CONCLUSIONS:
        raise StateError("invalid evidence conclusion")
    if kind == "journey-step":
        for field in ("inputRef", "outputRef"):
            if field in record and (not isinstance(record[field], str) or not record[field].strip()):
                raise StateError(f"Journey evidence {field} must be a non-empty business object identifier")
        if "route" in record and record["route"] not in REVERIFY_ROUTES:
            raise StateError(f"Journey evidence route must be one of {', '.join(REVERIFY_ROUTES)}")
    if "timing" in record and record["timing"] not in TIMINGS:
        raise StateError("invalid evidence timing")
    if "recordedAt" in record:
        _validate_iso_timestamp(record["recordedAt"], "evidence recordedAt")
    if "invalidatedBy" in record and record["invalidatedBy"] is not None and (not isinstance(record["invalidatedBy"], str) or not record["invalidatedBy"].strip()):
        raise StateError("evidence invalidatedBy must be text or null")
    for field in ("revision", "environment"):
        if not isinstance(record[field], str) or not record[field].strip():
            raise StateError(f"evidence {field} must be non-empty")
    record["artifact"] = _evidence_artifact(
        package, record["artifact"], "evidence artifact", must_exist=False, local_ok=True, allow_review_home=kind == "review",
    )
    record["revision"] = _commit_or_error(repo, record["revision"], "evidence revision")
    if kind in {"journey-step", "run-setup", "suite"} and not _is_ancestor(repo, record["revision"], comparison_commit):
        raise StateError(f"{kind} evidence revision {record['revision'][:7]} is not an ancestor of current HEAD {comparison_commit[:7]}")

    model = summary["_model"]
    acceptance = model.acceptance
    steps = acceptance["steps"]
    suites = acceptance["suitesById"]
    if kind == "journey-step":
        run_id, journey_id, step_id, actor, entry = (record[field] for field in ("runId", "journeyId", "stepId", "actor", "entry"))
        if not all(isinstance(value, str) and value.strip() for value in (run_id, journey_id, step_id, actor, entry)):
            raise StateError("Journey evidence runId, journeyId, stepId, actor, and entry must be non-empty")
        step = steps.get(step_id)
        if step is None or step["journeyId"] != journey_id:
            raise StateError(f"unknown Journey step: {journey_id}/{step_id}")
        if actor != step["role"]:
            raise StateError(
                f"Journey evidence actor 与 Spec 不一致：实际为 {actor!r}，"
                f"Spec Journey 表 {journey_id}/{step_id} 允许的角色为 {step['role']!r}；"
                "走查人写在 manualBy"
            )
        if entry != step["operationEntry"]:
            raise StateError("Journey evidence entry does not match the Spec operation entry")
        if record["surface"] not in {"page", "file", "api", "log"}:
            raise StateError("Journey evidence surface must be page, file, api, or log")
        if "artifactSha256" in payload:
            raise StateError("artifactSha256 is generated automatically for file Journey evidence")
        attempt_active = not summary["_lifecycle"].frozen
        run_setup = state["evidenceIndex"].get(f"run-setup:{run_id}", [])
        if not any(
            setup.get("kind") == "run-setup"
            # 按 setup 自己的 revision 校验：相对 HEAD 是否过期交给 Gate/impact。
            and _is_ancestor(repo, setup["revision"], comparison_commit)
            and evidence_record_valid(
                setup,
                setup["revision"],
                repo=repo,
                package=package,
                expected_environment=record["environment"],
                attempt_active=attempt_active,
            )
            for setup in run_setup
        ):
            message = (
                f"Journey run {run_id} 缺少有效 run-setup；请先运行 Plan 中的 Harness setup 与 Harness precheck 并登记 run-setup"
            )
            if allow_ordering:
                if skipped is not None:
                    skipped.append(message)
            else:
                raise StateError(message + override_util.hint())
        digest = _validate_journey_surface_evidence(package, step, record)
        if record["surface"] == "file":
            record["artifactSha256"] = digest
        evidence_key = f"journey:{run_id}:{step_id}"
    elif kind == "run-setup":
        run_id = record["runId"]
        if not isinstance(run_id, str) or not run_id.strip():
            raise StateError("run-setup runId must be non-empty")
        if any(
            existing.get("environment") != record["environment"]
            for existing in state["evidenceIndex"].get(f"run-setup:{run_id}", [])
            if existing.get("kind") == "run-setup"
        ):
            raise StateError(f"run-setup {run_id} must use one environment")
        evidence_key = f"run-setup:{run_id}"
    elif kind == "suite":
        suite_id = record["suiteId"]
        if not isinstance(suite_id, str) or suite_id not in suites:
            raise StateError(f"unknown required suite: {suite_id}")
        expected_environment = suites[suite_id]["environment"]
        if record["environment"] != expected_environment:
            raise StateError(
                f"suite {suite_id} evidence environment 与 Spec 不一致："
                f"Spec 要求 {expected_environment!r}，实际为 {record['environment']!r}；"
                "environment 须与 Spec 逐字一致"
            )
        evidence_key = f"suite:{suite_id}"
    elif kind == "review":
        ticket = record["ticket"]
        if not isinstance(ticket, str) or (ticket != "package" and ticket not in {item["id"] for item in model.tickets}):
            raise StateError("review evidence ticket must be a known Ticket or package")
        _validate_review_identity(record, "review evidence")
        evidence_key = f"review:{ticket}"
    else:
        evidence_key = "release"
    supplied_key = payload.get("evidenceKey")
    if supplied_key is not None and supplied_key != evidence_key:
        raise StateError(f"evidenceKey must be {evidence_key}")
    return evidence_key, record
