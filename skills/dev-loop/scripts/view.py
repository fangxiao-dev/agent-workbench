"""Static HTML board for a package: status_view plus review ledgers and journey evidence, read only."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shlex
import tempfile
from functools import lru_cache
from pathlib import Path

from . import engine, facts

FINDING_FIELDS = ("id", "round", "severity", "status", "summary", "class", "track")
SUMMARY_ORDER = ("审阅中", "修复中", "待关闭", "开发中", "阻塞")
# Display names shared with the page (embedded as `names`).
TRACK_NAMES = {"A": "代码", "C": "合同", "S": "安全", "Safety": "安全", "Closure": "复核"}
PHASE_NAMES = {"plan": "方案审阅", "initial": "初审", "topic": "专题审阅", "finding-closure": "复审", "terminal-final": "终审"}
FINDING_NAMES = {"open": "待修", "fixed": "已修待核", "verified": "已核实", "downgraded": "已降级"}
VERDICT_WORDS = {"PASS": "通过", "FAIL": "未过", "UNCERTAIN": "存疑", "INCOMPLETE": "不完整"}
# Consecutive follow-the-suggestion decisions of these commands collapse into one history line.
MERGEABLE = ("triage add", "triage fixed", "triage verify", "triage reopen", "triage downgrade")
# Board capsules and graph metadata are declared in review_rules.STATE_TABLE.
@lru_cache(maxsize=1)
def _review_workflow_data() -> dict:
    return facts.review_workflow()


def _situation_status(state: str | None) -> str | None:
    return next((row["status"] for row in _review_workflow_data()["situations"]
                 if row["name"] == state), None)


def ticket_status(state: str | None, in_flight: set[str], open_round: bool,
                  open_findings: bool, returned: bool) -> str:
    """Capsule for one Ticket; the first matching line wins.

    `open_findings` means the current review group has an open finding or its latest round failed.
    """
    if state == "SATISFIED":
        return "已通过"
    if state == "RETIRED":
        return "已退役"
    if state == "BLOCKED":
        return "阻塞"
    if "fix" in in_flight:
        return "修复中"
    if "implement" in in_flight:
        return "开发中"
    if open_round or in_flight & {"review", "verify"}:
        return "审阅中"
    if open_findings:
        return "修复中"
    return "审阅中" if returned else "未开始"


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _natural(value: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value)]


def _read_ledgers(paths: list[Path], warnings: list[str]) -> list[dict]:
    result = []
    for path in paths:
        try:
            if path.is_symlink():
                raise ValueError("拒绝读取 symlink")
            ledger = json.loads(path.read_text(encoding="utf-8"))
            rows = {name: ledger[name] for name in ("rounds", "findings")}
            if any(not isinstance(value, list) or any(not isinstance(row, dict) for row in value)
                   for value in rows.values()):
                raise ValueError("rounds/findings 结构无效")
            done, decisions = ledger.get("triageDone"), ledger.get("decisions")
            header = path.with_name(path.name[:-len(".rounds.json")] + ".md")
            module = facts._review_modules(path)[0]
            topic = module.ledger_header_value(header, "Topic") if header.is_file() else None
            result.append({"path": str(path), "topic": topic, **rows,
                           "triageDone": done if isinstance(done, list) else [],
                           "decisions": [row for row in decisions if isinstance(row, dict)]
                           if isinstance(decisions, list) else []})
        except (OSError, ValueError, KeyError, TypeError) as error:
            warnings.append(f"轮次文件无法读取：{path}（{error}）")
    return result


def _display_state(root: Path) -> dict:
    """Partial state for board decoration; full validation stays in the package model."""
    try:
        value = json.loads((root / ".impl-package" / "state.json").read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def collect_extra(package: str | Path) -> dict:
    """What status_view does not carry: Ticket titles, round history, journey-step evidence."""
    root = Path(package).expanduser().absolute()
    model, model_error = facts.read_package_model(root)
    state = model.state if model is not None and isinstance(model.state, dict) else None
    if state is None:
        state = _display_state(root)
    extra = {"titles": {}, "ledgers": [], "journey_steps": [], "warnings": []}
    attempt = (state.get("attempt") or {}).get("id")
    if isinstance(attempt, str) and attempt != ".." and Path(attempt).name == attempt:
        if model is None:
            message = model_error or "Package model 不可用"
            extra["warnings"].append(f"Ticket 标题无法读取：{message}")
            if (root / "tickets").is_dir():
                extra["warnings"].append(f"Ticket 依赖无法读取：{message}")
        else:
            for document in model.tickets:
                title = document.get("title")
                if isinstance(title, str) and title.strip():
                    # The board already prints the id, so drop a leading "T01 —" / "01 —".
                    names = "|".join(map(re.escape, (document["id"], document["id"].lstrip("T"))))
                    extra["titles"][document["id"]] = re.sub(rf"^(?:{names})\s*[—–:：·-]+\s*", "",
                                                             title.strip())
        reviews = root / "execution" / attempt / "reviews"
        paths = sorted(reviews.glob("*.rounds.json"))
        review_dirs = [reviews]
        try:
            external = facts._review_modules(root)[0].package_review_directory(root)[2]
            review_dirs.append(external)
            paths += sorted(external.glob("*.rounds.json"))
        except (OSError, ValueError, RuntimeError, ImportError):
            external = None
        extra["ledgers"] = _read_ledgers(paths, extra["warnings"])
        index = state.get("evidenceIndex")
        records = [row for rows in (index.values() if isinstance(index, dict) else []) for row in rows
                   if isinstance(row, dict)]
        has_review_evidence = any(row.get("kind") == "review" for row in records)
        trail = root / "execution" / attempt / "trail.jsonl"
        if not has_review_evidence and trail.is_file():
            try:
                has_review_evidence = "review" in trail.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                pass
        if has_review_evidence and not any(d.is_dir() and any(d.iterdir()) for d in review_dirs):
            try:
                home = facts._review_modules(root)[0].review_home()
            except (OSError, ValueError, RuntimeError, ImportError):
                home = external or reviews
            extra["warnings"].append(
                f"未读取到审阅目录：当前审阅根 {home}；state 已有 review 证据，但该目录不存在或为空，"
                "可能是 IMPL_PACKAGE_REVIEW_HOME 与建 ledger 时不同。"
            )
    for records in (state.get("evidenceIndex", {}).values() if isinstance(state.get("evidenceIndex"), dict) else []):
        extra["journey_steps"] += [row for row in records
                                   if isinstance(row, dict) and row.get("kind") == "journey-step"]
    return extra


def _summaries(status: dict) -> list[dict]:
    rows = list(status.get("review_rounds") or [])
    rows += [batch.get("rounds_summary") for batch in status.get("batches") or []]
    return [row for row in rows if isinstance(row, dict) and row.get("path")]


def _latest_only_ledgers(status: dict) -> list[dict]:
    """A plain `status --json` file has only the latest round per ledger."""
    result = {}
    for row in _summaries(status):
        if row.get("round") is None:
            continue
        tracks = {t["track"]: {"verdict": t.get("verdict")} for t in row.get("tracks") or []}
        result[_key(row["path"])] = {
            "path": row["path"], "findings": [], "known_findings": False, "partial": True, "terminal": row.get("terminal") is True, "topic": row.get("topic"),
            "rounds": [{**{k: row.get(k) for k in ("round", "group", "phase", "closed")},
                        "openSeq": row.get("open_seq", 0), "tracks": tracks}]}
    return list(result.values())


def _journeys(records: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for row in records:
        if all(isinstance(row.get(k), str) for k in ("journeyId", "runId", "stepId")):
            grouped.setdefault(row["journeyId"], []).append(row)
    result = []
    for journey in sorted(grouped, key=_natural):
        rows = sorted(grouped[journey], key=lambda r: r.get("recordedAt") or "")
        # shortcut: columns are only the steps that have evidence; use the Spec step list once status carries it.
        steps = sorted({r["stepId"] for r in rows}, key=_natural)
        first = {}
        for row in rows:
            first.setdefault(row["runId"], row.get("recordedAt") or "")
        latest = {(r["runId"], r["stepId"]): r for r in rows}
        carried: dict[str, str] = {}
        runs = []
        for run in sorted(first, key=lambda r: (first[r], _natural(r))):
            cells = []
            for step in steps:
                row = latest.get((run, step))
                if row is None:
                    cells.append({"kind": "carried", "note": carried[step]} if step in carried
                                 else {"kind": "none", "note": ""})
                    continue
                forward = row.get("carriedForward")
                if row.get("invalidatedBy"):
                    cells.append({"kind": "none", "note": f"证据已失效：{row['invalidatedBy']}"})
                    carried.pop(step, None)
                    continue
                passed = row.get("conclusion") == "supporting"
                note = f"{row.get('conclusion')} @ {str(row.get('revision') or '')[:9]}"
                carried.pop(step, None)
                if passed and isinstance(forward, dict):
                    carried[step] = (f"沿用 {run}，至 {str(forward.get('to') or '')[:9]}："
                                     f"{forward.get('reason')}（{forward.get('judgedBy')}）")
                    note += f"；{carried[step]}"
                cells.append({"kind": "pass" if passed else "fail", "note": note,
                              "forwarded": passed and isinstance(forward, dict)})
            # A run's type is the registered re-verification route of its evidence.
            routes = sorted({r["route"] for r in rows if r["runId"] == run and isinstance(r.get("route"), str)})
            runs.append({"id": run, "type": "、".join(routes) or "未登记", "cells": cells})
        result.append({"id": journey, "steps": steps, "runs": runs})
    return result


def _groups(status: dict) -> list[dict]:
    """Review groups of every usable ledger, oldest first, each with its owning Tickets."""
    extra = status.get("view_extra") or {}
    batch_tickets: dict[str, set[str]] = {}
    superseded = set()
    for batch in status.get("batches") or []:
        path = (batch.get("rounds_summary") or {}).get("path")
        if not path:
            continue
        if batch.get("status") == "superseded":
            superseded.add(_key(path))
        else:
            batch_tickets.setdefault(_key(path), set()).update(batch.get("tickets") or [])

    ledgers = list(extra.get("ledgers") or _latest_only_ledgers(status))
    groups: dict[tuple, dict] = {}
    for ledger in ledgers:
        key = _key(ledger["path"])
        if key in superseded:
            continue
        owners = batch_tickets.get(key, set())
        review = None if ledger.get("partial") else facts.review_decision(ledger["path"], {
            "rounds": ledger.get("rounds") or [], "findings": ledger.get("findings") or [],
            "triageDone": ledger.get("triageDone") or []})
        for row in sorted(ledger.get("rounds") or [], key=lambda r: r.get("round") or 0):
            group = groups.setdefault((key, row.get("group")), {
                "id": row.get("group"), "order": (row.get("openSeq") or 0, key), "tickets": sorted(owners),
                "final": False, "topic": ledger.get("topic"), "rounds": [], "findings": [], "review": review,
                "known_findings": ledger.get("known_findings", True)})
            group["final"] = group["final"] or bool(ledger.get("terminal")) or row.get("phase") == "terminal-final"
            tracks = [{"track": name, "verdict": (t or {}).get("verdict"), "report": (t or {}).get("report")}
                      for name, t in (row.get("tracks") or {}).items()]
            group["rounds"].append({"n": row.get("round"), "phase": row.get("phase"),
                                    "closed": row.get("closed") is True, "tracks": tracks})
        for finding in ledger.get("findings") or []:
            group = groups.get((key, finding.get("group")))
            if group is None:
                continue
            targets = finding.get("tickets")
            targets = targets if isinstance(targets, list) and all(isinstance(t, str) for t in targets) else []
            group["findings"].append({**{k: finding.get(k) for k in FINDING_FIELDS}, "tickets": targets})
    return sorted(groups.values(), key=lambda g: g["order"])


def _track_name(track) -> str:
    short = re.sub(r"^Track\s+", "", str(track), flags=re.IGNORECASE)
    return TRACK_NAMES.get(short, short)


def _id_range(ids: list[str]) -> str:
    """F2、F3、F4、F5 reads as F2–F5; gaps stay listed."""
    runs: list[list[tuple]] = []
    for value in sorted(set(ids), key=_natural):
        match = re.fullmatch(r"(\D*)(\d+)", value)
        key = (match[1], int(match[2]), value) if match else (value, None, value)
        last = runs[-1][-1] if runs else None
        if last and match and last[0] == key[0] and last[1] is not None and last[1] + 1 == key[1]:
            runs[-1].append(key)
        else:
            runs.append([key])
    return "、".join(f"{run[0][2]}–{run[-1][2]}" if len(run) > 2 else "、".join(k[2] for k in run) for run in runs)


def _action_label(actions: list[dict]) -> str:
    """One plain line for one review action, or for a run of the same command."""
    action = actions[0]
    command = str(action.get("command") or "")
    ids = _id_range([str(a["id"]) for a in actions if a.get("id")]) or "问题"
    if command == "open":
        phase = action.get("phase")
        label = (f"开新组 {action.get('group') or ''} 确认" if action.get("succeeds")
                 else f"开始{PHASE_NAMES.get(phase, '审阅')}")
        tracks = "、".join(map(_track_name, action.get("tracks") or []))
        return f"{label}（{tracks}）" if tracks and phase != "finding-closure" else label
    if command == "triage add":
        if len(actions) > 1:
            return f"登记 {len(actions)} 个问题"
        return f"登记问题（候选 {action['candidate']}）" if action.get("candidate") else "登记问题"
    if command == "triage done":
        return f"判定第 {action.get('round') or '?'} 轮候选不成立"
    if command == "triage fixed":
        return f"{ids} 登记修复" + ("并自检" if action.get("self-verified") else "")
    if command == "triage verify":
        return f"核实 {ids} 通过"
    if command == "triage reopen":
        return f"重新打开 {ids}"
    if command == "triage downgrade":
        return f"降级 {ids}"
    if command == "export":
        return "导出审阅证据" if action.get("apply") else "预览导出"
    return "登记审阅报告" if command == "record" else command or "未知动作"


def _parse_command(line: str) -> dict:
    """A rendered review_rounds.py line in the shape the ledger records decisions in."""
    try:
        words = shlex.split(line)
    except ValueError:
        return {"command": line}
    start = next((i + 1 for i, word in enumerate(words) if word.endswith("review_rounds.py")), 0)
    words = words[start:]
    if not words:
        return {"command": line}
    command, rest = words[0], words[1:]
    if command == "triage" and rest:
        command, rest = f"triage {rest[0]}", rest[1:]
    action: dict = {"command": command}
    for index, flag in enumerate(rest):
        if not flag.startswith("--"):
            continue
        value = rest[index + 1] if index + 1 < len(rest) and not rest[index + 1].startswith("--") else True
        if isinstance(value, str) and value.startswith("<"):
            continue  # a placeholder the parent still has to fill in
        if flag == "--track":
            action.setdefault("tracks", []).append(value)
        else:
            action[flag[2:]] = value
    return action


def _offer(line: str) -> dict:
    return {"label": _action_label([_parse_command(line)]), "command": line}


def _progress(groups: list[dict], review: dict | None, capsule: str, fallback: str) -> tuple[str, dict]:
    """(headline after the status capsule, what the Ticket is waiting for right now)."""
    if not review:
        return "", {"text": fallback, "next": None, "alternatives": []}
    group = groups[-1]
    state = review.get("state")
    phase = PHASE_NAMES.get(group["rounds"][-1].get("phase"), "审阅")
    label = next((row["label"] for row in _review_workflow_data()["situations"] if row["name"] == state),
                 str(state))
    count = {status: sum(f.get("status") == status for f in group["findings"]) for status in ("open", "fixed")}
    missing = review.get("missing") or []
    if state == "round-open":
        number = {1: "一", 2: "两", 3: "三", 4: "四"}.get(len(missing), str(len(missing)))
        text = f"{phase}已开，还差{'、'.join(map(_track_name, missing))}{number}轨回报"
        headline = f"{group['id']} {phase}，等待 {len(missing)} 轨回报"
    else:
        text = {
            "no-group": "还没开始审阅",
            "needs-triage": "有审阅结果没通过，等主控分诊",
            "needs-verify": "复审已回，等主控核实修复",
            "plan-fixing": f"方案有 {count['open']} 个问题，等修订",
            "plan-recheck": "方案等待重新审阅",
            "capped": "代码轮已到上限仍未完成，等开新组接替",
            "fixing": f"还有 {count['open']} 个问题待修",
            "needs-closure": f"{count['fixed']} 个修复已登记，等开复审",
            "plan-pass": "方案已通过，等开代码审阅",
            "complete": "本组尚未收敛，等开新组确认",
            "converged": "审阅已收敛，等导出审阅证据",
            "exported": "审阅已完成，证据已导出",
        }.get(state, label)
        headline = f"{group['id']} {phase}" + ("" if label == capsule else f"，{label}")
    return headline, {"text": text, "next": _offer(review["next"]) if review.get("next") else None,
                      "alternatives": [_offer(line) for line in review.get("alternatives") or []]}


def _timeline(rows: list[dict]) -> list[dict]:
    """Recorded decisions oldest first, with consecutive quiet runs of one command merged."""
    runs: list[dict] = []
    for row in rows:
        action = row.get("action") if isinstance(row.get("action"), dict) else {}
        kind = (action.get("command"), bool(action.get("self-verified")))
        quiet = row.get("choice") == "next" and not row.get("reason") and kind[0] in MERGEABLE
        if quiet and runs and runs[-1]["quiet"] and runs[-1]["kind"] == kind:
            runs[-1]["actions"].append(action)
            runs[-1]["at"] = row.get("at")
            continue
        offered = row.get("offeredNext")
        runs.append({"kind": kind, "quiet": quiet, "actions": [action], "at": row.get("at"),
                     "choice": row.get("choice"), "reason": row.get("reason"),
                     "offered": {"label": _action_label([offered]), "action": offered}
                     if row.get("choice") == "deviation" and isinstance(offered, dict) else None})
    return [{"label": _action_label(run["actions"]),
             **{key: run[key] for key in ("actions", "at", "choice", "reason", "offered")}} for run in runs]


def _round_line(row: dict) -> dict:
    """History line for a group with no recorded decisions."""
    verdicts = "、".join(
        _track_name(t["track"]) + (VERDICT_WORDS.get(t["verdict"], t["verdict"]) if t["verdict"]
                                   else "未返回" if row["closed"] else "等待回报")
        for t in row["tracks"])
    return {"label": f"第 {row['n']} 轮{PHASE_NAMES.get(row['phase'], row['phase'] or '')} · {verdicts}",
            "actions": [], "at": None, "choice": None, "reason": None, "offered": None}


def _group_summary(group: dict) -> str:
    findings = group["findings"]
    total = len(findings)
    count = {status: sum(f.get("status") == status for f in findings) for status in FINDING_NAMES}
    if not group.get("known_findings", True):
        result = "问题明细未读取"
    elif not total:
        result = "无问题"
    elif count["verified"] == total:
        result = f"{total} 个问题全部核实"
    else:
        result = f"{total} 个问题：" + "、".join(
            f"{number} {FINDING_NAMES[status]}" for status, number in count.items() if number)
    running = " · 进行中" if any(not row["closed"] for row in group["rounds"]) else ""
    return f"{len(group['rounds'])} 轮 · {result}{running}"


def _history(status: dict, groups: list[dict]) -> list[dict]:
    """Newest group first, each with a one-line summary and a newest-first timeline."""
    decisions = {_key(ledger["path"]): ledger.get("decisions") or []
                 for ledger in (status.get("view_extra") or {}).get("ledgers") or []}
    result = []
    for group in groups:
        rows = [row for row in decisions.get(group["order"][1], [])
                # `open --succeeds` is recorded under the old group but belongs to the one it opens.
                if ((row.get("action") if isinstance(row.get("action"), dict) else {}).get("group")
                    or row.get("group")) == group["id"]]
        entries = (_timeline(sorted(rows, key=lambda row: str(row.get("at") or "")))
                   or [_round_line(row) for row in group["rounds"]])
        result.append({"id": group["id"], "current": group is groups[-1], "summary": _group_summary(group),
                       "entries": entries[::-1]})
    return result[::-1]


def _group_complete(group: dict) -> bool:
    """Every finding verified or downgraded and the latest round raised no new design finding."""
    if not group.get("known_findings", True):
        return False
    if group.get("topic") and ((group.get("review") or {}).get("state") == "needs-triage"
                               or not group.get("review") and any(
                                   track.get("verdict") in facts.BAD_VERDICTS
                                   for row in group["rounds"] for track in row["tracks"])):
        return False
    if not group["rounds"] or any(row["closed"] is not True for row in group["rounds"]):
        return False
    if any(f.get("status") not in ("verified", "downgraded") for f in group["findings"]):
        return False
    latest = group["rounds"][-1]
    return not any(f.get("class") == "design" and f.get("status") != "downgraded" and f.get("round") == latest["n"]
                   for f in group["findings"])


def _current(groups: list[dict]) -> dict:
    """What the latest group says now: per-track latest verdict, open round, unresolved work."""
    if not groups:
        return {"tracks": [], "open": False, "openFindings": 0, "unresolved": False,
                "groupNo": 0, "round": None}
    group = groups[-1]
    tracks = {}
    for row in group["rounds"]:
        for track in row["tracks"]:
            tracks[track["track"]] = track["verdict"] or ("未返回" if row["closed"] else "进行中")
    latest = group["rounds"][-1]
    open_findings = sum(1 for f in group["findings"] if f["status"] == "open")
    failed = any(t["verdict"] in facts.BAD_VERDICTS for t in latest["tracks"])
    if _group_complete(group):
        # A complete group is done: no pill may still look failed.
        tracks = {name: "PASS" for name in tracks}
    else:
        # Per track: a FAIL whose own findings are all closed reads as pass; without an
        # attributable finding the track cannot be judged, so do not show the raw FAIL.
        adjusted = {}
        for name, value in tracks.items():
            if value not in facts.BAD_VERDICTS:
                adjusted[name] = value
                continue
            if group.get("topic") and (group.get("review") or {}).get("state") == "needs-triage":
                adjusted[name] = value
                continue
            owned = [f for f in group["findings"] if f.get("track") == name]
            if owned and all(f.get("status") in ("verified", "downgraded") for f in owned):
                adjusted[name] = "PASS"
            elif not owned:
                adjusted[name] = "无法判定"
            else:
                adjusted[name] = value
        tracks = adjusted
    return {"tracks": [{"track": k, "verdict": v} for k, v in tracks.items()],
            "open": not latest["closed"], "openFindings": open_findings,
            "unresolved": bool(open_findings) or failed, "groupNo": len(groups), "round": latest["n"]}


def _layout(tickets: list[dict]) -> None:
    """Longest-path columns; rows ordered by the average row of the parents."""
    by_id = {t["id"]: t for t in tickets}
    column: dict[str, int] = {}

    def depth(ticket: str, seen: frozenset) -> int:
        if ticket not in column:
            # `seen` stops a cyclic saved status from recursing forever.
            column[ticket] = max((depth(d["on"], seen | {ticket}) + 1 for d in by_id[ticket]["deps"]
                                  if d["on"] != ticket and d["on"] not in seen), default=0)
        return column[ticket]

    for ticket in by_id:
        depth(ticket, frozenset())
    columns = [[t for t in by_id if column[t] == c] for c in range(max(column.values(), default=-1) + 1)]
    height = max(map(len, columns), default=0)
    rows: dict[str, float] = {}

    def parent_row(ticket: str) -> float:
        deps = by_id[ticket]["deps"]
        parents = [d["on"] for d in deps if d["kind"] == "implementation"] or [d["on"] for d in deps]
        return sum(rows.get(p, 0) for p in parents) / max(1, len(parents))

    for index, members in enumerate(columns):
        if index:
            members.sort(key=parent_row)
        for position, ticket in enumerate(members):
            rows[ticket] = position + (height - len(members)) / 2
            by_id[ticket].update(column=index, row=rows[ticket])


def _summary_line(tickets: list[dict], final: dict) -> str:
    parts = []
    for status in SUMMARY_ORDER:
        rows = [t for t in tickets if t["status"] == status]
        if not rows:
            continue
        if status == "审阅中":
            parts += [f"{t['id']} 第 {t['groupNo']} 组审阅中" if t["groupNo"] else f"{t['id']} 审阅中"
                      for t in rows]
        else:
            counts = [f"{t['id']}×{t['openFindings']}" for t in rows if t["openFindings"]]
            suffix = f"（待修 {'，'.join(counts)}）" if status == "修复中" and counts else ""
            parts.append(f"{'、'.join(t['id'] for t in rows)} {status}{suffix}")
    if final["status"] in ("审阅中", "修复中") and final["round"]:
        parts.append(f"终审 R{final['round']} {final['status']}")
    return "；".join(parts) or "没有在途事项"


WF_COLUMN_ORDER = ("plan", "main", "cap")
WF_COLUMN_CENTERS = {"plan": 130, "main": 500, "cap": 740}
WF_NODE_WIDTH, WF_NODE_HEIGHT, WF_ROW_GAP = 144, 52, 92
WF_EDGE_LANE_GAP, WF_LANE_MARGIN = 16, 28
WF_LABEL_CHAR, WF_LABEL_HEIGHT = 13, 16
WF_ROUTE_BACK = ("loop", "return-left", "return-right", "return-inner")


def _workflow_layout(nodes: list[dict], edges: list[dict]) -> dict[str, dict]:
    """Topologically order forward edges, then pack each declared column."""
    by_name = {node["name"]: node for node in nodes}
    source_order = {node["name"]: index for index, node in enumerate(nodes)}
    pairs = {(edge["source"], edge["target"]) for edge in edges
             if edge["channel"] not in WF_ROUTE_BACK}
    incoming = {name: 0 for name in by_name}
    outgoing = {name: [] for name in by_name}
    for source, target in pairs:
        incoming[target] += 1
        outgoing[source].append(target)
    rank = {name: 0 for name in by_name}
    ready = [name for name, count in incoming.items() if count == 0]
    order = []
    while ready:
        ready.sort(key=lambda name: (rank[name], source_order[name]))
        source = ready.pop(0)
        order.append(source)
        for target in outgoing[source]:
            rank[target] = max(rank[target], rank[source] + 1)
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target)
    if len(order) != len(nodes):
        raise ValueError("审阅状态表的正向边存在环，无法按拓扑序布局")

    columns = list(WF_COLUMN_ORDER) + sorted({node["column"] for node in nodes} - set(WF_COLUMN_ORDER))
    centers = {column: WF_COLUMN_CENTERS.get(column, 130 + index * 315)
               for index, column in enumerate(columns)}
    positions = {}
    for column in columns:
        members = [name for name in order if by_name[name]["column"] == column]
        for index, name in enumerate(members):
            positions[name] = {"x": centers[column], "y": 40 + index * WF_ROW_GAP}

    # A cap node branches from the main path, so anchor it below its latest predecessor.
    cap_members = [name for name in order if by_name[name]["column"] == "cap"]
    for index, name in enumerate(cap_members):
        parents = [positions[edge["source"]]["y"] for edge in edges
                   if edge["target"] == name and edge["source"] in positions]
        y = max(parents, default=40) + WF_ROW_GAP / 2
        if index and y < positions[cap_members[index - 1]]["y"] + WF_ROW_GAP:
            y = positions[cap_members[index - 1]]["y"] + WF_ROW_GAP
        positions[name]["y"] = y
    return positions


def _workflow_routes(nodes: list[dict], edges: list[dict]) -> None:
    """Orthogonal `points` per edge, from node columns/rows and the table's channel and badge.

    Self edges loop above the node; the next row of the same column is a straight drop. Other edges
    of the main column run in right-hand lanes ("left-gap": left of main), plan-to-main edges in the
    gap between them, plan-internal ones left of plan. An edge down into a column further right
    leaves from the bottom and turns once.
    """
    by_name = {node["name"]: node for node in nodes}
    main_x = next((n["x"] for n in nodes if n["column"] == "main"), 0)
    columns: dict[str, list[str]] = {}
    for node in sorted(nodes, key=lambda n: n["y"]):
        columns.setdefault(node["column"], []).append(node["name"])
    half_w, half_h = WF_NODE_WIDTH / 2, WF_NODE_HEIGHT / 2
    lanes: dict[str, list[dict]] = {"right": [], "gap": [], "outer": []}
    ports: dict[tuple, list] = {}
    for edge in edges:
        a, b = by_name[edge["source"]], by_name[edge["target"]]
        x, y = a["x"], a["y"]
        column = columns[a["column"]]
        if a is b:
            top = y - half_h
            edge["points"] = [[x + 24, top], [x + 24, top - 14], [x + 56, top - 14], [x + 56, top]]
        elif a["column"] == b["column"] and column.index(b["name"]) == column.index(a["name"]) + 1:
            edge["points"] = [[x, y + half_h], [x, b["y"] - half_h]]
        elif x >= main_x and b["x"] > x and b["y"] > y:
            # Down out of the bottom, then right into the side column: nothing else runs there.
            drop = x + half_w - 24
            edge["points"] = [[drop, y + half_h], [drop, b["y"]], [b["x"] - half_w, b["y"]]]
        else:
            if min(x, b["x"]) >= main_x:
                group = "gap" if a["column"] == b["column"] and edge["channel"] == "left-gap" else "right"
            elif max(x, b["x"]) < main_x:
                group = "outer"
            else:
                group = "gap"
            lanes[group].append(edge)

    def span(edge: dict) -> tuple:
        return tuple(sorted((by_name[edge["source"]]["y"], by_name[edge["target"]]["y"])))

    right_edge = max((n["x"] for n in nodes), default=0) + half_w
    main_left = main_x - half_w
    outer_left = min((n["x"] for n in nodes), default=0) - half_w
    for group, members in lanes.items():
        # Short spans sit closest to their nodes; gap edges that stay in main sit next to main.
        members.sort(key=lambda e: (bool(e["badge"]),
                                    by_name[e["source"]]["column"] != by_name[e["target"]]["column"],
                                    span(e)[1] - span(e)[0], span(e)))
        packed: list[list[tuple]] = []
        offsets: list[float] = []
        offset = 0.0
        for edge in members:
            low, high = span(edge)
            # Disjoint spans share a lane; a labelled edge keeps its own and reserves room for the text.
            index = None if edge["badge"] else next(
                (i for i, used in enumerate(packed)
                 if all(low > h + WF_NODE_HEIGHT or high < l - WF_NODE_HEIGHT for l, h in used)), None)
            if index is None:
                index = len(packed)
                packed.append([])
                offsets.append(offset)
                offset += WF_EDGE_LANE_GAP + (len(edge["badge"]) * WF_LABEL_CHAR + 8 if edge["badge"] else 0)
            packed[index].append((low, high))
            edge["lane"] = index
            distance = WF_LANE_MARGIN + offsets[index]
            lane_x = (right_edge + distance if group == "right"
                      else (main_left if group == "gap" else outer_left) - distance)
            edge["_x"] = lane_x
            for end, (own, other) in enumerate(((edge["source"], edge["target"]),
                                                (edge["target"], edge["source"]))):
                node = by_name[own]
                side = 1 if lane_x > node["x"] else -1
                ports.setdefault((own, side), []).append(
                    (by_name[other]["y"], abs(lane_x - node["x"]), edge, end))

    ends: dict[tuple, list] = {}
    for (name, side), members in ports.items():
        node = by_name[name]
        # Edges leaving upward take the top ports (inner lane first), downward ones the bottom
        # (inner lane last), so the stubs of one node side never cross each other.
        members.sort(key=lambda m: (0, m[1]) if m[0] < node["y"] else (1, -m[1]))
        step = (WF_NODE_HEIGHT - 12) / max(1, len(members) - 1)
        for index, (_other, _distance, edge, end) in enumerate(members):
            offset = 0 if len(members) == 1 else index * step - half_h + 6
            ends[(id(edge), end)] = [node["x"] + side * half_w, node["y"] + offset]
    for edge in edges:
        if "_x" in edge:
            lane_x = edge.pop("_x")
            start, end = ends[(id(edge), 0)], ends[(id(edge), 1)]
            edge["points"] = [start, [lane_x, start[1]], [lane_x, end[1]], end]


def _workflow_labels(edges: list[dict]) -> None:
    """Put each badge right of its edge's longest vertical run, at the clear height nearest its middle."""
    flat = [(p[1], min(p[0], q[0]), max(p[0], q[0])) for e in edges
            for p, q in zip(e["points"], e["points"][1:]) if p[1] == q[1]]
    for edge in edges:
        if not edge["badge"]:
            continue
        runs = [(p, q) for p, q in zip(edge["points"], edge["points"][1:]) if p[0] == q[0]]
        p, q = max(runs, key=lambda run: abs(run[0][1] - run[1][1]))
        x, (low, high) = p[0] + 6, sorted((p[1], q[1]))
        width = len(edge["badge"]) * WF_LABEL_CHAR
        middle = (low + high) / 2
        blocked = [y for y, left, right in flat if left < x + width and right > x]
        choices = sorted(range(int(low) + 10, int(high) - 9, 2), key=lambda y: abs(y - middle))
        y = next((y for y in choices if all(abs(y - other) > WF_LABEL_HEIGHT / 2 + 2 for other in blocked)),
                 middle)
        edge["label_box"] = [x, y - WF_LABEL_HEIGHT / 2, width, WF_LABEL_HEIGHT]


