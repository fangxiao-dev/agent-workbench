"""Read-only adapters for Situation, package state, and do-review rounds."""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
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
    for parent in Path(__file__).resolve().parents:
        scripts = parent / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "do-review" / "scripts"
        if (scripts / "review_rules.py").is_file():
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
    raise FileNotFoundError(f"同仓库未找到 do-review modules（{ledger}）")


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


def _situation_path() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "situation.py"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("同仓库未找到 impl-package/scripts/situation.py")


def _load_situation_module(source: Path):
    name = "_dev_loop_situation_" + hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:12]
    spec = importlib.util.spec_from_file_location(name, source)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def read_situation(package: str | Path) -> tuple[dict | None, str | None]:
    source = _situation_path()
    scripts = str(source.parent)
    inserted = scripts not in sys.path
    if inserted:
        sys.path.insert(0, scripts)
    try:
        module = _load_situation_module(source)
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = module.main(["render", "--package", str(Path(package).expanduser().absolute()), "--json"])
        if code:
            raise RuntimeError(errors.getvalue().strip() or f"situation 返回 {code}")
        value = json.loads(output.getvalue())
        if not isinstance(value, dict):
            raise ValueError("situation 投影不是 object")
        return value, None
    except Exception as error:
        return None, f"Situation projection undetermined：{error}"
    finally:
        if inserted:
            sys.path.remove(scripts)


def read_terminal_coverage(package: Path) -> dict:
    """Latest terminal review coverage fact from state/trail; failures stay explicitly unknown."""
    source = _situation_path()
    scripts = str(source.parent)
    inserted = scripts not in sys.path
    if inserted:
        sys.path.insert(0, scripts)
    try:
        module = _load_situation_module(source)
        fact = module.terminal_coverage_fact(Path(package).expanduser().absolute())
        if not fact.known:
            return {"known": False, "reason": fact.reason or "terminal coverage 无法判定"}
        return {"known": True, "value": bool(fact.value)}
    except Exception as error:
        return {"known": False, "reason": f"terminal coverage 读取失败：{error}"}
    finally:
        if inserted:
            sys.path.remove(scripts)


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
    legacy = [path for path in package.rglob("*.rounds.json")
              if ".git" not in path.parts and not path.is_symlink()]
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
    for parent in Path(__file__).resolve().parents:
        scripts = parent / "plugin-marketplace" / "plugins" / "impl-package" / "scripts"
        source = scripts / "impl_package_runtime" / f"{name}.py"
        if not source.is_file():
            continue
        scripts_text = str(scripts)
        inserted = scripts_text not in sys.path
        if inserted:
            sys.path.insert(0, scripts_text)
        try:
            module = importlib.import_module(f"impl_package_runtime.{name}")
            if Path(module.__file__).resolve() != source.resolve():
                raise ImportError(f"impl-package engine 已从其他路径加载：{module.__file__}")
            return module
        finally:
            if inserted:
                sys.path.remove(scripts_text)
    raise FileNotFoundError("同仓库未找到 impl-package runtime engine")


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
    # Unreadable state/repo is already reported by the Situation projection; Gate stays the hard check.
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


def _current_attempt_dispatches(package: Path, state: dict | None) -> tuple[list[dict], list[dict], str | None]:
    attempt = (state.get("attempt") or {}).get("id") if isinstance(state, dict) else None
    if not isinstance(attempt, str) or not attempt:
        error = None if state is None else "当前 Attempt 未确认，无法读取 trail"
        return [], [], error
    attempt_path = Path(attempt)
    if attempt_path.is_absolute() or attempt_path.name != attempt or attempt in {".", ".."}:
        return [], [], "当前 Attempt ID 无效，无法读取 trail"
    try:
        rows = _package_engine_module()._active_trail_rows(package, attempt)
    except Exception as error:
        return [], [], f"当前 Attempt trail 无法读取：{error}"
    return _dispatches_from_trail(rows), _code_returns_from_trail(rows), None


def read_facts(package: str | Path) -> dict:
    """Read current package facts; a failed projection degrades to state.json."""
    root = Path(package).expanduser().absolute()
    projection, projection_error = None, None
    try:
        projection, projection_error = read_situation(root)
    except Exception as error:
        projection_error = f"Situation projection undetermined：{error}"
    state, state_error, state_status = read_package_state(root)
    source_state = ((projection or {}).get("sources") or {}).get("state") or {}
    source_state_warning = None
    if source_state.get("valid") is False:
        source_state_warning = source_state.get("reason") or "Situation 判定 state 无效"
        if not (state_status == "confirmed" and not (root / ".impl-package" / "state.json").exists()):
            state_status = "undetermined"
            state_error = source_state_warning
    warnings = [message for message in (projection_error, state_error) if message]
    warnings.extend(str(item) for item in (projection or {}).get("warnings", []))
    if source_state_warning and source_state_warning not in warnings:
        warnings.append(source_state_warning)
    try:
        rounds = [read_rounds_summary(path) for path in _round_files(root)]
    except OSError as error:
        rounds = []
        warnings.append(f"无法发现 rounds 文件：{error}")
    dispatches, code_returns, trail_error = _current_attempt_dispatches(root, state)
    if trail_error:
        warnings.append(trail_error)
    tickets = state.get("tickets", {}) if isinstance(state, dict) else {}
    all_terminal = bool(tickets) and all(
        isinstance(row, dict) and row.get("state") in {"SATISFIED", "RETIRED"}
        for row in tickets.values()
    )
    head = (projection or {}).get("head") if isinstance(projection, dict) else None
    return {"unregistered_amendments": read_unregistered_amendments(root), "projection": projection,
            "projection_status": "confirmed" if projection is not None else "undetermined",
            "state": state, "state_status": state_status, "rounds": rounds,
            "acceptance_gaps": read_acceptance_gaps(root, state, head),
            "terminal_coverage": read_terminal_coverage(root) if all_terminal else None,
            "formal_review": _formal_review_facts(root, state), "dispatches": dispatches,
            "code_returns": code_returns,
            "trail_status": "undetermined" if trail_error else "confirmed",
            "pending_returns": [item for item in (projection or {}).get("runnable", [])
                                if isinstance(item, dict) and item.get("source") == "pending-review"],
            "warnings": warnings}
