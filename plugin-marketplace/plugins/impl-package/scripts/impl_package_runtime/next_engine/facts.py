"""Read-only fact adapters for package state, do-review rounds, and trail."""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

TICKET_STATES = ("PENDING", "BLOCKED", "NEEDS-REVALIDATION", "SATISFIED", "RETIRED")
BAD_VERDICTS = {"UNCERTAIN", "INCOMPLETE", "FAIL"}


def read_package_state(package: str | Path) -> tuple[dict | None, str | None, str]:
    root = Path(package).expanduser().absolute()
    canonical = root / ".impl-package" / "state.json"
    path = canonical if canonical.exists() or canonical.is_symlink() else root / "state.json"
    if path.is_symlink() or (path.parent != root and path.parent.is_symlink()):
        return None, f"拒绝读取 symlink state：{path}", "undetermined"
    if not path.is_file():
        return None, f"state.json 不存在：{path}", "unconfirmed"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        return None, f"state.json 无法读取：{error}", "undetermined"
    if not isinstance(value, dict):
        return None, "state.json 顶层不是 object", "undetermined"
    attempt, tickets = value.get("attempt"), value.get("tickets")
    if not isinstance(attempt, dict) or not attempt.get("id") or not isinstance(tickets, dict):
        return None, "state.json 缺少有效 attempt.id/tickets", "undetermined"
    if any(not isinstance(row, dict) or row.get("state") not in TICKET_STATES for row in tickets.values()):
        return value, "state.json 含无法判定的 Ticket 状态", "undetermined"
    return value, None, "confirmed"


def _rounds_failure(path: Path, status: str, reason: str) -> dict:
    return {"path": str(path), "status": status, "group": None, "round": None, "review_round": None,
            "phase": None, "open_seq": 0, "closed": False, "tracks": [],
            "open_findings": [], "open_findings_count": 0, "converged": False,
            "group_state": None, "group_complete": False, "group_next_action": None,
            "review_state": None, "review_group_state": None, "review_next": None,
            "review_alternatives": [],
            "reviewed_head": None, "reasons": [reason]}


def _ledger_for_rounds(path: Path) -> Path:
    name = path.name
    return path.with_name(name[: -len(".rounds.json")] + ".md") if name.endswith(".rounds.json") else path.with_suffix(".md")


def review_decision(rounds_path: str | Path, state: dict | None = None) -> dict | None:
    """do-review's `derive_next` result for one ledger; None when it cannot be derived."""
    try:
        path = Path(rounds_path)
        ledger = _ledger_for_rounds(path)
        ledger_module, state_module, next_module, _export_module = _review_modules(ledger)
        if ledger.is_file() and path.is_file():
            # A ledger on disk is judged on the same view as `review_rounds.py status`.
            rounds, findings, done = state_module.chain_view(ledger)
        else:
            if state is None:
                state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                return None
            rounds, findings, done = (state.get(key) if isinstance(state.get(key), list) else []
                                      for key in ("rounds", "findings", "triageDone"))
        decision = next_module.derive_next(
            ledger, rounds, findings, state_module.build_report_facts(ledger, rounds), done)
        return decision if isinstance(decision, dict) else None
    except (OSError, ValueError, RuntimeError, ImportError, KeyError, TypeError):
        return None


def review_workflow() -> dict:
    """State table and its deterministic board projection."""
    _ledger_module, _state_module, next_module, _export_module = _review_modules(Path(__file__))
    return next_module.review_workflow()


def _review_fields(decision: dict | None) -> dict:
    decision = decision or {}
    return {"review_state": decision.get("state"), "review_group_state": decision.get("groupState"),
            "review_next": decision.get("next"), "review_alternatives": decision.get("alternatives") or []}