def _workflow() -> dict:
    """The table's split nodes and edges with computed positions and routes."""
    workflow_data = _review_workflow_data()
    nodes = [dict(node) for node in workflow_data["display_nodes"]]
    edges = [dict(edge) for edge in workflow_data["display_edges"]]
    positions = _workflow_layout(nodes, edges)
    for node in nodes:
        node.update(positions[node["name"]])
    _workflow_routes(nodes, edges)
    _workflow_labels(edges)
    xs = [p[0] for e in edges for p in e["points"]]
    xs += [n["x"] + side * WF_NODE_WIDTH / 2 for n in nodes for side in (-1, 1)]
    xs += [e["label_box"][0] + e["label_box"][2] for e in edges if "label_box" in e]
    ys = [p[1] for e in edges for p in e["points"]]
    ys += [n["y"] + side * WF_NODE_HEIGHT / 2 for n in nodes for side in (-1, 1)]
    left, top = min(xs, default=0) - 16, min(ys, default=0) - 12
    return {"situations": nodes, "edges": edges, "nodeWidth": WF_NODE_WIDTH,
            "nodeHeight": WF_NODE_HEIGHT,
            "viewBox": f"{left} {top} {max(xs, default=0) + 16 - left} {max(ys, default=0) + 12 - top}"}


