"""The merged next-step engine: status stages, actions, rules, reminders."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import agents, batches, closeout, facts, rules
from .. import review_reports
from .facts import BAD_VERDICTS

IN_FLIGHT_TIMEOUT_MINUTES = 60
STATUS_VALUES = {"done", "active", "pending", "blocked", "attention"}
PIPELINE = {
    "stages": [
        {"id": "intake", "label": "接入", "description": "接入或恢复实施包，核对新到的 intake 项。"},
        {"id": "tickets", "label": "Ticket 并行推进", "description": "按依赖和状态并行推进可运行 Ticket。"},
        {"id": "final-review", "label": "包级终审", "description": "收齐 worker return，完成 terminal-final 审阅与 findings 收敛。"},
        {"id": "final-verify", "label": "最终验证", "description": "核对 acceptance、required suites 与最终证据。"},
        {"id": "gate", "label": "Gate", "description": "根据权威验证结果记录包级 Gate。"},
        {"id": "closeout", "label": "收尾", "description": "完成 Gate 后的收尾与稳定知识回刷。"},
    ],
}
PIPELINE_STAGES = tuple(stage["id"] for stage in PIPELINE["stages"])
STAGE_COMMANDS = {
    "intake": "dev-with-track：核对 intake queue",
    "tickets": "/impl-package:dev-with-track",
    "final-review": "/impl-package:do-review phase=terminal-final",
    "final-verify": "/impl-package:dev-with-track Verify",
    "gate": "/impl-package:dev-with-track Gate",
    "closeout": "/impl-package:backfill-stable-docs",
}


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


def current_rounds(facts_: dict, batch_rows: list[dict], package: str | Path | None) -> list[dict]:
    """Ledger summaries that count for the current Attempt: batch-superseded ledgers and earlier Attempts removed."""
    state = facts_.get("state")
    superseded_paths = {_batch_rounds_path(row, package) for row in batch_rows
                        if row.get("status") == "superseded"}
    superseded_paths.discard(None)
    rounds = [row for row in facts_.get("rounds", [])
              if not isinstance(row, dict) or _rounds_path_key(row.get("path"), package) not in superseded_paths]
    rounds.extend(row["rounds_summary"] for row in batch_rows
                  if row.get("status") != "superseded" and isinstance(row.get("rounds_summary"), dict))
    return [round_ for round_ in rounds if isinstance(round_, dict)
            and _current_attempt_round(round_, state, package)]


def derive_pipeline(facts_: dict, batch_rows: list[dict] | None = None,
                    package: str | Path | None = None) -> list[dict]:
    state = facts_.get("state")
    tickets = state.get("tickets", {}) if isinstance(state, dict) else {}
    ticket_states = [row.get("state") for row in tickets.values() if isinstance(row, dict)]
    all_terminal = bool(ticket_states) and all(value in {"SATISFIED", "RETIRED"} for value in ticket_states)
    has_active_ticket = any(value in {"PENDING", "NEEDS-REVALIDATION"} for value in ticket_states)
    has_blocked_ticket = "BLOCKED" in ticket_states
    gate = facts_.get("gate") or {}
    verdict = gate.get("verdict")
    gate_present = gate.get("present")
    if gate_present is None:
        gate_present = verdict is not None
    state_confirmed = facts_.get("state_status") == "confirmed"
    gate_authoritative_pass = (state_confirmed and verdict == "pass"
                               and gate.get("error") is None and bool(gate_present))
    returns = facts_.get("uncovered_returns", facts_.get("pending_returns", []))
    trail_unknown = facts_.get("trail_status") == "undetermined"
    trail_error = facts_.get("trail_error") or "trail 读取失败"
    batch_rows = batch_rows or []
    rounds = current_rounds(facts_, batch_rows, package)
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
    acceptance_unknown_reason = None
    acceptance_gaps = facts_.get("acceptance_gaps")
    if isinstance(acceptance_gaps, dict) and "known" in acceptance_gaps:
        if acceptance_gaps.get("known") is True and isinstance(acceptance_gaps.get("gaps"), dict):
            acceptance_pending = any(bool(value) for value in acceptance_gaps["gaps"].values())
        else:
            acceptance_pending = False
            acceptance_unknown_reason = str(acceptance_gaps.get("reason") or "acceptance 事实未知")
    elif isinstance(acceptance_gaps, dict):
        acceptance_pending = any(bool(value) for value in acceptance_gaps.values())
    else:
        acceptance_pending = False
        acceptance_unknown_reason = "acceptance 事实未知" if acceptance_gaps is not None else None
    coverage = facts_.get("terminal_coverage")
    coverage_unknown_reason = None
    coverage_incomplete = False
    if isinstance(coverage, dict):
        if coverage.get("known") is False:
            coverage_unknown_reason = str(coverage.get("reason") or "terminal coverage 未知")
        elif coverage.get("known") is True:
            value = coverage.get("value")
            if value is False:
                coverage_incomplete = True
            elif value is None and all_terminal:
                coverage_unknown_reason = "terminal coverage 事实未知"
        else:
            coverage_unknown_reason = "terminal coverage 事实格式无效"
    elif coverage is False:
        coverage_incomplete = True
    elif coverage is None:
        if all_terminal:
            coverage_unknown_reason = "terminal coverage 事实缺失（未知）"
    elif coverage is not True:
        coverage_unknown_reason = "terminal coverage 事实格式无效"
    terminal_coverage_incomplete = coverage_incomplete
    report_mode = bool(facts_.get("report_mode"))
    if report_mode:
        # Report mode: the report-derived terminal coverage fact replaces ledger convergence.
        review_converged = (isinstance(coverage, dict) and coverage.get("known") is True
                            and coverage.get("value") is True and all_terminal)
    if not state_confirmed:
        intake = ("attention", f"Package state 未确认：{facts_.get('state_error') or 'state.json 不可读'}")
        ticket_stage = ("attention", "Ticket 状态缺失或未确认")
    else:
        intake = ("done", "state.json 与 Ticket 集合可读")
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
    if trail_unknown and ticket_stage[0] != "attention":
        ticket_stage = ("attention", f"trail 读取失败：{trail_error}")
    open_batches = [row for row in batch_rows if row.get("status") == "open"]
    tickets_incomplete = state_confirmed and bool(ticket_states) and not all_terminal
    early_terminal_review = tickets_incomplete and bool(final_rounds)
    if ambiguous_final_source:
        review_stage = ("attention", "多个 terminal-final 文件来源冲突或不明，请主控核对对应终审文件")
    elif trail_unknown:
        review_stage = ("attention", f"trail 读取失败：{trail_error}，无法确认待审 return")
    elif report_mode:
        if not all_terminal:
            review_stage = ("pending", "Ticket 尚未全部收口；票级审阅由各票报告推导，satisfy 时核对")
        elif coverage_unknown_reason:
            review_stage = ("attention", f"终审报告状态未知：{coverage_unknown_reason}")
        elif review_converged:
            review_stage = ("done", "终审报告齐全：各轨 PASS、accept 已关闭、分诊完整、终审后改动已覆盖")
        else:
            reason = coverage.get("reason") if isinstance(coverage, dict) else None
            review_stage = ("active", f"终审报告未完成：{reason or '见 next 的审阅动作'}")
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
            review_stage = ("active", "审阅轮次已收敛，待主控逐票核对并导出")
        else:
            review_stage = ("active", f"有 {len(open_batches)} 个 open 审阅批次处理中")
    elif coverage_unknown_reason:
        review_stage = ("attention", f"terminal coverage 未知：{coverage_unknown_reason}，不能确认终审完成")
    elif terminal_coverage_incomplete:
        review_stage = ("active", "terminal-final coverage 不完整：对修复 diff 做 delta review 并把 PASS 结果追加到 terminal_summary.deltaReviews，或改动大时重启终审")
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
    gate_conflict = (acceptance_pending or terminal_coverage_incomplete
                     or acceptance_unknown_reason is not None or coverage_unknown_reason is not None
                     or (verdict == "pass" and not gate_present))
    if acceptance_unknown_reason:
        verify_stage = ("attention", f"验收事实未知：{acceptance_unknown_reason}，不能确认最终验证")
    elif coverage_unknown_reason:
        verify_stage = ("attention", f"terminal coverage 未知：{coverage_unknown_reason}，不能确认最终验证")
    elif terminal_coverage_incomplete:
        verify_stage = ("attention", "terminal-final coverage 不完整，不能确认最终验证")
    elif not state_confirmed and not gate_authoritative_pass:
        verify_stage = ("attention", "Package state 未确认，不能确认最终验证")
    elif verdict == "pass" and (gate_conflict or gate.get("error") is not None or not gate_present):
        verify_stage = ("attention", "Gate pass 与当前缺口冲突，需主控核对")
    elif gate_authoritative_pass:
        verify_stage = ("done", "Gate pass 证明最终验证已完成")
    elif review_converged and acceptance_pending:
        verify_stage = ("active", "仍有未完成的 acceptance/evidence 缺口")
    elif review_converged and gate_present and verdict is not None:
        verify_stage = ("done", "Gate 已有结论")
    elif review_converged and not gate_present:
        verify_stage = ("active", "终审已收敛，确认最终验证并准备 Gate")
    elif review_converged:
        verify_stage = ("active", "终审已收敛，等待最终验证事实")
    else:
        verify_stage = ("pending", "等待 terminal-final 审阅收敛。【重要】terminal-final 与最终 Journey 走查可并行或交替，只要求落在同一代码 HEAD；全量门禁在两者完成并冻结 HEAD 后再跑")
    if acceptance_unknown_reason:
        gate_stage = ("attention", f"验收事实未知：{acceptance_unknown_reason}，不能确认 Gate 状态")
    elif coverage_unknown_reason:
        gate_stage = ("attention", f"terminal coverage 未知：{coverage_unknown_reason}，不能确认 Gate 状态")
    elif not state_confirmed and not gate_authoritative_pass:
        gate_stage = ("attention", "Package state 未确认，不能确认 Gate 状态")
    elif verdict == "pass" and (gate_conflict or gate.get("error") is not None or not gate_present):
        gate_stage = ("attention", "Gate pass 与当前缺口冲突，需主控核对")
    elif gate_authoritative_pass:
        gate_stage = ("done", "Gate verdict 为 pass")
    elif verdict in {"fail", "blocked", "defer"}:
        gate_stage = ("blocked", f"Gate verdict 为 {verdict}")
    elif verify_stage[0] == "done":
        gate_stage = ("active", "最终验证完成，等待 Gate")
    else:
        gate_stage = ("pending", "等待最终验证完成")
    closeout_stage = (("attention", "Gate 已通过；没有可确认的 closeout 状态")
                      if gate_authoritative_pass and not gate_conflict
                      else ("pending", "等待 Gate 完成"))
    values = {"intake": intake, "tickets": ticket_stage, "final-review": review_stage,
              "final-verify": verify_stage, "gate": gate_stage, "closeout": closeout_stage}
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
               if isinstance(row, dict) and row.get("status") in {"open", "closed"}
               and return_id in row.get("returns", [])]
    return matches[0] if len(matches) == 1 else None


def _unlinked_current_rounds(facts_: dict, batch_view: dict, package: str | Path,
                             attempt: str | None) -> list[dict]:
    state = facts_.get("state")
    references = {_rounds_path_key(row.get("rounds_file"), package)
                  for row in batch_view.get("items", []) if row.get("rounds_file")}
    references.discard(None)
    return [row for row in facts_.get("rounds", [])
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
    if batch.get("status") == "closed" or summary.get("converged") is True:
        return "complete", summary
    tracks = summary.get("tracks", [])
    has_non_pass = any(isinstance(track, dict) and track.get("verdict") is not None
                       and track.get("verdict") != "PASS" for track in tracks)
    if summary.get("open_findings_count", 0) or has_non_pass:
        return "triage", summary
    return "continue", summary


def _other_ready_tickets(rule_actions: list[dict], current: str) -> list[str]:
    result = []
    for item in rule_actions:
        ticket = _ticket_id(item.get("subject")) if isinstance(item, dict) else None
        if item.get("id") == "multiple-ready-tickets" and ticket and ticket != current and ticket not in result:
            result.append(ticket)
    return result


def _review_actions(facts_: dict, batch_view: dict, rule_actions: list[dict],
                    package: str | Path) -> list[dict]:
    pending = {}
    pending_rule_ids = set()
    for item in facts_.get("code_returns", []):
        return_id = _return_id(item)
        if return_id:
            pending[return_id] = item
    for item in facts_.get("pending_returns", []):
        if not isinstance(item, dict):
            continue
        return_id = _return_id(item)
        if return_id:
            pending[return_id] = {**pending.get(return_id, {}), **item}
            pending_rule_ids.add(return_id)

    formal_reviews = facts_.get("formal_review", {})
    state = facts_.get("state") or {}
    attempt = ((state.get("attempt") or {}).get("id") if isinstance(state, dict) else None)
    runnable_returns = {_return_id(item): item for item in facts_.get("pending_returns", [])
                        if isinstance(item, dict)}
    unlinked_rounds = _unlinked_current_rounds(facts_, batch_view, package, attempt)
    actions = []
    for return_id, item in pending.items():
        ticket = _ticket_id(item.get("subject"))
        if not ticket:
            continue
        review = formal_reviews.get(ticket, {}) if isinstance(formal_reviews, dict) else {}
        required = review.get("required") if isinstance(review, dict) else None
        if required is not True and return_id not in pending_rule_ids:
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
            association = f"确认对应 ledger 头已登记 Tickets（{rounds_file}）"
            actions.append({"object": ticket, "return_id": return_id,
                            "skill": "/impl-package:do-review", "command": "核对已有审阅轮次",
                            "reason": f"{ticket} 已有未关联到批次的审阅轮次；核对后{association}，再继续，不要重复开轮。",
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
            other = _other_ready_tickets(rule_actions, ticket)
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
    for item in rule_actions:
        if not isinstance(item, dict) or not item.get("command"):
            continue
        subject = item.get("subject") or item.get("id")
        actions.append({"object": subject, "subjects": [subject], "skill": item.get("skill") or "main-session",
                        "command": item["command"], "reason": item.get("reason", item.get("id", "rule")),
                        "important": bool(item.get("important")), "kind": "rule",
                        "id": item.get("id"), "subject": subject})
    return sorted(actions, key=lambda action: (not action["important"], str(action["object"]),
                                               str(action.get("return_id", ""))))


def _in_flight_view(dispatches: list[dict]) -> list[dict]:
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
        important = waiting is not None and waiting > IN_FLIGHT_TIMEOUT_MINUTES
        row = {"object": dispatch.get("subject") or "attempt", "dispatch_id": dispatch.get("dispatch_id"),
               "candidate_id": dispatch.get("candidate_id"), "worker": worker,
               "dispatched_at": timestamp, "waiting_minutes": waiting, "important": important}
        if important:
            row["alert"] = (f"【重要】{worker} 派出 {waiting} 分钟未返回：核对代理是否仍在运行、消息是否送达，再决定续派或替换。")
        result.append(row)
    return result


def _action_to_next(action: dict) -> dict:
    return {
        "id": str(action.get("id") or action.get("kind") or "action"),
        "subject": action.get("subject") or action.get("object") or "attempt",
        "command": action.get("command") or "",
        "skill": action.get("skill") or "main-session",
        "important": bool(action.get("important")),
        "reason": action.get("reason") or "",
    }


def _pick_next(stages: list[dict], batch_view: dict, actions: list[dict],
               blocking: list[dict]) -> tuple[dict, list[dict], dict]:
    if blocking:
        entry = blocking[0]
        subject = "package" if entry["id"] == "state-missing" else "attempt"
        next_item = {
            "id": entry["id"], "subject": subject, "command": entry["fix"],
            "skill": "impl_package_state.py", "important": True, "reason": entry["reason"],
        }
        return next_item, [], {"command": next_item["command"], "reason": next_item["reason"]}
    chosen = next((action for action in actions if action.get("important")), None)
    if chosen is None:
        chosen = next((action for action in actions if action.get("kind") in {"pending-return", "report"}), None)
    if chosen is None:
        alerts = next((row for row in batch_view.get("items", []) if row.get("alerts")), None)
        if alerts:
            chosen = {
                "id": "batch-alert", "subject": alerts.get("batch_id") or "batch",
                "skill": "/impl-package:do-review", "important": True,
                "command": "核对影响范围后处理：等价用 evidence carry-forward，否则按核对结果重新登记",
                "reason": "；".join(alerts["alerts"]),
            }
    if chosen is None:
        chosen = next((action for action in actions if action.get("kind") == "rule"), None)
    if chosen is None:
        for row in reversed(batch_view.get("items", [])):
            if row.get("status") != "open":
                continue
            summary = row.get("rounds_summary") or {}
            if summary.get("status") == "undetermined":
                chosen = {"id": "review-batch", "subject": row.get("batch_id"), "skill": "/impl-package:do-review",
                          "command": "核对审阅批次 rounds 文件", "important": True,
                          "reason": f"{row.get('batch_id')} 摘要状态为 undetermined"}
            elif summary.get("converged"):
                chosen = {"id": "review-batch", "subject": row.get("batch_id"), "skill": "/impl-package:do-review",
                          "command": "/impl-package/do-review", "important": False,
                          "reason": f"{row.get('batch_id')} 已收敛；逐票核对并完成导出"}
            else:
                chosen = {"id": "review-batch", "subject": row.get("batch_id"), "skill": "/impl-package:do-review",
                          "command": "/impl-package/do-review", "important": False,
                          "reason": f"继续处理 open 审阅批次 {row.get('batch_id')}"}
            break
    if chosen is None:
        current = next((stage for stage in stages if stage["status"] != "done"), stages[-1])
        chosen = {"id": current["id"], "subject": "package", "skill": "dev-with-track",
                  "command": STAGE_COMMANDS[current["id"]], "important": False,
                  "reason": current["reason"]}
    next_item = _action_to_next(chosen)
    alternatives = []
    seen = {(next_item["command"], next_item["subject"])}
    for action in actions:
        item = _action_to_next(action)
        key = (item["command"], item["subject"])
        if key in seen or not item["command"]:
            continue
        seen.add(key)
        alternatives.append({"id": item["id"], "subject": item["subject"],
                             "command": item["command"], "reason": item["reason"]})
    return next_item, alternatives, {"command": next_item["command"], "reason": next_item["reason"]}


def _failed_facts(reason: str, attempt: str | None = None, head: str | None = None) -> dict:
    return {
        "snapshot": None, "unregistered_amendments": [], "state": None,
        "state_status": "undetermined", "state_error": reason, "rounds": [],
        "acceptance_gaps": {"known": False, "reason": reason},
        "terminal_coverage": {"known": False, "reason": reason},
        "formal_review": {}, "dispatches": [], "code_returns": [], "trail_status": "undetermined",
        "trail_error": reason, "pending_returns": [],
        "gate": {"present": False, "verdict": None, "error": None},
        "head": head, "attempt": attempt, "warnings": [reason],
    }


def _ticket_edges(row: dict, declared: list) -> list[dict]:
    """State-resolved dependencies win; otherwise the ones declared by the Ticket file."""
    typed = row.get("dependencies")
    pairs = [(kind, target) for kind, targets in typed.items() if isinstance(targets, list)
             for target in targets] if isinstance(typed, dict) else []
    if not pairs and isinstance(row.get("depends_on"), list):
        pairs = [("implementation", target) for target in row["depends_on"]]
    return [{"on": target, "kind": kind} for kind, target in pairs or declared if isinstance(target, str)]


def status_view(package: str | Path) -> dict:
    """Return the complete read-only package snapshot; reads fail closed."""
    root = Path(package).expanduser().absolute()
    try:
        read = facts.read_facts(root)
    except Exception as error:  # unreadable package: never treat as healthy
        read = _failed_facts(f"读取失败（fail-closed）：{error}")
    snapshot = read.get("snapshot")
    rule_result = rules.evaluate(snapshot) if snapshot is not None else {
        "blocking": [{
            "id": "state-missing",
            "reason": f"state.json 不可用（fail-closed）：{read.get('state_error') or read.get('trail_error') or '读取失败'}",
            "fix": rules.STATE_MISSING_FIX,
        }],
        "actions": [], "reminders": [],
    }
    model = getattr(snapshot, "model", None)
    batch_view = batches.status_view(
        read.get("pending_returns", []), root, read.get("code_returns", []), model=model,
    )
    pipeline_facts = {**read, "uncovered_returns": batch_view["uncovered_returns"]}
    report_mode = model is not None and review_reports.is_report_mode(getattr(model, "tickets", None))
    if report_mode:
        pipeline_facts["report_mode"] = True
        pipeline_facts["uncovered_returns"] = []
    stages = derive_pipeline(pipeline_facts, batch_view["items"], root)
    actions = _review_actions(pipeline_facts, batch_view, rule_result["actions"], root)
    if report_mode:
        # Ledger-based pending-return/triage actions do not apply; reports drive the next step.
        actions = [a for a in actions if a.get("kind") not in {"pending-return", "triage"}]
        ticket_states = {key: row.get("state") for key, row in (pipeline_facts.get("state") or {}).get("tickets", {}).items()
                         if isinstance(row, dict)}
        actions[:0] = review_reports.derive_actions(root, model.tickets, getattr(model, "plan", None),
                                                    ticket_states, pipeline_facts.get("head"))
    unregistered = pipeline_facts.get("unregistered_amendments") or []
    if unregistered:
        actions.insert(0, {"object": "、".join(unregistered), "skill": "/impl-package:dev-with-track",
                           "command": "impl_package_state.py package amendment add",
                           "reason": f"【重要】合同文件 {'、'.join(unregistered)} 已改但未登记 Amendment："
                                     "先 amendment add 登记并告知 Owner，再派依赖它的实现。",
                           "important": True, "kind": "amendment"})
    review_stage = next((stage for stage in stages if stage["id"] == "final-review"), None)
    preflight = None
    if review_stage and review_stage["status"] != "pending":
        preflight = closeout.preflight_summary(root)
        if not report_mode:
            actions[:0] = closeout.final_pass_actions(current_rounds(pipeline_facts, batch_view["items"], root))
    state = pipeline_facts.get("state")
    freeze = closeout.freeze_alert(root) if state is not None else None
    if freeze:
        actions.insert(0, freeze)
    ticket_rows = state.get("tickets", {}) if isinstance(state, dict) else {}
    counts = {name: sum(1 for row in ticket_rows.values()
                        if isinstance(row, dict) and row.get("state") == name)
              for name in ("PENDING", "BLOCKED", "NEEDS-REVALIDATION", "SATISFIED", "RETIRED")}
    warnings = list(pipeline_facts.get("warnings", [])) + batch_view.get("warnings", [])
    agent_view = agents.status_view(pipeline_facts.get("dispatches", []))
    in_flight = _in_flight_view(pipeline_facts.get("dispatches", []))
    declared = model.dependencies if model is not None else {}
    ticket_items = []
    for key, row in sorted(ticket_rows.items()):
        if isinstance(row, dict):
            item = {"id": key, "state": row.get("state")}
            item.update({name: row[name] for name in ("depends_on", "dependencies") if name in row})
            item["edges"] = _ticket_edges(row, declared.get(key, []))
            ticket_items.append(item)
    blocking = rule_result["blocking"]
    next_item, alternatives, next_step = _pick_next(stages, batch_view, actions, blocking)
    package_rel = str(root)
    if snapshot is not None and getattr(snapshot.reader, "repo", None) is not None \
            and getattr(snapshot.reader, "package_rel", None) is not None:
        package_rel = snapshot.reader.package_rel.as_posix()
    return {
        "formatVersion": "3.7",
        "package": package_rel,
        "packagePath": str(root),
        "attempt": pipeline_facts.get("attempt"),
        "head": pipeline_facts.get("head"),
        "blocking": blocking,
        "stages": stages,
        "next": next_item,
        "alternatives": alternatives,
        "reminders": rule_result["reminders"],
        "tickets": {"counts": counts, "items": ticket_items},
        "inFlight": in_flight,
        "agents": agent_view,
        "reviews": read.get("rounds", []),
        # dev-loop compatibility fields still consumed by the board/text renderer
        "pipeline": stages,
        "state_status": pipeline_facts.get("state_status"),
        "trailStatus": pipeline_facts.get("trail_status"),
        "trailError": pipeline_facts.get("trail_error"),
        "pending_returns": pipeline_facts.get("uncovered_returns", pipeline_facts.get("pending_returns", [])),
        "uncovered_returns": pipeline_facts.get("uncovered_returns", pipeline_facts.get("pending_returns", [])),
        "return_assignments": batch_view["return_assignments"],
        "review_rounds": pipeline_facts.get("rounds", []),
        "batches": batch_view["items"],
        "in_flight_dispatches": in_flight,
        "in_flight_timeout_minutes": IN_FLIGHT_TIMEOUT_MINUTES,
        "preflight": preflight,
        "actions": actions,
        "warnings": warnings,
        "next_step": next_step,
    }


def status_text(status: dict) -> str:
    """Concise human-readable rendering of the engine output."""
    lines = [
        f"Package: {status.get('package')}",
        f"Attempt: {status.get('attempt') or '?'}  HEAD: {(status.get('head') or '?')[:12]}",
    ]
    if status.get("blocking"):
        lines.append("Blocking:")
        lines.extend(f"- {item['id']}: {item['reason']} — 修复: {item['fix']}" for item in status["blocking"])
    next_item = status.get("next") or {}
    lines.append(f"下一步: {next_item.get('command', '')} — {next_item.get('reason', '')}")
    if status.get("alternatives"):
        lines.append("备选:")
        lines.extend(f"- {item.get('id')}: {item.get('command')} — {item.get('reason')}" for item in status["alternatives"])
    if status.get("reminders"):
        lines.append("提醒:")
        lines.extend(f"- {item.get('id')}: {item.get('text')}" for item in status["reminders"])
    lines.append("Pipeline:")
    lines.extend(f"- {stage.get('label', stage['id'])} ({stage['id']}): {stage['status']} — {stage['reason']}"
                 for stage in status.get("stages", []))
    counts = ", ".join(f"{name}={count}" for name, count in status.get("tickets", {}).get("counts", {}).items())
    lines.append(f"Tickets: {counts}")
    in_flight = status.get("inFlight", [])
    lines.append(f"在途无返回: {len(in_flight)}（超时提示阈值 {status.get('in_flight_timeout_minutes', 60)} 分钟）")
    if status.get("warnings"):
        lines.append("读取提示: " + "; ".join(status["warnings"]))
    return "\n".join(lines)