def _review_modules(ledger: Path):
    scripts = Path(__file__).resolve().parents[3] / "skills" / "do-review" / "scripts"
    if not (scripts / "review_rules.py").is_file():
        raise FileNotFoundError(f"impl-package 插件内未找到 do-review modules（{scripts}）")
    scripts_text = str(scripts)
    inserted = scripts_text not in sys.path
    if inserted:
        sys.path.insert(0, scripts_text)
    try:
        modules = tuple(importlib.import_module(name) for name in
                        ("review_ledger", "review_state", "review_next", "review_export"))
        if any(Path(module.__file__).resolve() != (scripts / f"{name}.py").resolve()
               for name, module in zip(("review_ledger", "review_state", "review_next", "review_export"), modules)):
            raise ImportError(f"审阅模块已从其他路径加载：{scripts}")
        return modules
    finally:
        if inserted:
            sys.path.remove(scripts_text)


def read_rounds_summary(path: str | Path) -> dict:
    """Summarize the latest ledger round without treating silence as PASS."""
    ledger = Path(path)
    if ledger.is_symlink():
        return _rounds_failure(ledger, "undetermined", "拒绝读取 symlink rounds 文件")
    if not ledger.is_file():
        return _rounds_failure(ledger, "unconfirmed", "rounds 文件不存在")
    try:
        state = json.loads(ledger.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        return _rounds_failure(ledger, "undetermined", f"rounds JSON 无法读取：{error}")
    if not isinstance(state, dict) or not isinstance(state.get("rounds"), list) or not isinstance(state.get("findings"), list):
        return _rounds_failure(ledger, "undetermined", "rounds JSON 缺少 rounds/findings list")
    if not state["rounds"]:
        return _rounds_failure(ledger, "unconfirmed", "没有已登记的审阅轮次")
    latest = state["rounds"][-1]
    if not isinstance(latest, dict) or not isinstance(latest.get("tracks"), dict):
        return _rounds_failure(ledger, "undetermined", "最新轮次结构无效")
    group, phase, number = latest.get("group"), latest.get("phase"), latest.get("round")
    if not isinstance(group, str) or not group or not isinstance(phase, str) or not isinstance(number, int):
        return _rounds_failure(ledger, "undetermined", "最新轮次缺少 group/round/phase")
    tracks = [{"track": name, "verdict": result.get("verdict") if isinstance(result, dict) else None}
              for name, result in latest["tracks"].items()]
    # 每轨在本组（含 closure 轮）里最后一次的 verdict：终审 Gate 要求各轨最终为 PASS
    final_track_verdicts: dict = {}
    for row in state["rounds"]:
        if isinstance(row, dict) and row.get("group") == latest.get("group") and isinstance(row.get("tracks"), dict):
            for name, result in row["tracks"].items():
                final_track_verdicts[name] = result.get("verdict") if isinstance(result, dict) else None
    code_rounds = [row for row in state["rounds"]
                   if isinstance(row, dict) and row.get("group") == group and row.get("phase") != "plan"
                   and row.get("closed") is True]
    review_round = max((row.get("round") for row in code_rounds if isinstance(row.get("round"), int)), default=None)
    head_source = max(code_rounds, key=lambda row: row.get("openSeq", 0)) if code_rounds else latest
    heads = {result.get("reviewedHead") for result in (head_source.get("tracks") or {}).values()
             if isinstance(result, dict) and isinstance(result.get("reviewedHead"), str)}
    reviewed_head = heads.pop() if len(heads) == 1 else None
    if any(not isinstance(item, dict) for item in state["findings"]):
        return _rounds_failure(ledger, "undetermined", "findings 中存在无效记录")
    decision = review_decision(ledger, state)
    try:
        # The latest round of a terminal ledger may be a closure round, so the header names the ledger.
        module = _review_modules(ledger)[0]
        header = _ledger_for_rounds(ledger)
        terminal = module.is_terminal_ledger(header)
        topic = module.ledger_header_value(header, "Topic") if header.is_file() else None
    except (OSError, ValueError, ImportError):
        terminal, topic = False, None
    reasons = []
    if latest.get("closed") is not True:
        reasons.append("当前轮次尚未关闭")
    if not tracks:
        reasons.append("没有登记审阅轨")
    for track in tracks:
        verdict = track["verdict"]
        if verdict is None:
            reasons.append(f"{track['track']} 尚未返回")
        elif verdict != "PASS":
            reasons.append(f"{track['track']} verdict 为 {verdict}")

    try:
        _ledger_module, state_module, _next_module, _export_module = _review_modules(ledger)
        group_summary = state_module.group_status(ledger, group)
        findings = [{"id": finding.get("id"), "status": finding.get("status"), "ledger": str(source)}
                    for source, _, finding in state_module.group_findings(ledger, group)
                    if state_module.blocking(finding)]
    except Exception as error:
        return {"path": str(ledger), "status": "undetermined", "group": group, "round": number,
                "review_round": review_round, "phase": phase, "terminal": terminal, "topic": topic,
                "open_seq": latest.get("openSeq", 0),
                "closed": latest.get("closed") is True,
                "tracks": tracks, "final_track_verdicts": final_track_verdicts,
                "open_findings": [], "open_findings_count": 0, "converged": False,
                "group_state": None, "group_complete": False, "group_next_action": None,
                "reviewed_head": reviewed_head, **_review_fields(decision),
                "reasons": [*reasons, f"无法确认 do-review group 收敛：{error}"]}
    if findings:
        reasons.append(f"仍有 {len(findings)} 个 open/fixed finding")
    group_reasons = group_summary.get("reasons", [])
    reasons.extend(f"group: {reason}" for reason in group_reasons)
    if not group_summary.get("converged") and not group_reasons:
        reasons.append(f"group state 为 {group_summary.get('state')}，尚未收敛")
    round_passed = (latest.get("closed") is True and bool(tracks)
                    and all(track["verdict"] == "PASS" for track in tracks) and not findings)
    converged = round_passed and bool(group_summary.get("converged"))
    return {"path": str(ledger), "status": "confirmed" if converged else "unconfirmed",
            "group": group, "round": number, "review_round": review_round,
            "phase": phase, "terminal": terminal, "topic": topic, "open_seq": latest.get("openSeq", 0),
            "closed": latest.get("closed") is True, "tracks": tracks,
            "final_track_verdicts": final_track_verdicts, "open_findings": findings,
            "open_findings_count": len(findings), "group_state": group_summary.get("state"),
            "group_complete": bool(group_summary.get("complete")),
            "group_next_action": group_summary.get("nextAction"),
            "reviewed_head": reviewed_head, **_review_fields(decision),
            "converged": converged, "reasons": reasons}


def read_terminal_coverage(package: Path) -> dict:
    """Latest terminal review coverage fact from state/trail; failures stay explicitly unknown."""
    try:
        from impl_package_runtime.gate_facts import terminal_coverage_fact
        fact = terminal_coverage_fact(Path(package).expanduser().absolute())
        if not fact.known:
            return {"known": False, "reason": fact.reason or "terminal coverage 无法判定"}
        return {"known": True, "value": bool(fact.value)}
    except Exception as error:
        return {"known": False, "reason": f"terminal coverage 读取失败：{error}"}


def read_acceptance_gaps(package: Path, state: dict | None, head: str | None) -> dict:
    """Acceptance/evidence gaps derived from the 3.7 package model and Git; failures stay explicitly unknown."""
    if not isinstance(state, dict):
        return {"known": False, "reason": "state.json 不可用"}
    if not isinstance(head, str) or not head:
        return {"known": False, "reason": "Git HEAD 未知"}
    try:
        runtime = _package_engine_module()
        model, model_error = read_package_model(package)
        if model_error or model is None or not isinstance(model.state, dict):
            raise RuntimeError(model_error or "Package model 缺少 state")
        status = runtime._acceptance_status(
            package, model, model.state, head,
            attempt_active=model.state.get("lifecycle") != "frozen",
        )
        gaps = {
            "journey_incomplete": any(row["reach"] < row["total"] for row in status["journeys"]),
            "required_suite_missing": any(not row["valid"] for row in status["suites"]),
            "evidence_revalidation_pending": bool(status["staleEvidence"]),
            "amendment_pending_or_unregistered": bool(status["pendingAmendments"] or status["unregisteredAmendments"]),
            "release_order_missing": status["releaseRequired"] and not status["releaseValid"],
        }
    except Exception as error:
        return {"known": False, "reason": f"acceptance 事实读取失败：{error}"}
    return {"known": True, "gaps": gaps}


def _review_directories(package: Path) -> list[Path]:
    """Legacy package-local review dir plus the derived external dir for the current Attempt."""
    directories = []
    state, _, _ = read_package_state(package)
    attempt = (state.get("attempt") or {}).get("id") if isinstance(state, dict) else None
    if isinstance(attempt, str) and attempt not in {"", ".", ".."} and Path(attempt).name == attempt:
        directories.append(package / "execution" / attempt / "reviews")
    try:
        ledger_module, _state_module, _next_module, _export_module = _review_modules(package)
        directories.append(ledger_module.package_review_directory(package)[2])
    except (OSError, ValueError, RuntimeError, ImportError):
        pass
    return directories


def _round_files(package: Path) -> list[Path]:
    if not package.is_dir():
        return []
    legacy = []
    for current, directories, files in os.walk(package):
        directories[:] = [name for name in directories if name != ".git"]
        for name in files:
            if name.endswith(".rounds.json"):
                path = Path(current) / name
                if not path.is_symlink():
                    legacy.append(path)
    external = [path for directory in _review_directories(package) if directory.is_dir()
                for path in directory.glob("*.rounds.json") if not path.is_symlink()]
    return sorted(set(legacy + external))


def review_ledgers(package: Path) -> list[dict]:
    """Ledgers in the review directories: Tickets from the header, reviewed head from the round records."""
    if not package.is_dir():
        return []
    try:
        module, _state_module, _next_module, _export_module = _review_modules(package)
    except (OSError, ValueError, RuntimeError, ImportError):
        return []
    result = []
    for directory in _review_directories(package):
        if not directory.is_dir():
            continue
        for ledger in sorted(directory.glob("*.md")):
            rounds = ledger.with_suffix(".rounds.json")
            if ledger.is_symlink() or not rounds.is_file():
                continue
            try:
                summary = read_rounds_summary(rounds)
                tickets = module.ledger_tickets(ledger)
            except Exception:
                continue
            result.append({"ledger": str(ledger), "rounds_path": str(rounds),
                           "tickets": tickets, "reviewed_head": summary.get("reviewed_head"),
                           "rounds_summary": summary})
    return result


def read_package_model(package: str | Path) -> tuple[object | None, str | None]:
    """Load the validated 3.7 PackageModel once; return (model, error)."""
    root = Path(package).expanduser().absolute()
    try:
        module = _package_engine_module("package_model")
        scripts = str(Path(module.__file__).resolve().parents[1])
        inserted = scripts not in sys.path
        if inserted:
            sys.path.insert(0, scripts)
        try:
            return module.load(root), None
        finally:
            if inserted:
                sys.path.remove(scripts)
    except Exception as error:
        return None, str(error)


def _package_engine_module(name: str = "engine"):
    module_name = f"impl_package_runtime.{name}"
    module = importlib.import_module(module_name)
    expected = Path(__file__).resolve().parents[1] / f"{name}.py"
    if Path(module.__file__).resolve() != expected.resolve():
        raise ImportError(f"impl-package engine 已从其他路径加载：{module.__file__}")
    return module


def read_ticket_dependencies(package: str | Path, state: dict | None) -> tuple[dict[str, list], str | None]:
    """Typed `(kind, ticket)` edges from tickets/*.yaml via the 3.7 package model."""
    root = Path(package).expanduser().absolute()
    attempt = (state.get("attempt") or {}).get("id") if isinstance(state, dict) else None
    if not isinstance(attempt, str) or not (root / "tickets").is_dir():
        return {}, None
    model, error = read_package_model(root)
    if error or model is None:
        return {}, f"Ticket 依赖无法读取：{error or 'Package model 不可用'}"
    return model.dependencies, None


def read_unregistered_amendments(package: Path) -> list[str]:
    """Contract files changed since contractBaseline without an Amendment; same check `gate preflight` runs."""
    if not (package / ".impl-package" / "state.json").is_file():
        return []
    # Unreadable state/repo is already reported by the next-step engine; Gate stays the hard check.
    try:
        model, error = read_package_model(package)
        if error or model is None or not isinstance(model.state, dict):
            return []
        plan = _package_engine_module("plan_tickets")
        rows = plan._contract_amendment_findings(package, model.repo_root, model.state["acceptance"])
        return [row["path"] for row in rows]
    except Exception:
        return []


def _formal_review_facts(package: Path, state: dict | None) -> dict[str, dict]:
    tickets = state.get("tickets", {}) if isinstance(state, dict) else {}
    identifiers = [ticket for ticket, row in tickets.items() if isinstance(row, dict)]
    attempt = (state.get("attempt") or {}).get("id") if isinstance(state, dict) else None
    if not isinstance(attempt, str) or not attempt:
        reason = "当前 Attempt 未确认，无法读取 Ticket Coverage"
        return {ticket: {"required": None, "reason": reason} for ticket in identifiers}
    model, error = read_package_model(package)
    if error or model is None:
        reason = f"Ticket Coverage 无法读取：{error or 'Package model 不可用'}"
        return {ticket: {"required": None, "reason": reason} for ticket in identifiers}

    result = {}
    for document in model.tickets:
        ticket = document.get("id")
        coverage = document.get("coverage")
        value = coverage.get("requiredReview") if isinstance(coverage, dict) else None
        if not isinstance(ticket, str):
            continue
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("required"), bool)
            or not isinstance(value.get("reason"), str)
            or not value["reason"].strip()
        ):
            result[ticket] = {"required": None, "reason": "Ticket Coverage 缺少 Required review"}
            continue
        result[ticket] = {"required": value["required"], "reason": value["reason"].strip()}
    for ticket in identifiers:
        result.setdefault(ticket, {"required": None, "reason": "当前 Attempt 中缺少可读 Ticket Coverage"})
    return result