def _phase_node(phase: str | None) -> str:
    return next((node["name"] for node in _review_workflow_data()["display_nodes"]
                 if phase in node["phases"]), "ro-initial")


def _graph_node(state: str | None, groups: list[dict]) -> str | None:
    """Graph node of one Ticket; an open round is placed by its table phase metadata."""
    if state != "round-open":
        return state
    rounds = [row for group in groups for row in group["rounds"]]
    latest = next((row for row in reversed(rounds) if not row["closed"]), rounds[-1] if rounds else {})
    return _phase_node(latest.get("phase"))


def build_board(status: dict) -> dict:
    extra = status.get("view_extra") or {}
    items = (status.get("tickets") or {}).get("items") or []
    ids = [item["id"] for item in items]
    groups = _groups(status)
    final_groups = [g for g in groups if g["final"] and not g.get("topic")]
    topic_groups = [g for g in groups if g.get("topic")]
    agents = (status.get("agents") or {}).get("items") or []

    tickets = []
    for item in items:
        ticket = item["id"]
        own = [g for g in groups if not g["final"] and not g.get("topic") and ticket in g["tickets"]]
        current = _current(own)
        mine = [a for a in agents
                if a.get("subject") == f"ticket:{ticket}"
                or ticket in (a["scope"] if isinstance(a.get("scope"), list) else [a.get("scope")])]
        in_flight = {a["mode"] for a in mine
                     if a.get("returned") is False and a.get("status") == "active" and a.get("mode")}
        returned = (any(a.get("returned") and a.get("mode") in ("implement", "fix") for a in mine)
                    or any(r.get("subject") == f"ticket:{ticket}" for r in status.get("pending_returns") or []))
        review = next((g.get("review") for g in reversed(own) if g.get("review")), None)
        if review:
            review = {**review, "node": _graph_node(review.get("state"), own)}
        # Ticket terminal states outrank the review situation (e.g. converged ledger but already SATISFIED).
        capsule = None if item.get("state") in ("SATISFIED", "RETIRED") else _situation_status((review or {}).get("state"))
        if capsule == "未开始":  # plan-pass/no-group say nothing about development; let dispatch facts decide
            capsule = ticket_status(item.get("state"), in_flight, False, False, returned)
        if capsule is None:
            capsule = ticket_status(item.get("state"), in_flight, current["open"], current["unresolved"],
                                    returned or bool(own))
        note = ""
        if not own:
            note = ("实施代理在途" if "implement" in in_flight else
                    "实施已返回，尚无正式审阅" if returned else "无正式审阅")
        if item.get("state") in ("SATISFIED", "RETIRED"):
            waiting = f"{capsule}，没有待办"
        elif "fix" in in_flight:
            waiting = "修复代理在途"
        else:
            waiting = note or ("审阅轮次进行中" if current["open"] else "没有可推断的下一步")
        headline, progress = _progress(own, review, capsule, waiting)
        bounced = [{**f, "group": g["id"]} for g in final_groups for f in g["findings"]
                   if ticket in f["tickets"] and f["status"] != "downgraded"]
        tickets.append({
            "id": ticket, "title": (extra.get("titles") or {}).get(ticket, ""), "state": item.get("state"),
            "status": capsule, "note": note, "bounced": bounced, "groups": own, "review": review,
            "topicFindings": [{**f, "topic": g["topic"], "group": g["id"]} for g in topic_groups
                              for f in g["findings"] if ticket in f["tickets"] and f["status"] != "downgraded"],
            "headline": headline, "progress": progress, "history": _history(status, own),
            "deps": [d for d in item.get("edges") or [] if d.get("on") in ids],
            **{k: current[k] for k in ("tracks", "openFindings", "groupNo", "round")}})
    _layout(tickets)

    stages = {s.get("id"): s for s in status.get("pipeline") or []}
    current = _current(final_groups)
    review = stages.get("final-review") or {}
    if review.get("status") == "done":
        final_status = "已通过"
    elif not final_groups:
        final_status = "未开始"
    else:
        final_status = "修复中" if current["unresolved"] and not current["open"] else "审阅中"
    final_rounds = []
    for group in final_groups:
        for row in group["rounds"]:
            findings = [f for f in group["findings"] if f["round"] == row["n"]]
            returned = sorted({t for f in findings if f["status"] != "downgraded" for t in f["tickets"]},
                              key=_natural)
            final_rounds.append({**row, "group": group["id"], "findings": findings, "returned": returned})
    final = {"status": final_status, "reason": review.get("reason") or "", "tracks": current["tracks"],
             "round": current["round"], "rounds": final_rounds}

    topics = []
    for key in dict.fromkeys(g["order"][1] for g in topic_groups):
        owned = [g for g in topic_groups if g["order"][1] == key]
        current_topic = _current(owned)
        topics.append({"topic": owned[-1]["topic"], "tickets": owned[-1]["tickets"],
                       "tracks": current_topic["tracks"], "openFindings": current_topic["openFindings"],
                       "state": (owned[-1].get("review") or {}).get("state"),
                       "findings": [f for g in owned for f in g["findings"]]})

    journeys = _journeys(extra.get("journey_steps") or [])
    latest = [{c["kind"] for c in j["runs"][-1]["cells"]} for j in journeys]
    journey_status = ("未开始" if not latest else "有失败" if any("fail" in kinds for kinds in latest)
                      else "走查中" if any("none" in kinds for kinds in latest) else "已走通")
    gate = stages.get("gate") or {}
    counts = [[name, sum(t["status"] == name for t in tickets)]
              for name in ("已通过", "待关闭", "审阅中", "修复中", "开发中", "未开始", "阻塞", "已退役")]
    path = status.get("packagePath") or status.get("package") or ""
    registered = {_key((b.get("rounds_summary") or {}).get("path")) for b in status.get("batches") or []
                  if (b.get("rounds_summary") or {}).get("path")}
    unregistered = [f"未登记批次的审阅记录：{Path(ledger['path']).name}"
                    for ledger in extra.get("ledgers") or [] if _key(ledger["path"]) not in registered]
    return {
        "package": path, "name": re.split(r"[\\/]", path.rstrip("\\/"))[-1],
        "counts": [row for row in counts if row[1] or row[0] not in ("阻塞", "已退役")],
        "summary": _summary_line(tickets, final), "nextStep": status.get("next_step") or {},
        "warnings": list(status.get("warnings") or []) + list(extra.get("warnings") or []) + unregistered,
        "tickets": tickets, "topics": topics, "final": final, "journeys": journeys, "journeyStatus": journey_status,
        "gate": {"status": gate.get("status") or "pending", "reason": gate.get("reason") or ""},
        "workflow": _workflow(),
        "names": {"track": TRACK_NAMES, "phase": PHASE_NAMES, "finding": FINDING_NAMES},
        "currentSituation": next((t["review"]["node"] for t in reversed(tickets) if t.get("review")), None),
    }


