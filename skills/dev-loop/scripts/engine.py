"""Build package status snapshots and apply per-package route updates."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import agents, batches, closeout, facts
from .facts import BAD_VERDICTS, read_facts, read_ticket_dependencies
from .store import load_profile, save_profile

STATUS_VALUES = {"done", "active", "pending", "blocked", "attention"}
PIPELINE_PATH = Path(__file__).resolve().parents[1] / "pipeline.json"


def load_pipeline() -> dict:
    try:
        pipeline = json.loads(PIPELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取 pipeline.json：{error}") from error
    stages = pipeline.get("stages") if isinstance(pipeline, dict) else None
    identifiers = [item.get("id") for item in stages or [] if isinstance(item, dict)]
    if (not isinstance(stages, list) or not stages or len(identifiers) != len(stages)
            or len(set(identifiers)) != len(identifiers)
            or any(not isinstance(item.get("label"), str) or not isinstance(item.get("description"), str)
                   for item in stages if isinstance(item, dict))
            or not STATUS_VALUES.issubset(set(pipeline.get("statuses", [])))):
        raise ValueError("pipeline.json stages/statuses 结构无效")
    return pipeline


PIPELINE = load_pipeline()
PIPELINE_STAGES = tuple(stage["id"] for stage in PIPELINE["stages"])


def _projection_matches(facts: dict) -> tuple[dict | None, set[str]]:
    projection = facts.get("projection")
    rows = [row for key in ("matches", "blocking", "runnable", "withheld")
            for row in (projection or {}).get(key, []) if isinstance(row, dict)]
    return projection, {row.get("slug") for row in rows}


def _rounds_path_key(path: object, package: str | Path | None = None) -> Path | None:
    if not isinstance(path, str) or not path.strip():
        return None
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() and package is not None:
        candidate = Path(package).expanduser() / candidate
    try:
        return candidate.resolve()
    except (OSError, RuntimeError):
        return None


def _batch_rounds_path(row: dict, package: str | Path | None = None) -> Path | None:
    summary = row.get("rounds_summary")
    path = summary.get("path") if isinstance(summary, dict) else None
    return _rounds_path_key(path or row.get("rounds_file"), package)


def _current_attempt_round(row: dict, state: dict | None, package: str | Path | None) -> bool:
    if package is None:
        return True
    attempt = (state.get("attempt") or {}).get("id") if isinstance(state, dict) else None
    path = _rounds_path_key(row.get("path"), package)
    if not isinstance(attempt, str) or not path:
        return False
    root = Path(package).expanduser().absolute()
    expected = [root / "execution" / attempt / "reviews"]
    try:
        expected.append(facts._review_modules(root)[0].package_review_directory(root)[2])
    except (OSError, ValueError, RuntimeError, ImportError):
        pass
    try:
        return any(path.is_relative_to(directory.resolve()) for directory in expected)
    except (OSError, RuntimeError, ValueError):
        return False


def _situation_queues(facts: dict, batch_view: dict) -> dict[str, list]:
    projection = facts.get("projection") or {}
    covered_returns = {row.get("return_id") for row in batch_view.get("return_assignments", [])
                       if isinstance(row, dict) and isinstance(row.get("return_id"), str)}
    queues = {}
    for name in ("blocking", "runnable", "withheld", "in_flight", "manual", "undetermined"):
        rows = projection.get(name, [])
        rows = rows if isinstance(rows, list) else []
        if name == "runnable":
            rows = [row for row in rows if not (
                isinstance(row, dict) and row.get("source") == "pending-review"
                and row.get("return_id") in covered_returns)]
        queues[name] = rows
    return queues


def current_rounds(facts: dict, batch_rows: list[dict], package: str | Path | None) -> list[dict]:
    """Ledger summaries that count for the current Attempt: batch-superseded ledgers and earlier Attempts removed."""
    state = facts.get("state")
    superseded_paths = {_batch_rounds_path(row, package) for row in batch_rows
                        if row.get("status") == "superseded"}
    superseded_paths.discard(None)
    rounds = [row for row in facts.get("rounds", [])
              if not isinstance(row, dict) or _rounds_path_key(row.get("path"), package) not in superseded_paths]
    rounds.extend(row["rounds_summary"] for row in batch_rows
                  if row.get("status") != "superseded" and isinstance(row.get("rounds_summary"), dict))
    return [round_ for round_ in rounds if isinstance(round_, dict)
            and _current_attempt_round(round_, state, package)]


def derive_pipeline(facts: dict, batch_rows: list[dict] | None = None,
                    package: str | Path | None = None) -> list[dict]:
    state = facts.get("state")
    tickets = state.get("tickets", {}) if isinstance(state, dict) else {}
    ticket_states = [row.get("state") for row in tickets.values() if isinstance(row, dict)]
    all_terminal = bool(ticket_states) and all(value in {"SATISFIED", "RETIRED"} for value in ticket_states)
    has_active_ticket = any(value in {"PENDING", "NEEDS-REVALIDATION"} for value in ticket_states)
    has_blocked_ticket = "BLOCKED" in ticket_states
    projection, slugs = _projection_matches(facts)
    gate = ((projection or {}).get("sources") or {}).get("gate") or {}
    verdict = gate.get("verdict")
    projection_status = facts.get("projection_status")
    gate_authoritative_pass = (projection_status == "confirmed" and verdict == "pass"
                               and gate.get("error") is None)
    returns = facts.get("uncovered_returns", facts.get("pending_returns", []))
    batch_rows = batch_rows or []
    rounds = current_rounds(facts, batch_rows, package)
    final_rounds = [round_ for round_ in rounds
                    if round_.get("terminal") or round_.get("phase") == "terminal-final"]
    final_paths = {_rounds_path_key(row.get("path"), package) for row in final_rounds}
    final_paths.discard(None)
    ambiguous_final_source = False
    if len(final_paths) > 1:
        owners_by_path = {
            path: {row.get("batch_id") for row in batch_rows
                   if row.get("status") != "superseded" and row.get("batch_id")
                   and _batch_rounds_path(row, package) == path}
            for path in final_paths
        }
        owners = set().union(*owners_by_path.values())
        ambiguous_final_source = (len(owners) != 1
                                  or any(len(path_owners) != 1 for path_owners in owners_by_path.values()))
    review = None if ambiguous_final_source else max(
        final_rounds, key=lambda item: item.get("open_seq", 0), default=None)
    review_converged = bool(review and review.get("converged"))
    review_failed = bool(review and any(track.get("verdict") in BAD_VERDICTS
                                        for track in review.get("tracks", [])
                                        if isinstance(track.get("verdict"), str)))
    acceptance_pending = any(isinstance(slug, str) and slug.startswith("attempt.accept.")
                             and slug != "attempt.accept.all-tickets-terminal" for slug in slugs)
    if facts.get("state_status") != "confirmed":
        intake = ("attention", "Package state 未确认")
        ticket_stage = ("attention", "Ticket 状态缺失或未确认")
    else:
        intake = (("active", "Situation 标出 intake backlog") if "package.record.intake-backlog" in slugs
                  else ("done", "state.json 与 Ticket 集合可读"))
        if not ticket_states:
            ticket_stage = ("attention", "没有可判定的 Ticket 状态")
        elif all_terminal:
            ticket_stage = ("done", "全部 Ticket 为 SATISFIED/RETIRED")
        elif has_active_ticket:
            ticket_stage = ("active", "仍有 PENDING/NEEDS-REVALIDATION Ticket")
        elif has_blocked_ticket:
            ticket_stage = ("blocked", "未完成 Ticket 均处于 BLOCKED")
        else:
            ticket_stage = ("attention", "Ticket 状态无法归类")
    open_batches = [row for row in batch_rows if row.get("status") == "open"]
    triaged_batches = [row for row in batch_rows if row.get("status") == "triaged"]
    tickets_incomplete = facts.get("state_status") == "confirmed" and bool(ticket_states) and not all_terminal
    early_terminal_review = tickets_incomplete and (
        bool(final_rounds) or "attempt.review.terminal-coverage-incomplete" in slugs)
    if ambiguous_final_source:
        review_stage = ("attention", "多个 terminal-final 文件来源冲突或不明，请主控核对对应终审文件")
    elif early_terminal_review:
        review_stage = ("active", "首轮终审进行中，可与已可执行的走查并行；问题按旅程成批与已采纳 finding 合批修；最终 HEAD 仍需收敛后才算完成")
    elif returns:
        review_stage = ("active", f"【重要】未走 do-review：有 {len(returns)} 个未纳入有效审阅批次的 worker-return（需要正式审阅的票，审阅轮次 0 不等于可以跳过；Required review 为 none 的除外）")
    elif open_batches:
        summary = open_batches[-1].get("rounds_summary")
        tracks = summary.get("tracks", []) if isinstance(summary, dict) else []
        tracks = tracks if isinstance(tracks, list) else []
        if isinstance(summary, dict) and summary.get("status") == "undetermined":
            review_stage = ("attention", "审阅批次 rounds 摘要损坏或无法确认")
        elif (isinstance(summary, dict) and summary.get("closed") is not True) or any(
                not isinstance(track, dict) or track.get("verdict") is None for track in tracks):
            review_stage = ("active", "等待审阅轨收齐并关闭轮次，不提前分诊")
        elif any(isinstance(track, dict) and track.get("verdict") in BAD_VERDICTS for track in tracks):
            review_stage = ("attention", "审阅轨存在异常 verdict，未收敛")
        elif isinstance(summary, dict) and summary.get("open_findings_count", 0) > 0:
            review_stage = ("attention", "审阅批次仍有 open findings，待主控分诊")
        elif isinstance(summary, dict) and summary.get("converged") is True:
            review_stage = ("active", "审阅轮次已收敛，待主控逐票核对并更新批次")
        else:
            review_stage = ("active", f"有 {len(open_batches)} 个 open 审阅批次处理中")
    elif triaged_batches:
        review_stage = ("attention", f"有 {len(triaged_batches)} 个已分诊批次待关闭")
    elif "attempt.review.terminal-coverage-incomplete" in slugs:
        review_stage = ("active", "Situation 要求补齐 terminal-final coverage")
    elif all_terminal and review_converged:
        review_stage = ("done", "terminal-final 收齐 PASS 且无 open findings")
    elif review_failed:
        review_stage = ("attention", "审阅轨存在 FAIL/UNCERTAIN/INCOMPLETE")
    elif review and not review.get("closed"):
        review_stage = ("active", "terminal-final 轮次尚未关闭")
    elif review and review.get("open_findings_count"):
        review_stage = ("attention", "仍有未闭合 findings")
    elif review and review.get("reasons"):
        review_stage = ("attention", "审阅组未收敛：" + "; ".join(review["reasons"]))
    elif all_terminal:
        review_stage = ("attention", "缺少已确认的 terminal-final 收敛摘要")
    else:
        review_stage = ("pending", "Ticket 尚未全部收口")
    gate_signals = {"attempt.gate.verdict-undecided", "attempt.gate.durable-delta-missing"}
    gate_conflict_slugs = gate_signals | {"attempt.gate.missing", "attempt.review.terminal-coverage-incomplete"}
    gate_conflict = acceptance_pending or bool(slugs.intersection(gate_conflict_slugs))
    if projection_status != "confirmed" and not gate_authoritative_pass:
        verify_stage = ("attention", "Situation projection 未确认，不能确认最终验证")
    elif verdict == "pass" and gate_conflict:
        verify_stage = ("attention", "Gate pass 与当前 Situation 缺口冲突，需主控核对")
    elif gate_authoritative_pass:
        verify_stage = ("done", "Gate pass 证明最终验证已完成")
    elif review_converged and acceptance_pending:
        verify_stage = ("active", "Situation 标出未完成 acceptance/evidence")
    elif review_converged and (slugs.intersection(gate_signals) or bool(verdict)):
        verify_stage = ("done", "Situation 已推进至 Gate")
    elif review_converged and "attempt.gate.missing" in slugs:
        verify_stage = ("active", "终审已收敛，确认最终验证并准备 Gate")
    elif review_converged:
        verify_stage = ("active", "终审已收敛，等待最终验证事实")
    else:
        verify_stage = ("pending", "等待 terminal-final 审阅收敛。【重要】收口顺序：终审闭合 → 冻结 HEAD → Journey 走查 → 全量门禁；终审闭合前不要跑全量门禁")
    if projection_status != "confirmed" and not gate_authoritative_pass:
        gate_stage = ("attention", "Situation projection 未确认，不能确认 Gate 状态")
    elif verdict == "pass" and gate_conflict:
        gate_stage = ("attention", "Gate pass 与当前 Situation 缺口冲突，需主控核对")
    elif gate_authoritative_pass:
        gate_stage = ("done", "Gate verdict 为 pass")
    elif verdict in {"fail", "blocked", "defer"}:
        gate_stage = ("blocked", f"Gate verdict 为 {verdict}")
    elif verify_stage[0] == "done":
        gate_stage = ("active", "最终验证完成，等待 Gate")
    else:
        gate_stage = ("pending", "等待最终验证完成")
    closeout = (("attention", "Gate 已通过；没有可确认的 closeout 状态")
                if gate_authoritative_pass and not gate_conflict
                else ("pending", "等待 Gate 完成"))
    values = {"intake": intake, "tickets": ticket_stage, "final-review": review_stage,
              "final-verify": verify_stage, "gate": gate_stage, "closeout": closeout}
    return [{**stage, "status": values[stage["id"]][0], "reason": values[stage["id"]][1]}
            for stage in PIPELINE["stages"]]


def _return_id(item: object) -> str | None:
    if not isinstance(item, dict):
        return None
    value = item.get("return_id") or item.get("candidate_id")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _ticket_id(subject: object) -> str | None:
    if isinstance(subject, str) and subject.startswith("ticket:"):
        return subject.split(":", 1)[1]
    return None


def _review_batch(return_id: str, batch_view: dict) -> dict | None:
    assignment = next((row for row in batch_view.get("return_assignments", [])
                       if isinstance(row, dict) and row.get("return_id") == return_id), None)
    if assignment:
        matched = next((row for row in batch_view.get("items", [])
                        if isinstance(row, dict) and row.get("batch_id") == assignment.get("batch_id")), None)
        if matched:
            return matched
    matches = [row for row in batch_view.get("items", [])
               if isinstance(row, dict) and row.get("status") in {"open", "triaged", "closed"}
               and return_id in row.get("returns", [])]
    return matches[0] if len(matches) == 1 else None


def _unlinked_current_rounds(facts: dict, batch_view: dict, package: str | Path,
                             attempt: str | None) -> list[dict]:
    state = facts.get("state")
    references = {_rounds_path_key(row.get("rounds_file"), package)
                  for row in batch_view.get("items", []) if row.get("rounds_file")}
    references.discard(None)
    return [row for row in facts.get("rounds", [])
            if isinstance(row, dict) and _current_attempt_round(row, state, package)
            and _rounds_path_key(row.get("path"), package) not in references]


def _review_round_state(batch: dict | None, package: str | Path, attempt: str | None,
                        unlinked_rounds: list[dict] | None = None) -> tuple[str, dict | None]:
    if batch is None or not batch.get("rounds_file"):
        if unlinked_rounds:
            return "verify-unlinked", unlinked_rounds[-1]
        return "start", None
    summary = batch.get("rounds_summary")
    if not isinstance(summary, dict) or not attempt:
        return "verify", summary if isinstance(summary, dict) else None
    path = Path(summary.get("path") or batch["rounds_file"]).expanduser()
    if not path.is_absolute():
        path = Path(package).expanduser().absolute() / path
    if not _current_attempt_round({"path": str(path)}, {"attempt": {"id": attempt}}, package):
        return "verify", summary
    if summary.get("status") == "undetermined":
        return "verify", summary
    if summary.get("round") is None:
        if "没有已登记的审阅轮次" in summary.get("reasons", []):
            return "start", summary
        return "verify", summary
    if summary.get("closed") is not True:
        return "wait", summary
    # triaged 只表示分诊做完，正式审阅是否完成以 do-review 的组收敛为准
    if batch.get("status") == "closed" or summary.get("converged") is True:
        return "complete", summary
    if batch.get("status") == "triaged":
        return "continue", summary
    tracks = summary.get("tracks", [])
    has_non_pass = any(isinstance(track, dict) and track.get("verdict") is not None
                       and track.get("verdict") != "PASS" for track in tracks)
    if summary.get("open_findings_count", 0) or has_non_pass:
        return "triage", summary
    return "continue", summary


def _other_runnable_tickets(situation: dict, current: str) -> list[str]:
    result = []
    for item in situation.get("runnable", []):
        ticket = _ticket_id(item.get("subject")) if isinstance(item, dict) else None
        if ticket and ticket != current and ticket not in result:
            result.append(ticket)
    return result


def _review_actions(facts: dict, batch_view: dict, situation: dict,
                    package: str | Path) -> list[dict]:
    pending = {}
    situation_pending_ids = set()
    for item in facts.get("code_returns", []):
        return_id = _return_id(item)
        if return_id:
            pending[return_id] = item
    for item in facts.get("pending_returns", []):
        if not isinstance(item, dict):
            continue
        return_id = _return_id(item)
        if return_id:
            pending[return_id] = {**pending.get(return_id, {}), **item}
            situation_pending_ids.add(return_id)
    for item in situation.get("runnable", []):
        if not isinstance(item, dict) or item.get("source") != "pending-review":
            continue
        return_id = _return_id(item)
        if return_id:
            pending[return_id] = {**pending.get(return_id, {}), **item}
            situation_pending_ids.add(return_id)

    formal_reviews = facts.get("formal_review", {})
    state = facts.get("state") or {}
    attempt = ((state.get("attempt") or {}).get("id") if isinstance(state, dict) else None)
    runnable_returns = {_return_id(item): item for item in situation.get("runnable", [])
                        if isinstance(item, dict) and item.get("source") == "pending-review"}
    unlinked_rounds = _unlinked_current_rounds(facts, batch_view, package, attempt)
    actions = []
    for return_id, item in pending.items():
        ticket = _ticket_id(item.get("subject"))
        if not ticket:
            continue
        review = formal_reviews.get(ticket, {}) if isinstance(formal_reviews, dict) else {}
        required = review.get("required") if isinstance(review, dict) else None
        if required is not True and return_id not in situation_pending_ids:
            continue
        if required is False:
            if return_id in runnable_returns or _review_batch(return_id, batch_view) is None:
                candidate = runnable_returns.get(return_id, item)
                candidate_actions = candidate.get("actions", []) if isinstance(candidate, dict) else []
                command = (candidate_actions[0].get("do") if candidate_actions
                           and isinstance(candidate_actions[0], dict) else None)
                actions.append({"object": ticket, "return_id": return_id, "skill": "Dispatcher",
                                "command": command or "$dispatcher mode=verify，派发该 return 的独立 delta review",
                                "reason": (f"Required review: none；使用 Dispatcher 对 {ticket} 的返回做 delta review。"
                                           "若实现中触及 material risk（shared seam、安全、数据完整性、并发、migration、权限、不可逆外部副作用），按 dev-with-track 改走正式审阅。"),
                                "important": False, "kind": "pending-return"})
            continue
        if required is None:
            reason = review.get("reason") if isinstance(review, dict) else None
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:dev-with-track",
                            "command": "/impl-package:dev-with-track",
                            "reason": f"【重要】未走 do-review：{ticket} 的 Required review 无法判定（{reason or 'Coverage 未确认'}）；主控按 dev-with-track material risk 判定是否开正式轮次。",
                            "important": True, "kind": "pending-return"})
            continue

        batch = _review_batch(return_id, batch_view)
        round_state, summary = _review_round_state(batch, package, attempt, unlinked_rounds)
        if round_state == "start":
            reason = f"【重要】未走 do-review：{ticket} 需要正式审阅。先用 do-review 固定审阅版本、登记本轮轨道，再派 reviewer。"
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:do-review", "command": "/impl-package:do-review",
                            "reason": reason, "important": True, "kind": "pending-return"})
        elif round_state == "verify-unlinked":
            rounds_file = summary.get("path") if isinstance(summary, dict) else "当前 Attempt reviews"
            batch_id = batch.get("batch_id") if isinstance(batch, dict) else None
            association = (f"用 dev-loop batch update --batch-id {batch_id} --rounds-file {rounds_file} 关联"
                           if batch_id else
                           f"确认对应 ledger 头已登记 Tickets（{rounds_file}）；确有额外信息时再 dev-loop batch update --rounds-file {rounds_file} 关联")
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:do-review", "command": "核对已有审阅轮次",
                            "reason": f"{ticket} 已有未关联到 batch 的审阅轮次；核对后{association}，再继续，不要重复开轮。",
                            "important": False, "kind": "pending-return"})
        elif round_state == "verify":
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:do-review", "command": "核对已有审阅轮次",
                            "reason": f"{ticket} 已有关联批次，但轮次关联不明或 rounds 不可读；先核对已有轮次，不要重复开轮。",
                            "important": True, "kind": "pending-return"})
        elif round_state == "wait":
            tracks = summary.get("tracks", []) if isinstance(summary, dict) else []
            missing = [track.get("track") for track in tracks
                       if isinstance(track, dict) and track.get("verdict") is None]
            other = _other_runnable_tickets(situation, ticket)
            reason = (f"{ticket} 还差 {', '.join(missing)} 轨；收齐并关轮后再统一分诊。"
                      if missing else f"{ticket} 本轮轨道已返回；先关轮后再统一分诊。")
            if other:
                reason += f"{', '.join(other)} 现在可继续。"
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:do-review", "command": "等待审阅轨返回并关轮",
                            "reason": reason, "important": bool(missing), "kind": "pending-return"})
        elif round_state == "triage":
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:do-review", "command": "/impl-package:do-review",
                            "reason": f"{ticket} 的审阅轮次已关闭，待统一分诊。",
                            "important": False, "kind": "triage"})
        elif round_state == "continue":
            group = summary.get("group") if isinstance(summary, dict) else "unknown"
            next_action = summary.get("group_next_action") if isinstance(summary, dict) else None
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:do-review", "command": "/impl-package:do-review",
                            "reason": f"{ticket} 当前轮次已 PASS，但 group {group} 未收敛；do-review 下一步：{next_action or '继续确认审阅组'}。",
                            "important": False, "kind": "pending-return"})

    situation_actions: list[dict] = []
    for item in situation.get("runnable", []):
        if not isinstance(item, dict) or item.get("source") == "pending-review":
            continue
        candidate_actions = item.get("actions", [])
        if not candidate_actions or not isinstance(candidate_actions[0], dict):
            continue
        candidate = candidate_actions[0]
        command = candidate.get("do")
        if not command:
            continue
        skill = candidate.get("skill") or candidate.get("by") or "Situation"
        if skill == "dispatch":
            skill = "Dispatcher"
        slug = item.get("slug")
        subject = item.get("subject") or item.get("candidate_id")
        same = next((a for a in situation_actions if slug and a["slug"] == slug and a["skill"] == skill), None)
        if same:
            same["subjects"].append(subject)
            continue
        situation_actions.append({"slug": slug, "skill": skill, "command": command, "subjects": [subject],
                                  "reason": item.get("reason", item.get("candidate_id", "Situation action"))})
    for row in situation_actions:
        subjects = list(dict.fromkeys(str(s) for s in row["subjects"] if s))
        many = len(subjects) > 1
        reason = row["reason"]
        if many:
            reason = (f"【重要】{len(subjects)} 个对象同为 {row['slug']}（{', '.join(subjects)}）：先按依赖挑一个 ready 的执行，"
                      f"其余随后重读 status；命令以第一个为例。{reason}")
        actions.append({"object": row["slug"] or (subjects[0] if subjects else None), "subjects": subjects,
                        "skill": row["skill"], "command": row["command"], "reason": reason,
                        "important": many, "kind": "situation"})
    return sorted(actions, key=lambda action: (not action["important"], str(action["object"]),
                                               str(action.get("return_id", ""))))


def _in_flight_view(dispatches: list[dict], timeout_minutes: int) -> list[dict]:
    now = datetime.now(timezone.utc)
    result = []
    for dispatch in dispatches:
        if dispatch.get("returned"):
            continue
        timestamp = dispatch.get("dispatched_at")
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00")) if isinstance(timestamp, str) else None
            if parsed is not None and parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            waiting = max(0, int((now - parsed.astimezone(timezone.utc)).total_seconds() // 60)) if parsed else None
        except (OverflowError, TypeError, ValueError):
            waiting = None
        worker = dispatch.get("worker") or "unconfirmed"
        important = waiting is not None and waiting > timeout_minutes
        row = {"object": dispatch.get("subject") or "attempt", "dispatch_id": dispatch.get("dispatch_id"),
               "candidate_id": dispatch.get("candidate_id"), "worker": worker,
               "dispatched_at": timestamp, "waiting_minutes": waiting, "important": important}
        if important:
            row["alert"] = (f"【重要】{worker} 派出 {waiting} 分钟未返回：核对代理是否仍在运行、消息是否送达，再决定续派或替换。")
        result.append(row)
    return result


def _in_flight_timeout(profile: dict) -> int:
    value = profile.get("in_flight_timeout_minutes", 60)
    return value if type(value) is int and value > 0 else 60


def _next_step(facts: dict, stages: list[dict], batch_view: dict,
               situation: dict | None = None, actions: list[dict] | None = None) -> dict:
    actions = actions or []
    important = next((action for action in actions if action.get("important")), None)
    if important:
        return {"command": important["command"], "reason": important["reason"]}
    pending_review = next((action for action in actions if action.get("kind") == "pending-return"), None)
    if pending_review:
        return {"command": pending_review["command"], "reason": pending_review["reason"]}
    for row in batch_view.get("items", []):
        if row.get("alerts"):
            return {"command": "核对影响范围后处理：等价用 evidence carry-forward，否则按核对结果重新登记", "reason": "；".join(row["alerts"])}
    for item in (situation or _situation_queues(facts, batch_view)).get("runnable", []):
        candidate_actions = item.get("actions", []) if isinstance(item, dict) else []
        if candidate_actions and isinstance(candidate_actions[0], dict) and candidate_actions[0].get("do"):
            return {"command": candidate_actions[0]["do"], "reason": item.get("reason", item.get("candidate_id", "Situation action"))}
    for row in reversed(batch_view.get("items", [])):
        if row.get("status") == "open":
            summary = row.get("rounds_summary") or {}
            if summary.get("status") == "undetermined":
                return {"command": "核对审阅批次 rounds 文件", "reason": f"{row.get('batch_id')} 摘要状态为 undetermined"}
            if summary.get("converged"):
                return {"command": "dev-loop batch update --status triaged",
                        "reason": f"{row.get('batch_id')} 已收敛；逐票核对并补充 ticket_notes 后更新状态"}
            return {"command": "/impl-package:do-review", "reason": f"继续处理 open 审阅批次 {row.get('batch_id')}"}
        if row.get("status") == "triaged":
            summary = row.get("rounds_summary") or {}
            if not summary:
                return {"command": "核对审阅批次 rounds 文件",
                        "reason": f"{row.get('batch_id')} 已分诊但没有轮次摘要，无法确认审阅组是否收敛"}
            if summary.get("converged") is not True:
                return {"command": "/impl-package:do-review",
                        "reason": f"{row.get('batch_id')} 已分诊，但审阅组尚未收敛：{summary.get('group_next_action') or '按 do-review 复验或开新组'}"}
            return {"command": "dev-loop batch close", "reason": f"{row.get('batch_id')} 已分诊且审阅组收敛，核对逐票备注后关闭批次"}
    commands = {"intake": "dev-with-track：核对 intake queue", "tickets": "/impl-package:dev-with-track",
                "final-review": "/impl-package:do-review phase=terminal-final",
                "final-verify": "/impl-package:dev-with-track Verify", "gate": "/impl-package:dev-with-track Gate",
                "closeout": "/impl-package:backfill-stable-docs"}
    current = next((stage for stage in stages if stage["status"] != "done"), stages[-1])
    return {"command": commands[current["id"]], "reason": current["reason"]}


def _ticket_edges(row: dict, declared: list) -> list[dict]:
    """State-resolved dependencies win; otherwise the ones declared by the Ticket file."""
    typed = row.get("dependencies")
    pairs = [(kind, target) for kind, targets in typed.items() if isinstance(targets, list)
             for target in targets] if isinstance(typed, dict) else []
    if not pairs and isinstance(row.get("depends_on"), list):
        pairs = [("implementation", target) for target in row["depends_on"]]
    return [{"on": target, "kind": kind} for kind, target in pairs or declared if isinstance(target, str)]


def status_view(package: str | Path) -> dict:
    """Return the complete read-only package snapshot for either renderer."""
    profile, profile_error = load_profile(package)
    facts = read_facts(package)
    batch_view = batches.status_view(profile, facts.get("pending_returns", []), package,
                                     facts.get("code_returns", []))
    facts = {**facts, "uncovered_returns": batch_view["uncovered_returns"]}
    stages = derive_pipeline(facts, batch_view["items"], package)
    situation = _situation_queues(facts, batch_view)
    actions = _review_actions(facts, batch_view, situation, package)
    unregistered = facts.get("unregistered_amendments") or []
    if unregistered:
        actions.insert(0, {"object": "、".join(unregistered), "skill": "/impl-package:dev-with-track",
                           "command": "impl_package_state.py package amendment add",
                           "reason": f"【重要】合同文件 {'、'.join(unregistered)} 已改但未登记 Amendment："
                                     "先 amendment add 登记并告知 Owner，再派依赖它的实现。"})
    state = facts.get("state")
    ticket_rows = state.get("tickets", {}) if isinstance(state, dict) else {}
    review_stage = next((stage for stage in stages if stage["id"] == "final-review"), None)
    preflight = None
    if review_stage and review_stage["status"] != "pending":
        preflight = closeout.preflight_summary(package)
        actions[:0] = closeout.final_pass_actions(current_rounds(facts, batch_view["items"], package))
    freeze = closeout.freeze_alert(package) if state is not None else None
    if freeze:
        actions.insert(0, freeze)
    counts = {name: sum(1 for row in ticket_rows.values()
                        if isinstance(row, dict) and row.get("state") == name)
              for name in ("PENDING", "BLOCKED", "NEEDS-REVALIDATION", "SATISFIED", "RETIRED")}
    warnings = list(facts["warnings"]) + batch_view.get("warnings", [])
    if profile_error:
        warnings.append(profile_error)
    agent_view = agents.status_view(profile, facts.get("dispatches", []))
    timeout_minutes = _in_flight_timeout(profile)
    in_flight = _in_flight_view(facts.get("dispatches", []), timeout_minutes)
    routing_hint = "路由仅影响后续建议，不改写已有 agent 记录。"
    if not profile["routing"].get("implementer"):
        routing_hint += " 未配置实施代理路由时，默认回退：实施代理连续 502 停滞时可换 terra high 接手同一 worktree，并用 agent replace 登记。"
    declared = read_ticket_dependencies(package, state)[0]
    ticket_items = []
    for key, row in sorted(ticket_rows.items()):
        if isinstance(row, dict):
            item = {"id": key, "state": row.get("state")}
            item.update({name: row[name] for name in ("depends_on", "dependencies") if name in row})
            item["edges"] = _ticket_edges(row, declared.get(key, []))
            ticket_items.append(item)
    return {"package": str(Path(package).expanduser().absolute()), "pipeline": stages,
            "tickets": {"counts": counts, "items": ticket_items},
            "pending_returns": facts["uncovered_returns"], "uncovered_returns": facts["uncovered_returns"],
            "return_assignments": batch_view["return_assignments"], "review_rounds": facts["rounds"],
            "situation": situation, "agents": agent_view, "batches": batch_view["items"],
            "in_flight_dispatches": in_flight, "in_flight_timeout_minutes": timeout_minutes,
            "routing": profile["routing"], "routing_hint": routing_hint,
            "projection_status": facts["projection_status"], "state_status": facts["state_status"],
            "preflight": preflight, "actions": actions, "warnings": warnings,
            "next_step": _next_step(facts, stages, batch_view, situation, actions)}


def config_show(package: str | Path) -> dict:
    profile, warning = load_profile(package)
    return {"package": str(Path(package).expanduser().absolute()),
            "status": "undetermined" if warning else "confirmed", "profile": profile, "warning": warning}


def _writable_profile(package: str | Path) -> dict:
    profile, warning = load_profile(package)
    if warning:
        raise ValueError(f"profile 未确认，拒绝覆盖：{warning}")
    return profile


def config_set_route(package: str | Path, role: str, model: str, effort: str | None = None) -> dict:
    if not role.strip() or not model.strip() or (effort is not None and not effort.strip()):
        raise ValueError("role/model/effort 必须是非空字符串")
    profile = _writable_profile(package)
    route = dict(profile["routing"].get(role, {}))
    route["model"] = model.strip()
    if effort is not None:
        route["effort"] = effort.strip()
    profile["routing"][role] = route
    save_profile(package, profile)
    return config_show(package)


def config_set_in_flight_timeout(package: str | Path, minutes: int) -> dict:
    if type(minutes) is not int or minutes < 1:
        raise ValueError("在途超时分钟数必须是正整数")
    profile = _writable_profile(package)
    profile["in_flight_timeout_minutes"] = minutes
    save_profile(package, profile)
    return config_show(package)


def agent_register(package: str | Path, values: dict) -> dict:
    profile = _writable_profile(package)
    record = agents.register(profile, values)
    save_profile(package, profile)
    return record


def agent_update(package: str | Path, agent_id: str, changes: dict) -> dict:
    profile = _writable_profile(package)
    record = agents.update(profile, agent_id, changes)
    save_profile(package, profile)
    return record


def agent_replace(package: str | Path, agent_id: str, values: dict,
                  new_id: str | None, handoff_note: str) -> dict:
    profile = _writable_profile(package)
    result = agents.replace(profile, agent_id, values, new_id, handoff_note)
    save_profile(package, profile)
    return result


def agent_list(package: str | Path) -> dict:
    profile, warning = load_profile(package)
    facts = read_facts(package)
    trail_warnings = [message for message in facts["warnings"] if "trail" in message.lower()]
    warnings = [message for message in [warning, *trail_warnings] if message]
    return {"package": str(Path(package).expanduser().absolute()),
            "status": "undetermined" if warning else "confirmed", "warning": "; ".join(warnings) or None,
            **agents.status_view(profile, facts.get("dispatches", []))}


def batch_register(package: str | Path, values: dict) -> dict:
    profile = _writable_profile(package)
    record = batches.register(profile, values)
    save_profile(package, profile)
    return record


def batch_update(package: str | Path, batch_id: str, changes: dict) -> dict:
    profile = _writable_profile(package)
    record = batches.update(profile, batch_id, changes)
    save_profile(package, profile)
    return record


def batch_close(package: str | Path, batch_id: str) -> dict:
    profile = _writable_profile(package)
    record = batches.close(profile, batch_id)
    save_profile(package, profile)
    return record


def batch_list(package: str | Path) -> dict:
    profile, warning = load_profile(package)
    return {"package": str(Path(package).expanduser().absolute()),
            "status": "undetermined" if warning else "confirmed", "warning": warning,
            "batches": batches.list_batches(profile)}