def _dispatches_from_trail(rows: list[dict]) -> list[dict]:
    dispatches = {}
    returned = set()
    for row in rows:
        if row.get("kind") == "dispatch":
            dispatch_id = row.get("dispatch_id")
            if isinstance(dispatch_id, str) and dispatch_id.strip():
                dispatches.setdefault(dispatch_id, row)
        elif row.get("kind") == "worker-return":
            dispatch_id = row.get("of")
            if isinstance(dispatch_id, str) and dispatch_id.strip():
                returned.add(dispatch_id)
    return [{"dispatch_id": dispatch_id, "candidate_id": row.get("candidate_id"),
             "subject": row.get("subject"), "mode": row.get("mode"), "worker": row.get("worker"),
             "receipt": row.get("receipt"),
             "returned": dispatch_id in returned,
             "dispatched_at": row.get("ts") if isinstance(row.get("ts"), str) else None,
             "seq": row.get("seq")}
            for dispatch_id, row in sorted(dispatches.items(),
                                           key=lambda item: (item[1].get("seq")
                                                             if type(item[1].get("seq")) is int else 0,
                                                             item[0]))]


def _code_returns_from_trail(rows: list[dict]) -> list[dict]:
    returns = {}
    for row in rows:
        return_id = row.get("return_id")
        dispatch_id = row.get("of")
        if (row.get("kind") == "worker-return" and isinstance(return_id, str) and return_id.strip()
                and isinstance(dispatch_id, str) and isinstance(row.get("code_delta"), dict)):
            returns.setdefault(return_id, {"return_id": return_id, "dispatch_id": dispatch_id,
                                           "subject": row.get("subject"), "code_delta": row["code_delta"],
                                           "consumption_id": row.get("consumption_id"),
                                           "returned_at": row.get("ts")})
    return list(returns.values())