def render_html(status: dict) -> str:
    # "<" is escaped so no data can close the script element.
    data = json.dumps(build_board(status), ensure_ascii=False).replace("<", "\\u003c")
    return TEMPLATE.replace("__BOARD_DATA__", data)


def _load(package, status_file) -> tuple[dict, Path, str]:
    if status_file:
        source = Path(status_file)
        status = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(status, dict) or not isinstance(status.get("stages", status.get("pipeline")), list):
            raise ValueError(f"不是 status JSON：{source}")
        name = source.stem
    else:
        source = Path(package).expanduser().absolute()
        status = engine.status_view(source)
        status["view_extra"] = collect_extra(source)
        name = source.name
    return status, source, name


def write_view(package: str | Path | None = None, status_file: str | Path | None = None,
               out: str | Path | None = None) -> Path:
    status, source, name = _load(package, status_file)
    if out:
        target = Path(out).expanduser().absolute()
    else:
        digest = hashlib.sha256(str(source.absolute()).encode("utf-8")).hexdigest()[:8]
        target = Path(tempfile.gettempdir()) / "dev-loop-view" / f"{name}-{digest}.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(status), encoding="utf-8")
    return target


# Served pages re-read the package on every request; the bar reloads every 5 minutes or on click.
REFRESH_BAR = (Path(__file__).with_name("view_assets") / "refresh_bar.html").read_text(encoding="utf-8")


def serve(package: str | Path | None, status_file: str | Path | None,
          port: int) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.split("?")[0] not in ("/", "/index.html"):
                self.send_error(404)
                return
            try:
                page = render_html(_load(package, status_file)[0]).replace("</body>", REFRESH_BAR + "</body>")
                code = 200
            except Exception as error:  # keep serving; show why this refresh failed
                page, code = f"<pre>生成失败：{html.escape(str(error))}</pre>", 500
            body = page.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"dev-loop 看板：http://127.0.0.1:{port}/", flush=True)
    server.serve_forever()


TEMPLATE = (Path(__file__).with_name("view_assets") / "board.html").read_text(encoding="utf-8")
