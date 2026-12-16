"""State-changing review round and finding commands."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from review_ledger import (
    ledger_package,
    resolve_review_home_ref,
    review_home,
    review_home_ref,
    resolve_commit,
    resolve_repo_root,
    validate_ledger_path,
)
from plan_guard import baseline, check_code_commit, check_plan_commit, plan_passed
from review_next import command, payload
from review_rules import CODE_ROUND_CAP, GROUP_CHAIN_WARN, PLAN_WARN_ROUND, REOPEN_ROOT_CUT
from review_state import (
    all_findings,
    all_rounds,
    blocking,
    build_report_facts,
    chain_depth,
    chain_view,
    default_phase,
    default_tracks,
    expected_round_identity,
    fresh_group,
    full_scope_phase,
    group_numbers,
    load,
    parse_findings_section,
    parse_report_header,
    resolve_report_path,
    group_findings,
    group_rounds,
    group_status,
    plan_cleared,
    latest_group,
    ledger_review_head,
    next_finding_id,
    next_seq,
    overall,
    plan_streak,
    read_report_header,
    report_facts,
    rounds_used,
    save,
    sibling_states,
    state_path,
    triage_done_rows,
    unhandled_fail_rounds,
)


OVERRIDE_HINT = '；若只是流程顺序问题，可加 --override "<理由>" 跳过'


def override_reason(value) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


def emit(value: dict) -> int:
    print(json.dumps(value, ensure_ascii=False, indent=2))
    return 0


def group_or_tail(ledger: Path, group: str | None) -> str:
    return group or latest_group(ledger) or ""


def require_latest_group(ledger: Path, group: str | None) -> str:
    value = group_or_tail(ledger, group)
    if not value:
        raise ValueError("no review group yet; open one first")
    return value


def current_open(state: dict, group: str | None = None) -> dict:
    rounds = state["rounds"]
    if not rounds or rounds[-1]["closed"]:
        raise ValueError("no open round; run `open` first")
    if group is not None and rounds[-1]["group"] != group:
        raise ValueError(f"the open round belongs to group {rounds[-1]['group']}, not {group}")
    return rounds[-1]


def require_own_group(ledger: Path, group: str, verb: str) -> None:
    for path, state in sibling_states(ledger)[1:]:
        if any(round_["group"] == group for round_ in state["rounds"]):
            owner = path.name[: -len(".rounds.json")] + ".md"
            raise ValueError(f"组 {group} 属于 {owner}，只能{verb}本 ledger 的组")


def check_predecessor(ledger: Path, group: str, predecessor: str, *, override: str = "") -> None:
    if predecessor == group:
        raise ValueError("a group cannot succeed itself")
    if group_rounds(ledger, group):
        raise ValueError("--succeeds belongs on the first round of a fresh group")
    require_own_group(ledger, predecessor, "接替")
    previous = group_status(ledger, predecessor)
    if not (previous["complete"] or previous["capReached"]) and not override:
        raise ValueError(
            f"predecessor group {predecessor} is {previous['state']}; a fresh group follows a complete group or one at the code-round cap"
            + OVERRIDE_HINT
        )
    rounds = all_rounds(ledger)
    leftovers = unhandled_fail_rounds(predecessor, rounds, [f for _, _, f in all_findings(ledger)],
                                      triage_done_rows(ledger), build_report_facts(ledger, rounds))
    if leftovers and not override:
        round_ = max(leftovers, key=lambda r: r.get("closeSeq", 0))
        raise ValueError(
            f"group {predecessor} still has an untriaged FAIL round ({round_['round']}); "
            "triage it with `triage add` or `triage done` before starting a fresh group"
            + OVERRIDE_HINT
        )


def take_over(state: dict, predecessor: str, group: str) -> list[str]:
    moved: list[str] = []
    for finding in state["findings"]:
        if finding["group"] == predecessor and blocking(finding):
            finding["group"], finding["from"] = group, predecessor
            moved.append(finding["id"])
    return moved


def check_group_owner(ledger: Path, group: str) -> None:
    own_state = state_path(ledger)
    for path, state in sibling_states(ledger):
        if path == own_state or not any(round_["group"] == group for round_ in state["rounds"]):
            continue
        other = ledger.parent / (path.name[: -len(".rounds.json")] + ".md")
        raise ValueError(
            f"group {group} already belongs to {path.name} in this review directory; "
            f"改正：回原 ledger 续审 `review_rounds.py status --ledger \"{other}\" --group {group}`，"
            f"或在本 ledger 省略 --group 开新组 `review_rounds.py open --ledger \"{ledger}\"`；"
            "事后给多张票补登时，组名在审阅目录内全局唯一，每张票用不同组名（如 <package>-0N-g1）"
        )


def open_defaults(ledger: Path, group: str | None, phase: str | None, succeeds: str | None,
                  tracks: list[str] | None) -> tuple[str, str, str | None, list[str]]:
    """Effective group, phase, succeeds and track specs of an `open`."""
    tail = latest_group(ledger)
    if group is None:
        if tail is None:
            group = f"g{max(group_numbers(all_rounds(ledger)), default=0) + 1}"
        else:
            status = group_status(ledger, tail)
            group = fresh_group(all_rounds(ledger), tail) if (status["complete"] or status["capReached"]) else tail
    if succeeds is None and not group_rounds(ledger, group) and tail and group != tail:
        previous = group_status(ledger, tail)
        if previous["complete"] or previous["capReached"]:
            succeeds = tail
    phase = phase or default_phase(ledger, group)
    return group, phase, succeeds, tracks or default_tracks(phase, chain_view(ledger)[0])[0]


SAFETY_RISK_SIGNALS = (
    "permission-tenant-privacy",
    "idempotency-data-integrity",
    "concurrency-timing-retry-recovery",
    "external-side-effect",
    "migration-compatibility",
)


def _has_track(tracks: dict, label: str) -> bool:
    return any(name == label or name.startswith(label + "=") for name in tracks)


def terminal_final_warnings(ledger: Path, tracks: dict) -> list[str]:
    """Remind the parent when terminal-final tracks may omit an applicable Track B or Safety leaf."""
    package = ledger_package(ledger)
    if package is None:
        return []
    runtime_scripts = Path(__file__).resolve().parents[3] / "scripts"
    if str(runtime_scripts) not in sys.path:
        sys.path.insert(0, str(runtime_scripts))
    try:
        from impl_package_runtime import package_model
        assessment = package_model.check_spec(package).package.get("assessment") or {}
    except Exception:
        return []
    warnings: list[str] = []
    surfaces = assessment.get("surfaces") or {}
    if isinstance(surfaces, dict) and any(isinstance(items, list) and items for items in surfaces.values()) \
            and not _has_track(tracks, "Track B"):
        warnings.append(
            'package.yaml assessment.surfaces 非空，本轮 terminal-final tracks 未包含 Track B；'
            '按 Track B admission 判断是否应加 --track "Track B"'
        )
    risk_signals = set(assessment.get("riskSignals") or []) if isinstance(assessment, dict) else set()
    hits = [signal for signal in SAFETY_RISK_SIGNALS if signal in risk_signals]
    if hits and not _has_track(tracks, "Safety"):
        warnings.append(
            f"package.yaml assessment.riskSignals 命中 {', '.join(hits)}，本轮 terminal-final tracks 未包含 Safety；"
            '按 Safety admission 判断是否应加 --track "Safety"'
        )
    return warnings


def open_round(args) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    path = state_path(ledger)
    state = load(path)
    if state["rounds"] and not state["rounds"][-1]["closed"]:
        raise ValueError(f"round {state['rounds'][-1]['round']} is still open; record every track first")
    group, phase, succeeds, labels = open_defaults(ledger, args.group, args.phase, args.succeeds, args.track)
    override = override_reason(getattr(args, "override", None))
    ledger_phase = full_scope_phase(ledger)
    if phase == "topic" and ledger_phase != "topic":
        raise ValueError("topic phase requires a topic ledger")
    if ledger_phase == "topic" and phase in ("initial", "terminal-final"):
        raise ValueError("topic ledger full-scope rounds must use topic phase")
    check_group_owner(ledger, group)
    tracks: dict = {}
    for spec in labels:
        label, _, leaf = spec.partition("=")
        label = label.strip()
        if not label or label in tracks:
            raise ValueError(f"empty or duplicate track: {spec!r}")
        tracks[label] = {"leaf": leaf.strip() or None, "verdict": None, "report": None}
    is_plan = phase == "plan"
    used = rounds_used(ledger, group, is_plan)
    warnings: list[str] = []
    if phase == "terminal-final":
        warnings.extend(terminal_final_warnings(ledger, tracks))
    if is_plan:
        streak = plan_streak(ledger, group)
        if streak + 1 >= PLAN_WARN_ROUND:
            warnings.append(
                f"plan round {streak + 1} of group {group} since its last passed plan round: check whether the review is stuck in local detail and whether the requirement can be narrowed at its root"
            )
    else:
        if used >= CODE_ROUND_CAP and not override:
            raise ValueError(
                f"group {group} has used {used} code rounds (cap {CODE_ROUND_CAP}); open the next round with a fresh group id (--succeeds)"
                + OVERRIDE_HINT
            )
        existing = group_rounds(ledger, group)
        gaps = [f["id"] for _, _, f in group_findings(ledger, group) if f["source"] == "plan-gap" and blocking(f)]
        if gaps:
            raise ValueError(f"plan gaps are still open ({', '.join(gaps)}); revise the plan and verify it in a plan round first")
        if any(r["phase"] == "plan" for r in existing) and not plan_cleared(
            existing, [f for _, _, f in group_findings(ledger, group)]
        ) and not override:
            raise ValueError(
                f"group {group} has no plan round closed with PASS; the plan must pass before code is reviewed"
                + OVERRIDE_HINT
            )
    taken: list[str] = []
    if succeeds:
        check_predecessor(ledger, group, succeeds, override=override)
        depth = chain_depth(ledger, succeeds) + 1
        if depth >= GROUP_CHAIN_WARN:
            warnings.append(
                f"{depth} fresh groups in a row have not converged: stop and decide whether the requirement can be cut near its root, or ask the Owner"
            )
        taken = take_over(state, succeeds, group)
    round_ = {
        "round": len(state["rounds"]) + 1,
        "ledger": ledger.name,
        "group": group,
        "groupRound": used + 1,
        "phase": phase,
        "tracks": tracks,
        "closed": False,
        "openSeq": next_seq(ledger),
        "reviewRun": ledger.stem,
    }
    comparison_head = ledger_review_head(ledger)
    if comparison_head:
        round_["comparisonHead"] = comparison_head
    if succeeds:
        round_["succeeds"] = succeeds
    state["rounds"].append(round_)
    save(path, state)
    extra = {"round": round_["round"], "group": group, "groupRound": used + 1,
             "phase": phase, "tracks": list(tracks)}
    if taken:
        extra["takenOver"] = taken
    if warnings:
        extra["warnings"] = warnings
    return emit(payload(ledger, **extra))


def record(args) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    path = state_path(ledger)
    state = load(path)
    round_ = current_open(state, args.group)
    report = resolve_report_path(ledger, args.report)
    text = None
    if args.stdin:
        if not report.is_relative_to(ledger.parent.resolve()):
            raise ValueError("--stdin report must be inside the ledger review directory")
        if report.exists():
            raise ValueError(f"refusing to overwrite report: {report}")
        text = sys.stdin.buffer.read().decode("utf-8")
        header = parse_report_header(text, report)
    else:
        header = read_report_header(report)
    report_track = header["review-track"]
    override = override_reason(getattr(args, "override", None))
    expected_run, expected_head = expected_round_identity(ledger, round_)
    if header["review-run"] != expected_run and not override:
        raise ValueError(
            f"report review-run {header['review-run']!r} does not match this ledger's expected ReviewRun ID {expected_run!r}"
            + OVERRIDE_HINT
        )
    if (round_["phase"] != "plan" and expected_head and header["reviewed-head"] != expected_head
            and not override):
        raise ValueError(
            f"report reviewed-head {header['reviewed-head']!r} does not match this round's expected comparison head {expected_head!r}"
            + OVERRIDE_HINT
        )

    def short(label: str) -> str:
        return label[len("Track "):] if label.startswith("Track ") else label

    if args.track and short(args.track) != short(report_track):
        raise ValueError(f"--track {args.track!r} disagrees with the report header ({report_track!r})")
    label = report_track if report_track in round_["tracks"] else short(report_track)
    track = round_["tracks"].get(label)
    if track is None:
        raise ValueError(f"track {report_track!r} is not registered for round {round_['round']}: {', '.join(round_['tracks'])}")
    if track["verdict"] is not None:
        raise ValueError(f"track {report_track!r} already returned in round {round_['round']}")
    if args.verdict and args.verdict != header["verdict"]:
        raise ValueError(f"--verdict {args.verdict!r} disagrees with the report header ({header['verdict']!r})")
    parsed = parse_findings_section(text if text is not None else report.read_text(encoding="utf-8-sig"), label)
    if text is not None:
        with report.open("x", encoding="utf-8", newline="") as output:
            output.write(text)
    track.update(verdict=header["verdict"], report=artifact_reference_for(ledger, report),
                 reviewedHead=header["reviewed-head"], reviewRun=header["review-run"],
                 candidates=parsed["candidates"], conclusions=parsed["conclusions"])
    save(path, state)
    extra = {"round": round_["round"], "group": round_["group"], "track": report_track,
             "verdict": header["verdict"],
             "pending": [name for name, value in round_["tracks"].items() if value["verdict"] is None]}
    if not extra["pending"]:
        extra["closed"] = close_round(ledger, state, round_, args.package)
    return emit(payload(ledger, **extra))


def artifact_reference_for(ledger: Path, path: Path) -> str:
    resolved = path.resolve()
    if resolved.is_relative_to(review_home()):
        return review_home_ref(resolved)
    package = ledger_package(ledger)
    if package is not None and resolved.is_relative_to(package):
        return resolved.relative_to(package).as_posix()
    return str(resolved)


def verify_plan_gaps(package: Path | None, state: dict, round_: dict) -> list[str]:
    verified: list[str] = []
    for finding in state["findings"]:
        if (finding["group"] == round_["group"] and finding["source"] == "plan-gap"
                and finding["status"] == "fixed"
                and finding.get("fixedSeq", 0) < round_.get("openSeq", 0)):
            if isinstance(finding.get("rootCut"), dict) and finding["rootCut"].get("decision") == "shrink":
                if package is None or not plan_passed(package, finding, [round_]):
                    continue
                finding["rootCut"].update(planCommit=finding.pop("fixCommit"), fixedSeq=finding.pop("fixedSeq"),
                                          planRound=round_["openSeq"],
                                          acceptedHead=resolve_commit(resolve_repo_root(package), "HEAD"))
                finding["source"], finding["status"] = "impl-drift", "open"
            else:
                finding["status"] = "verified"
            verified.append(finding["id"])
    return verified


def close_round(ledger: Path, state: dict, round_: dict, package: Path | None = None) -> dict:
    round_["closed"] = True
    round_["closeSeq"] = next_seq(ledger)
    verified = (verify_plan_gaps(package or ledger_package(ledger), state, round_)
                if round_["phase"] == "plan" and overall(round_["tracks"]) == "PASS" else [])
    save(state_path(ledger), state)
    result = summary(state, round_, ledger)
    if verified:
        result["verifiedPlanGaps"] = verified
    return result


def summary(state: dict, round_: dict, ledger: Path) -> dict:
    used = round_.get("groupRound") or sum(
        1 for r in state["rounds"] if r["group"] == round_["group"] and r["round"] <= round_["round"]
    )
    return {
        "round": round_["round"], "group": round_["group"], "groupRound": used,
        "phase": round_["phase"], "overall": overall(round_["tracks"]),
        "tracks": [{"track": label, **track} for label, track in round_["tracks"].items()],
        "needsTriage": [label for label, track in round_["tracks"].items() if track["verdict"] != "PASS"],
        "openFindings": sum(1 for _, _, f in group_findings(ledger, round_["group"]) if blocking(f)),
    }


def close(args) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    state = load(state_path(ledger))
    if not state["rounds"]:
        raise ValueError("no rounds recorded")
    if state["rounds"][-1]["closed"]:
        latest = state["rounds"][-1]
        if args.group is not None and latest["group"] != args.group:
            raise ValueError(f"the last closed round belongs to group {latest['group']}, not {args.group}")
        return emit(payload(ledger, **summary(state, latest, ledger)))
    round_ = current_open(state, args.group)
    missing = [label for label, track in round_["tracks"].items() if track["verdict"] is None]
    if missing:
        raise ValueError(f"round {round_['round']} cannot close; missing tracks: {', '.join(missing)}")
    return emit(payload(ledger, **close_round(ledger, state, round_, args.package)))


def find_finding(ledger: Path, group: str, finding_id: str) -> tuple[Path, dict, dict]:
    for found in group_findings(ledger, group):
        if found[2]["id"] == finding_id:
            return found
    raise ValueError(f"group {group} has no finding {finding_id!r}")


def latest_closed_round(ledger: Path, group: str) -> dict:
    rows = [r for r in group_rounds(ledger, group) if r.get("closed")]
    if not rows:
        raise ValueError(f"group {group} has no closed round")
    return max(rows, key=lambda r: r.get("closeSeq", 0))


def round_after_fix(ledger: Path, group: str, finding: dict) -> dict:
    rows = [r for r in group_rounds(ledger, group)
            if r.get("closed") and r.get("closeSeq", 0) > finding.get("fixedSeq", 0)]
    if not rows:
        raise ValueError(f"no closed round after {finding['id']} was fixed; open the next round first")
    return max(rows, key=lambda r: r.get("closeSeq", 0))


def target_round_for_add(ledger: Path, group: str) -> dict:
    rounds = all_rounds(ledger)
    unhandled = unhandled_fail_rounds(group, rounds, [f for _, _, f in all_findings(ledger)],
                                      triage_done_rows(ledger), build_report_facts(ledger, rounds))
    if unhandled:
        return max(unhandled, key=lambda r: r.get("closeSeq", 0))
    return latest_closed_round(ledger, group)


def triage_round(ledger: Path, group: str, action: str, number: int | None,
                 finding: dict | None = None) -> dict:
    """The closed round `triage add/done/verify` acts on; `finding` is required for verify."""
    if number is not None:
        round_ = next((r for r in group_rounds(ledger, group) if r["round"] == number and r["closed"]), None)
        if round_ is None:
            raise ValueError(f"round {number} of group {group} is not a closed round")
        return round_
    if action != "verify":
        return target_round_for_add(ledger, group)
    round_ = latest_closed_round(ledger, group)
    if round_.get("closeSeq", 0) <= finding.get("fixedSeq", 0):
        round_ = round_after_fix(ledger, group, finding)
    return round_


def triage(args) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    group = require_latest_group(ledger, args.group)
    require_own_group(ledger, group, "操作")
    action = args.action
    if action != "reopen" and (args.root_cut or args.root_cut_reason is not None):
        raise ValueError("--root-cut and --root-cut-reason belong to triage reopen")
    if action == "done":
        if not (args.reason and args.reason.strip()):
            raise ValueError("triage done needs --reason")
        round_ = triage_round(ledger, group, action, args.round)
        path = state_path(ledger)
        state = load(path)
        state.setdefault("triageDone", []).append({
            "group": group, "ledger": round_.get("ledger", ledger.name), "round": round_["round"],
            "reason": args.reason.strip(), "seq": next_seq(ledger),
        })
        save(path, state)
        return emit(payload(ledger, **{"done": True, "group": group, "round": round_["round"]}))
    if action == "add":
        path = state_path(ledger)
        state = load(path)
        candidate = None
        if args.candidate is not None:
            if args.candidate < 1:
                raise ValueError("--candidate must be a 1-based index")
            round_ = triage_round(ledger, group, action, args.round)
            candidates = report_facts(ledger, round_)["candidates"]
            if args.candidate > len(candidates):
                raise ValueError(f"round {round_['round']} has {len(candidates)} candidates; --candidate {args.candidate} is out of range")
            candidate = candidates[args.candidate - 1]
            registered = {(f.get("ledger"), f.get("round"), f.get("candidate")) for _, _, f in all_findings(ledger)}
            if (round_.get("ledger"), round_["round"], args.candidate) in registered:
                raise ValueError(f"candidate {args.candidate} of round {round_['round']} is already registered")
            source = args.source or ("plan-gap" if round_["phase"] == "plan" else "impl-drift")
            klass = args.klass or "design"
            summary_text = (args.summary or candidate.get("summary") or candidate.get("slug") or "").strip()
            track = candidate.get("track")
        else:
            round_ = triage_round(ledger, group, action, args.round)
            source = args.source or ("plan-gap" if round_["phase"] == "plan" else "impl-drift")
            klass = args.klass or "design"
            summary_text = (args.summary or "").strip()
            track = args.track
            if not summary_text:
                raise ValueError("triage add needs --summary or --candidate")
        if not args.severity:
            raise ValueError("triage add needs --severity")
        finding_id = (args.id or "").strip() or next_finding_id(ledger, group)
        if any(f["id"] == finding_id for _, _, f in group_findings(ledger, group)):
            raise ValueError(f"group {group} already has finding {finding_id!r}")
        finding = {
            "id": finding_id, "group": group, "ledger": round_.get("ledger", ledger.name),
            "round": round_["round"], "source": source, "class": klass,
            "severity": args.severity, "summary": summary_text, "status": "open", "reopens": 0,
        }
        if track:
            finding["track"] = track
        if args.ticket:
            finding["tickets"] = args.ticket
        if args.candidate is not None:
            finding["candidate"] = args.candidate
        state["findings"].append(finding)
        save(path, state)
        return emit(payload(ledger, **finding))
    if not args.id:
        raise ValueError(f"{action} needs --id")
    path, state, finding = find_finding(ledger, group, args.id)
    package = args.package or ledger_package(ledger)
    cut = finding.get("rootCut")
    shrink = isinstance(cut, dict) and cut.get("decision") == "shrink"
    pending_shrink = shrink and finding["source"] == "plan-gap"
    if isinstance(cut, str) and action != "reopen":
        raise ValueError("legacy root-cut must be re-declared with triage reopen --root-cut shrink or keep")
    if action == "fixed":
        if finding["status"] != "open" and not (pending_shrink and finding["status"] == "fixed"):
            raise ValueError(f"{finding['id']} is {finding['status']}; only an open finding can be marked fixed")
        if not (args.commit and args.commit.strip()):
            raise ValueError("fixed needs --commit")
        commit = args.commit.strip()
        if shrink:
            if package is None:
                raise ValueError("root-cut requires an active package")
            if pending_shrink:
                if args.self_verified:
                    raise ValueError("root-cut plan must pass a plan round")
                commit = check_plan_commit(package, finding, commit)
            elif not plan_passed(package, finding, state["rounds"]):
                raise ValueError("the root-cut plan revision no longer matches; reopen with --root-cut shrink")
            else:
                commit = check_code_commit(package, finding, commit)
        finding["fixCommit"] = commit
        if args.self_verified:
            if finding["class"] != "control":
                raise ValueError("--self-verified is only for control-type findings; design-type fixes are verified by the group")
            finding["status"], finding["selfVerified"] = "verified", True
        else:
            finding["status"] = "fixed"
        finding["fixedSeq"] = next_seq(ledger)
    elif action == "verify":
        if pending_shrink:
            raise ValueError("root-cut plan must pass a plan round")
        if shrink and (package is None or not plan_passed(package, finding, state["rounds"])):
            raise ValueError("the root-cut plan revision no longer matches; reopen with --root-cut shrink")
        if finding["status"] != "fixed":
            raise ValueError(f"{finding['id']} is {finding['status']}; verify only a fixed finding")
        round_ = triage_round(ledger, group, action, args.round, finding)
        if round_.get("closeSeq", 0) <= finding["fixedSeq"]:
            raise ValueError(f"round {round_['round']} closed before {finding['id']} was fixed; verify in a later round")
        finding["status"] = "verified"
    elif action == "reopen":
        legacy_cut = isinstance(cut, str) and finding["status"] in ("open", "downgraded")
        rearm = shrink and not pending_shrink and args.root_cut == "shrink"
        if finding["status"] not in ("fixed", "verified") and not (legacy_cut or rearm):
            raise ValueError(f"{finding['id']} is {finding['status']}; only a fixed finding can be reopened")
        if pending_shrink:
            raise ValueError("root-cut plan must pass a plan round; use triage fixed to pin a revised plan commit")
        reopens = finding["reopens"] + (0 if legacy_cut else 1)
        reason = (args.root_cut_reason or "").strip()
        if reopens >= REOPEN_ROOT_CUT and not args.root_cut:
            raise ValueError(
                f"{finding['id']} requires --root-cut shrink or --root-cut keep --root-cut-reason '<contract basis>'"
            )
        if args.root_cut == "keep":
            if not reason:
                raise ValueError("--root-cut keep requires a non-empty --root-cut-reason (contract basis)")
            if shrink and (package is None or not plan_passed(package, finding, state["rounds"])):
                raise ValueError("the previous root-cut plan revision no longer matches; reopen with --root-cut shrink")
            finding["rootCut"] = {"decision": "keep", "reason": reason}
        elif args.root_cut == "shrink":
            if package is None:
                raise ValueError("--root-cut shrink requires an active package")
            previous_plan = cut.get("planCommit") if rearm else None
            finding["rootCut"] = {"decision": "shrink", "reason": reason, **baseline(package)}
            if previous_plan:
                finding["rootCut"]["baseline"] = previous_plan
            finding["source"], finding["class"] = "plan-gap", "design"
            for field in ("fixCommit", "fixedSeq", "selfVerified"):
                finding.pop(field, None)
        elif args.root_cut_reason is not None:
            raise ValueError("--root-cut-reason requires --root-cut shrink or keep")
        finding["reopens"], finding["status"] = reopens, "open"
    elif action == "reclassify":
        changes = {k: v for k, v in (("source", args.source), ("class", args.klass),
                                     ("severity", args.severity), ("track", args.track)) if v}
        if args.ticket is not None:
            changes["tickets"] = args.ticket
        if shrink and ({"source", "class", "tickets"} & changes.keys()):
            raise ValueError("cannot change the source, class or ticket scope of a declared root-cut finding")
        if not changes:
            raise ValueError("reclassify needs at least one of --source, --class, --severity, --track, --ticket")
        if finding["status"] == "verified" and finding.get("selfVerified") and changes.get("class") == "design":
            raise ValueError(f"{finding['id']} was self-verified as control; reopen it before reclassifying to design")
        finding.setdefault("reclassified", []).append({k: finding.get(k) for k in changes})
        finding.update(changes)
    elif action == "downgrade":
        if pending_shrink:
            raise ValueError("root-cut plan must pass a plan round before downgrade")
        if finding["status"] == "downgraded":
            raise ValueError(f"{finding['id']} is already downgraded")
        if not (args.reason and args.reason.strip()):
            raise ValueError("downgrade needs --reason")
        finding["status"], finding["downgradeReason"] = "downgraded", args.reason.strip()
    save(path, state)
    return emit(payload(ledger, **finding))


def status(args) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    if not all_rounds(ledger) or not (args.group or latest_group(ledger)):
        return emit(payload(ledger))
    group = require_latest_group(ledger, args.group)
    summary = group_status(ledger, group)
    summary["groupState"] = summary.pop("state")
    return emit(payload(ledger, **summary))