def pending_review_actions(snapshot) -> list[dict]:
    """Code returns that have no matching real delta review dispatch yet."""
    from impl_package_runtime.admission import _dispatch_is_running, _dispatch_returns, _event_kind

    review_dispatches = [
        row for row in snapshot.trail.rows
        if _dispatch_is_running(row)
        and isinstance(row.get("reviews"), str)
        and row.get("receipt")
    ]
    runnable: list[dict] = []
    for row in _dispatch_returns(snapshot).values():
        if _event_kind(row) != "worker-return" or not isinstance(row.get("code_delta"), dict):
            continue
        return_id = row.get("return_id")
        reviewed = any(
            review.get("reviews") == return_id
            and review.get("subject") == row.get("subject")
            and review.get("code_delta") == row.get("code_delta")
            and review.get("consumption_id") == row.get("consumption_id")
            for review in review_dispatches
        )
        if not isinstance(return_id, str) or reviewed:
            continue
        item = {
            "candidate_id": f"review:{return_id}",
            "source": "pending-review",
            "subject": row.get("subject"),
            "mode": "verify",
            "action_id": "dispatch-delta-review",
            "resource_keys": [],
            "return_id": return_id,
            "code_delta": row["code_delta"],
            "consumption_id": row.get("consumption_id"),
            "protocol": "",
            "action_ids": ["dispatch-delta-review"],
            "actions": [{
                "id": "dispatch-delta-review",
                "by": "dispatch",
                "do": "$dispatcher mode=verify，派发该 return 的独立 delta review",
                "effect": "固定 return_id/code_delta/consumption_id 后派发真实 review",
            }],
            "reason": "该代码增量尚无真实 review receipt，由主控检查当前容量后派审",
        }
        runnable.append(item)
    return runnable


def read_facts(package: str | Path) -> dict:
    """Read current package facts from one validated snapshot; failures degrade explicitly."""
    from impl_package_runtime.next_engine.package import PackageReader
    from impl_package_runtime.next_engine.snapshot import _build_snapshot

    root = Path(package).expanduser().absolute()
    snapshot = _build_snapshot(PackageReader(root, None))
    warnings = list(snapshot.warnings)
    state = snapshot.state.raw if snapshot.state.valid else None
    state_status = "confirmed" if snapshot.state.valid else "undetermined"
    if not snapshot.state.valid and snapshot.state.error:
        if snapshot.state.error not in warnings:
            warnings.append(snapshot.state.error)
    try:
        rounds = [read_rounds_summary(path) for path in _round_files(root)]
    except OSError as error:
        rounds = []
        warnings.append(f"无法发现 rounds 文件：{error}")
    if snapshot.trail.error:
        warnings.append(snapshot.trail.error)
    rows = [] if snapshot.trail.error else snapshot.trail.rows
    dispatches = _dispatches_from_trail(rows)
    code_returns = _code_returns_from_trail(rows)
    tickets = state.get("tickets", {}) if isinstance(state, dict) else {}
    all_terminal = bool(tickets) and all(
        isinstance(row, dict) and row.get("state") in {"SATISFIED", "RETIRED"}
        for row in tickets.values()
    )
    head = snapshot.head
    gate = snapshot.gate
    return {
        "snapshot": snapshot,
        "unregistered_amendments": read_unregistered_amendments(root),
        "state": state,
        "state_status": state_status,
        "state_error": snapshot.state.error,
        "rounds": rounds,
        "acceptance_gaps": read_acceptance_gaps(root, state, head),
        "terminal_coverage": read_terminal_coverage(root) if all_terminal else None,
        "formal_review": _formal_review_facts(root, state),
        "dispatches": dispatches,
        "code_returns": code_returns,
        "trail_status": "undetermined" if snapshot.trail.error else "confirmed",
        "trail_error": snapshot.trail.error,
        "pending_returns": pending_review_actions(snapshot),
        "gate": {"present": gate.present, "verdict": gate.verdict, "error": gate.error},
        "head": head,
        "attempt": snapshot.state.attempt_id,
        "warnings": warnings,
    }
