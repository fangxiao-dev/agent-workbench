"""Static HTML board for a package: status_view plus review ledgers and journey evidence, read only."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path

from . import engine, facts

FINDING_FIELDS = ("id", "round", "severity", "status", "summary", "class", "track")
SUMMARY_ORDER = ("审阅中", "修复中", "方案已通过", "待新组确认", "开发中", "阻塞")
# Board capsules and graph metadata are declared in review_rounds.STATE_TABLE.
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
            done = ledger.get("triageDone")
            result.append({"path": str(path), **rows,
                           "triageDone": done if isinstance(done, list) else []})
        except (OSError, ValueError, KeyError, TypeError) as error:
            warnings.append(f"轮次文件无法读取：{path}（{error}）")
    return result


def collect_extra(package: str | Path) -> dict:
    """What status_view does not carry: Ticket titles, round history, journey-step evidence."""
    root = Path(package).expanduser().absolute()
    state = facts.read_package_state(root)[0] or {}
    extra = {"titles": {}, "ledgers": [], "journey_steps": [], "warnings": []}
    attempt = (state.get("attempt") or {}).get("id")
    if isinstance(attempt, str) and attempt != ".." and Path(attempt).name == attempt:
        try:
            documents = facts._package_engine_module()._ticket_documents(root, attempt, [])
            for document in documents:
                heading = re.search(r"^#\s+(.+)$", document["text"], re.MULTILINE)
                if heading:
                    # The board already prints the id, so drop a leading "T01 —" / "01 —".
                    names = "|".join(map(re.escape, (document["id"], document["id"].lstrip("T"))))
                    extra["titles"][document["id"]] = re.sub(rf"^(?:{names})\s*[—–:：·-]+\s*", "",
                                                             heading.group(1).strip())
        except Exception as error:  # titles are decoration; the board still renders
            extra["warnings"].append(f"Ticket 标题无法读取：{error}")
        dependency_error = facts.read_ticket_dependencies(root, state)[1]
        if dependency_error:
            extra["warnings"].append(dependency_error)
        reviews = root / "execution" / attempt / "reviews"
        paths = sorted(reviews.glob("*.rounds.json"))
        review_dirs = [reviews]
        try:
            external = facts._review_rounds_module(root).package_review_directory(root)[2]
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
                home = facts._review_rounds_module(root).review_home()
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
            "path": row["path"], "findings": [], "known_findings": False, "partial": True,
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
                "final": False, "rounds": [], "findings": [], "review": review,
                "known_findings": ledger.get("known_findings", True)})
            group["final"] = group["final"] or row.get("phase") == "terminal-final"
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


def _group_complete(group: dict) -> bool:
    """Every finding verified or downgraded and the latest round raised no new design finding."""
    if not group.get("known_findings", True):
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
WF_COLUMN_CENTERS = {"plan": 130, "main": 500, "cap": 760}
WF_NODE_WIDTH, WF_NODE_HEIGHT, WF_ROW_GAP = 144, 40, 76
WF_EDGE_LANE_GAP = 18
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


def _workflow() -> dict:
    """The table's split nodes and edges with computed column/topology positions."""
    workflow_data = _review_workflow_data()
    nodes = [dict(node) for node in workflow_data["display_nodes"]]
    edges = [dict(edge) for edge in workflow_data["display_edges"]]
    positions = _workflow_layout(nodes, edges)
    for node in nodes:
        node.update(positions[node["name"]])
    lanes: dict[str, int] = {}
    lane_group = {"outer-right": "right", "return-right": "right", "return-left": "left",
                  "inner-left": "inner", "inner-right": "inner-right",
                  "return-inner": "inner", "left-gap": "gap"}
    for edge in edges:
        group = lane_group.get(edge["channel"])
        if group:
            edge["lane"] = lanes.get(group, 0)
            lanes[group] = edge["lane"] + 1
    min_x = min((node["x"] for node in nodes), default=500)
    max_x = max((node["x"] for node in nodes), default=500)
    max_y = max((node["y"] for node in nodes), default=40)
    left = min(0, min_x - WF_NODE_WIDTH / 2 - 24
               - max(0, lanes.get("left", 0) - 1) * WF_EDGE_LANE_GAP - 16)
    right = max_x + WF_NODE_WIDTH / 2 + 96 + lanes.get("right", 0) * WF_EDGE_LANE_GAP
    bottom = max_y + WF_NODE_HEIGHT / 2 + 40
    return {"situations": nodes, "edges": edges, "nodeWidth": WF_NODE_WIDTH,
            "nodeHeight": WF_NODE_HEIGHT, "laneGap": WF_EDGE_LANE_GAP,
            "viewBox": f"{left} -16 {max(1000, right - left + 24)} {bottom + 16}"}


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
    final_groups = [g for g in groups if g["final"]]
    agents = (status.get("agents") or {}).get("items") or []

    tickets = []
    for item in items:
        ticket = item["id"]
        own = [g for g in groups if not g["final"] and ticket in g["tickets"]]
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
        capsule = _situation_status((review or {}).get("state"))
        if capsule is None:
            capsule = ticket_status(item.get("state"), in_flight, current["open"], current["unresolved"],
                                    returned or bool(own))
        note = ""
        if not own:
            note = ("实施代理在途" if "implement" in in_flight else
                    "实施已返回，尚无正式审阅" if returned else "无正式审阅")
        bounced = [{**f, "group": g["id"]} for g in final_groups for f in g["findings"]
                   if ticket in f["tickets"] and f["status"] != "downgraded"]
        tickets.append({
            "id": ticket, "title": (extra.get("titles") or {}).get(ticket, ""), "state": item.get("state"),
            "status": capsule, "note": note, "bounced": bounced, "groups": own, "review": review,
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

    journeys = _journeys(extra.get("journey_steps") or [])
    latest = [{c["kind"] for c in j["runs"][-1]["cells"]} for j in journeys]
    journey_status = ("未开始" if not latest else "有失败" if any("fail" in kinds for kinds in latest)
                      else "走查中" if any("none" in kinds for kinds in latest) else "已走通")
    gate = stages.get("gate") or {}
    counts = [[name, sum(t["status"] == name for t in tickets)]
              for name in ("已通过", "方案已通过", "待新组确认", "审阅中", "修复中", "开发中", "未开始", "阻塞", "已退役")]
    path = status.get("package") or ""
    registered = {_key((b.get("rounds_summary") or {}).get("path")) for b in status.get("batches") or []
                  if (b.get("rounds_summary") or {}).get("path")}
    unregistered = [f"未登记批次的审阅记录：{Path(ledger['path']).name}"
                    for ledger in extra.get("ledgers") or [] if _key(ledger["path"]) not in registered]
    return {
        "package": path, "name": re.split(r"[\\/]", path.rstrip("\\/"))[-1],
        "counts": [row for row in counts if row[1] or row[0] not in ("阻塞", "已退役")],
        "summary": _summary_line(tickets, final), "nextStep": status.get("next_step") or {},
        "warnings": list(status.get("warnings") or []) + list(extra.get("warnings") or []) + unregistered,
        "tickets": tickets, "final": final, "journeys": journeys, "journeyStatus": journey_status,
        "gate": {"status": gate.get("status") or "pending", "reason": gate.get("reason") or ""},
        "workflow": _workflow(),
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
        if not isinstance(status, dict) or not isinstance(status.get("pipeline"), list):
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
REFRESH_BAR = """<div style="position:fixed;right:20px;bottom:20px;z-index:20;display:flex;gap:10px;align-items:center;background:#0f172a;color:#fff;border-radius:999px;padding:8px 16px;font-size:13px;box-shadow:0 6px 20px #0f172a40">
<span id="dlv-at"></span><button onclick="location.reload()" style="border:0;border-radius:999px;padding:4px 12px;cursor:pointer">刷新</button></div>
<script>document.getElementById("dlv-at").textContent="生成于 "+new Date().toLocaleTimeString()+" · 每 5 分钟自动刷新";setTimeout(()=>location.reload(),300000)</script>
"""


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


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>dev-loop 看板</title>
<style>
:root{--ok:#10b981;--bad:#ef4444;--run:#f59e0b;--dev:#3b82f6;--idle:#cbd5e1;--ink:#0f172a;--mute:#64748b;--line:#e2e8f0}
*{box-sizing:border-box}
body{margin:0;font:14px/1.5 "Inter",system-ui,"Microsoft YaHei",sans-serif;color:var(--ink);background:radial-gradient(1200px 600px at 10% -10%,#eef2ff 0,transparent 60%),radial-gradient(900px 500px at 100% 0,#ecfeff 0,transparent 55%),#f8fafc;min-height:100vh}
header{display:flex;align-items:flex-end;justify-content:space-between;padding:36px 56px 8px;gap:24px;flex-wrap:wrap}
.eyebrow{font-size:12px;letter-spacing:.12em;color:var(--mute);text-transform:uppercase}
h1{margin:4px 0 0;font-size:26px;font-weight:700;overflow-wrap:anywhere}
.stats{display:flex;gap:12px;flex-wrap:wrap}
.stat{background:#fff;border:1px solid var(--line);border-radius:14px;padding:10px 16px;min-width:92px;box-shadow:0 1px 2px #0f172a0a}
.stat b{display:block;font-size:22px}.stat span{font-size:12px;color:var(--mute)}
.next{margin:14px 56px 0;display:inline-block;max-width:calc(100% - 112px);overflow:hidden;white-space:nowrap;text-overflow:ellipsis;background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;border-radius:999px;padding:6px 14px;font-size:13px}
.next b{margin-right:10px}
.legend{display:flex;gap:18px;padding:18px 56px 0;color:var(--mute);font-size:12px;flex-wrap:wrap}
.legend i{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px}
.legend .ln{display:inline-block;width:22px;border-top:2px solid #94a3b8;vertical-align:middle;margin-right:6px}
.legend .ln.d{border-top-style:dashed}
.warn{margin:10px 56px 0;color:var(--mute);font-size:12px;overflow-wrap:anywhere}
#wrap{overflow-x:auto;padding:12px 40px 60px}
svg{display:block;margin:0 auto}
.card{transition:opacity .15s;outline:none}
.card[role=button]{cursor:pointer}
.card .box{transition:filter .15s}
.card[role=button]:hover .box,.card:focus-visible .box{filter:drop-shadow(0 10px 18px #0f172a22)}
.card:focus-visible .box{stroke:var(--ink);stroke-width:2.5}
.dim .card[data-id]:not(.hl),.dim .edge:not(.hl){opacity:.18}
.edge{transition:opacity .15s}
.edge.acc{opacity:0}.dim .edge.acc.hl{opacity:1}
.drawer{position:fixed;inset:0 0 0 auto;width:min(440px,100%);background:#fff;transform:translateX(105%);transition:.25s cubic-bezier(.2,.8,.2,1);overflow:auto;padding:28px;z-index:9}
.drawer.on{transform:none;box-shadow:-20px 0 40px #0f172a1f}
.drawer h2{margin:0;padding-right:64px;font-size:20px}.drawer h3{font-size:12px;letter-spacing:.08em;color:var(--mute);text-transform:uppercase;margin:24px 0 10px}
.close{position:absolute;right:20px;top:20px;border:1px solid var(--line);background:#fff;border-radius:10px;padding:4px 10px;cursor:pointer}
.tag{display:inline-block;border-radius:999px;padding:2px 10px;font-size:12px;font-weight:600;margin-right:4px}
.round{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin-bottom:8px}
.round summary{cursor:pointer}
.t{display:flex;gap:12px;flex-wrap:wrap;margin-top:6px}
.dep{display:inline-block;border:1px solid var(--line);border-radius:8px;padding:2px 8px;margin:0 6px 6px 0;font-size:12px;background:#fff}
button.dep{cursor:pointer}
.finding{display:flex;gap:6px;margin-top:4px;font-size:12px}.finding .s{flex:1;overflow-wrap:anywhere}.finding.closed{opacity:.6}
.grid{display:grid;gap:3px;margin-top:4px}.grid div{min-height:22px;border-radius:4px;font-size:11px;text-align:center;line-height:22px;white-space:nowrap;overflow:hidden}
.hint{color:var(--mute);font-size:12px}
.wf{width:min(1080px,96vw);max-height:94vh;border:1px solid var(--line);border-radius:18px;padding:20px 24px;color:var(--ink);box-shadow:0 24px 60px #0f172a33}
.wf::backdrop{background:#0f172a59}
.wf h2{margin:0;font-size:20px}.wf p{margin:2px 0 0}
.wf svg{width:100%;height:auto;max-height:calc(94vh - 252px);margin-top:8px}
.wf-info{height:138px;overflow:auto;border:1px solid var(--line);border-radius:12px;background:#f8fafc;padding:8px 12px;font-size:12px;margin-top:8px}
.wf-n,.wf-e{cursor:pointer;outline:none}
.wf-n rect{filter:drop-shadow(0 1px 3px #0f172a14)}
.wf-n:hover rect,.wf-n:focus-visible rect{stroke:var(--ink);stroke-width:2.5}
.wf-e .line{fill:none;stroke:#cbd5e1;stroke-width:1.5;marker-end:url(#wm)}
.wf-e.main .line{stroke:#64748b;stroke-width:2.5}
.wf-e .hit{fill:none;stroke:transparent;stroke-width:12}
.wf-e.hl .line{stroke:#7c3aed;stroke-width:2;marker-end:url(#wmh)}
.wf-e.on .line,.wf-e:hover .line,.wf-e:focus-visible .line{stroke:var(--ink);stroke-width:3;marker-end:url(#wmo)}
.cmd{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:8px}
.cmd code{font-family:ui-monospace,Consolas,monospace;background:#f1f5f9;border-radius:8px;padding:5px 10px;font-size:12px;overflow-wrap:anywhere}
.chip{font:12px ui-monospace,Consolas,monospace;color:var(--ink);border:1px solid var(--line);border-radius:999px;background:#fff;padding:3px 10px;cursor:pointer;max-width:100%;overflow-wrap:anywhere;text-align:left}
.chip:hover{border-color:#94a3b8;background:#f8fafc}
</style>
</head>
<body>
<header>
 <div><div class="eyebrow">Impl-Package · Pipeline</div><h1 id="title"></h1></div>
 <div class="stats" id="stats"></div>
</header>
<div class="next" id="next"></div>
<div class="legend">
 <span><i style="background:var(--ok)"></i>已通过</span><span><i style="background:var(--run)"></i>审阅中</span><span><i style="background:var(--bad)"></i>修复中</span><span><i style="background:var(--dev)"></i>开发中</span><span><i style="background:var(--idle)"></i>未开始</span>
 <span><b class="ln"></b>实现依赖</span><span><b class="ln d"></b>验收依赖（悬停时显示）</span><span>卡片上的小标签 = 当前审阅组各轨道</span>
 <button id="wf-btn" style="border:1px solid var(--line);background:#fff;border-radius:999px;padding:2px 12px;cursor:pointer;color:var(--ink)">审阅流程</button>
</div>
<div id="warnings"></div>
<div id="wrap"><svg id="g"></svg></div>
<aside class="drawer" id="dr" role="dialog" aria-label="详情" inert></aside>
<dialog class="wf" id="wf" aria-label="正式审阅流程"></dialog>
<script type="application/json" id="board-data">__BOARD_DATA__</script>
<script>
const B=JSON.parse(document.getElementById('board-data').textContent);
const $=id=>document.getElementById(id);
function h(tag,attrs,...kids){const e=document.createElement(tag);for(const k in attrs||{}){if(k==='onclick')e.onclick=attrs[k];else e.setAttribute(k,attrs[k])}e.append(...kids.flat(Infinity).filter(x=>x!==null&&x!==undefined&&x!==false));return e}
const hint=s=>h('span',{class:'hint'},s);
const IDLE='#cbd5e1';
const COL={'已通过':'#10b981','已走通':'#10b981','方案已通过':'#10b981','待新组确认':'#f59e0b','修复中':'#ef4444','有失败':'#ef4444','阻塞':'#ef4444','审阅中':'#f59e0b','开发中':'#3b82f6','走查中':'#3b82f6','未开始':IDLE,'已退役':IDLE};
const WF=Object.fromEntries(((B.workflow||{}).situations||[]).map(s=>[s.name,s.label]));
const TINT={'#10b981':'#ecfdf5','#ef4444':'#fef2f2','#f59e0b':'#fffbeb','#3b82f6':'#eff6ff'};
const VERDICT={PASS:'#10b981',FAIL:'#ef4444',UNCERTAIN:'#ef4444',INCOMPLETE:'#ef4444','进行中':'#f59e0b','未返回':'#94a3b8'};
const TRACK={A:'代码',C:'合同',S:'安全',Safety:'安全'};
const trackName=t=>{const s=t.replace(/^Track\s+/i,'');return TRACK[s]||s};
const PHASE={initial:'首轮全量','finding-closure':'只核实关闭','terminal-final':'终审'};
const FSTATUS={open:'待修',fixed:'已修待核',verified:'已核实',downgraded:'已降级'};
const SEV={P0:'#b91c1c',P1:'#c2410c'};

$('title').textContent=B.name||'实施包';$('title').title=B.package;
$('stats').append(...B.counts.map(([n,v])=>h('div',{class:'stat'},h('b',{style:'color:'+(COL[n]===IDLE?'#94a3b8':COL[n])},String(v)),h('span',null,n))));
const step=B.nextStep.command?'下一步：'+B.nextStep.command:'';
$('next').append(h('b',null,'当前'),[B.summary,step].filter(Boolean).join(' · '));
$('next').title=[B.summary,step,B.nextStep.reason].filter(Boolean).join('\n');
if(B.warnings.length)$('warnings').append(h('details',{class:'warn'},h('summary',null,'数据告警 '+B.warnings.length+' 条'),B.warnings.map(w=>h('div',null,w))));
$('wf-btn').onclick=()=>openWorkflow(B.currentSituation);

// graph
const NS='http://www.w3.org/2000/svg',svg=$('g');
function el(tag,attrs,parent=svg){const e=document.createElementNS(NS,tag);for(const k in attrs)e.setAttribute(k,attrs[k]);parent.appendChild(e);return e}
function tx(parent,x,y,s,attrs={}){const t=el('text',{x,y,...attrs},parent);t.textContent=s;return t}
function fit(t,width){const full=t.textContent;let n=full.length;while(n>0&&t.getComputedTextLength()>width)t.textContent=full.slice(0,--n)+'…'}
const T=B.tickets,byId=new Map(T.map(t=>[t.id,t]));
const CW=232,CH=96,GX=96,GY=36,X0=16,Y0=24,SW=176,SH=120,SG=64;
const nCols=Math.max(0,...T.map(t=>t.column+1)),graphW=nCols?nCols*(CW+GX)-GX:0;
const graphH=T.length?Math.max(...T.map(t=>t.row))*(CH+GY)+CH:40;
const chainW=3*SW+2*SG,W=Math.max(graphW,chainW)+X0*2,chainY=Y0+graphH+80,H=chainY+SH+24;
svg.setAttribute('width',W);svg.setAttribute('height',H);
const defs=el('defs',{}),marker=el('marker',{id:'m',viewBox:'0 0 10 10',refX:8,refY:5,markerWidth:6,markerHeight:6,orient:'auto'},defs);
el('path',{d:'M0,1L9,5L0,9z',fill:'#94a3b8'},marker);
const shadow=el('filter',{id:'sh',x:'-10%',y:'-10%',width:'120%',height:'140%'},defs);
el('feDropShadow',{dx:0,dy:2,stdDeviation:3,'flood-color':'#0f172a','flood-opacity':.08},shadow);
const pos=new Map(T.map(t=>[t.id,{x:(W-graphW)/2+t.column*(CW+GX),y:Y0+t.row*(CH+GY)}]));
const edges=el('g',{});
for(const t of T)for(const d of t.deps){
 const a=pos.get(d.on),b=pos.get(t.id),x1=a.x+CW,y1=a.y+CH/2,x2=b.x,y2=b.y+CH/2,m=(x2-x1)*.5,acc=d.kind!=='implementation';
 el('path',{d:`M${x1},${y1} C${x1+m},${y1} ${x2-m},${y2} ${x2-6},${y2}`,class:'edge'+(acc?' acc':''),'data-a':d.on,'data-b':t.id,fill:'none',stroke:acc?'#94a3b8':'#cbd5e1','stroke-width':acc?1.5:2,'stroke-dasharray':acc?'5 5':'','marker-end':'url(#m)'},edges);
}
// one collecting line under the graph leads into the terminal review
const chainX=(W-chainW)/2,finalX=chainX+SW/2;
if(T.length){
 const busY=Y0+graphH+28,left=Math.min((W-graphW)/2+CW/2,finalX),right=Math.max((W+graphW)/2-CW/2,finalX);
 el('path',{d:`M${left},${busY-10} Q${left},${busY} ${left+10},${busY} H${right-10} Q${right},${busY} ${right},${busY-10}`,fill:'none',stroke:'#cbd5e1','stroke-width':2});
 el('path',{d:`M${finalX},${busY} V${chainY-7}`,fill:'none',stroke:'#94a3b8','stroke-width':2,'marker-end':'url(#m)'});
}else tx(svg,W/2,Y0+24,'尚无 Ticket',{'text-anchor':'middle',fill:'#64748b'});

function clickable(g,label,open){g.setAttribute('tabindex','0');g.setAttribute('role','button');g.setAttribute('aria-label',label);
 g.addEventListener('click',()=>open(g));g.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open(g)}})}
function trackPills(g,tracks,x,y,room){const gap=Math.min(40,room/Math.max(1,tracks.length));
 tracks.forEach((t,j)=>{const cx=x+j*gap,w=gap-4,c=VERDICT[t.verdict]||'#94a3b8',p=el('g',{},g);
  el('title',{},p).textContent=t.track+'：'+t.verdict;
  el('rect',{x:cx,y,width:w,height:22,rx:11,fill:'#fff',stroke:c},p);
  fit(tx(p,cx+w/2,y+15,trackName(t.track),{'text-anchor':'middle','font-size':11,fill:c,'font-weight':600}),w-4)})}

const cards=new Map();
for(const t of T){const {x,y}=pos.get(t.id),c=COL[t.status]||IDLE,idle=c===IDLE,g=el('g',{class:'card','data-id':t.id});cards.set(t.id,g);
 el('title',{},g).textContent=t.id+' '+t.title+' · '+t.status;
 el('rect',{class:'box',x,y,width:CW,height:CH,rx:16,fill:TINT[c]||'#fff',stroke:idle?'#e2e8f0':c,'stroke-width':idle?1:1.5,filter:'url(#sh)'},g);
 el('rect',{x:x+14,y:y+16,width:4,height:CH-32,rx:2,fill:c},g);
 const id=tx(g,x+30,y+32,t.id,{'font-weight':700,'font-size':15});
 const meta=t.groupNo?tx(g,x+CW-14,y+32,`第${t.groupNo}组 · R${t.round}`,{'text-anchor':'end','font-size':11,fill:'#64748b'}):null;
 const titleX=x+38+id.getComputedTextLength();
 fit(tx(g,titleX,y+32,t.title,{'font-size':13,fill:'#334155'}),x+CW-14-titleX-(meta?meta.getComputedTextLength()+8:0));
 el('rect',{x:x+30,y:y+50,width:58,height:22,rx:11,fill:idle?'#f1f5f9':c},g);
 tx(g,x+59,y+65,t.status,{'text-anchor':'middle','font-size':12,fill:idle?'#64748b':'#fff','font-weight':600});
 trackPills(g,t.tracks,x+100,y+50,120);
 if(t.openFindings)tx(g,x+CW-14,y+87,`${t.openFindings} 个待修`,{'text-anchor':'end','font-size':11,fill:'#ef4444','font-weight':600});
 if(t.note)tx(g,x+30,y+87,t.note,{'font-size':11,fill:'#94a3b8'});
 clickable(g,`${t.id} ${t.title}，${t.status}`,from=>openTicket(t,from));
 g.addEventListener('mouseenter',()=>focusOn(t.id));g.addEventListener('mouseleave',unfocus);
 g.addEventListener('focus',()=>{if(g.matches(':focus-visible'))focusOn(t.id)});g.addEventListener('blur',unfocus);
}
function reach(start,next){const seen=new Set([start]),todo=[start];while(todo.length)for(const n of next(todo.pop()))if(!seen.has(n)){seen.add(n);todo.push(n)}return seen}
function focusOn(id){
 const up=reach(id,i=>byId.get(i).deps.map(d=>d.on)),down=reach(id,i=>T.filter(t=>t.deps.some(d=>d.on===i)).map(t=>t.id));
 svg.classList.add('dim');
 for(const [key,g] of cards)g.classList.toggle('hl',up.has(key)||down.has(key));
 for(const e of svg.querySelectorAll('.edge')){const {a,b}=e.dataset;e.classList.toggle('hl',(up.has(a)&&up.has(b))||(down.has(a)&&down.has(b)))}
}
function unfocus(){svg.classList.remove('dim')}

const GATE={done:['已通过','通过'],active:['审阅中','进行中'],pending:['未开始','未到'],blocked:['阻塞','阻塞'],attention:['审阅中','需核对']};
const gate=GATE[B.gate.status]||GATE.pending;
[['包级终审',B.final.status,B.final.status,openFinal,B.final.reason],['Journey 走查',B.journeyStatus,B.journeyStatus,openJourney,''],['Gate',gate[0],gate[1],null,B.gate.reason]]
.forEach(([name,status,label,open,reason],i)=>{const x=chainX+i*(SW+SG),c=COL[status]||IDLE,idle=c===IDLE,g=el('g',{class:'card station'});
 if(reason)el('title',{},g).textContent=reason;
 el('rect',{class:'box',x,y:chainY,width:SW,height:SH,rx:SH/2,fill:TINT[c]||'#fff',stroke:idle?'#e2e8f0':c,'stroke-width':idle?1:2,filter:'url(#sh)'},g);
 tx(g,x+SW/2,chainY+46,name,{'text-anchor':'middle','font-weight':700,'font-size':15});
 tx(g,x+SW/2,chainY+70,label,{'text-anchor':'middle','font-size':12,fill:idle?'#94a3b8':c});
 if(i===0&&B.final.tracks.length){const room=Math.min(120,B.final.tracks.length*40);trackPills(g,B.final.tracks,x+SW/2-room/2+2,chainY+80,room)}
 if(i<2)el('path',{d:`M${x+SW+6},${chainY+SH/2} H${x+SW+SG-6}`,stroke:'#94a3b8','stroke-width':2,'marker-end':'url(#m)'});
 if(open)clickable(g,name+'，'+label,open);
});

// drawer
const dr=$('dr');let opener=null;
function closeDrawer(){dr.classList.remove('on');dr.inert=true;if(opener)opener.focus({preventScroll:true})}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!dr.inert&&!$('wf').open)closeDrawer()});
function show(from,title,...body){
 if(from)opener=from;
 const close=h('button',{class:'close',onclick:closeDrawer},'关闭');
 dr.replaceChildren(close,h('h2',null,title),...body.flat(Infinity).filter(Boolean));
 dr.inert=false;dr.classList.add('on');dr.scrollTop=0;close.focus({preventScroll:true});unfocus();
}
const tag=(text,color,solid)=>h('span',{class:'tag',style:solid?`background:${color};color:#fff`:`background:${color}22;color:${color===IDLE?'#64748b':color}`},text);
const section=(title,items,emptyText)=>[h('h3',null,title),items.length?items:hint(emptyText)];
const verdicts=r=>h('div',{class:'t'},r.tracks.map(t=>{const v=t.verdict||(r.closed?'未返回':'进行中');return h('span',{title:t.report||'无报告'},trackName(t.track)+' ',tag(v,VERDICT[v]||'#94a3b8',true))}));
const finding=f=>h('div',{class:'finding'+(f.status==='open'?'':' closed')},h('b',{style:'color:'+(SEV[f.severity]||'#64748b')},f.severity||'—'),h('span',null,f.id),h('span',{class:'s'},f.summary||''),hint(FSTATUS[f.status]||f.status||''));
const count=g=>`${g.rounds.length} 轮 · finding ${g.findings.length}，待修 ${g.findings.filter(f=>f.status==='open').length}`;
function reviewBlock(r){
 if(!r)return [hint('无正式审阅')];
 return [
  h('div',{style:'margin-top:8px'},tag(WF[r.node]||r.state,'#7c3aed'),hint('state '+r.state+' · groupState '+(r.groupState||'—'))),
  r.next?h('div',{class:'cmd'},h('code',null,shortCmd(r.next)),copyButton(r.next,'复制完整命令')):h('div',{class:'cmd'},hint('没有唯一的下一步命令')),
  (r.alternatives&&r.alternatives.length)?h('div',{class:'cmd'},hint('其他可选（点击复制完整命令）'),r.alternatives.map(a=>copyButton(a,shortCmd(a)))):null,
  h('div',{style:'margin-top:8px'},h('button',{class:'dep',onclick:()=>openWorkflow(r.node)},'审阅流程'))
 ];
}
// display only: drop the interpreter, script path and --ledger; anything else is shown as is
const shortCmd=c=>c.replace(/^.*?review_rounds\.py"?\s+/,'').replace(/\s+--ledger\s+"[^"]*"$/,'');
function copyButton(full,label){const b=h('button',{class:'chip',title:full},label);
 const done=()=>{b.textContent='已复制';setTimeout(()=>{b.textContent=label},1500)};
 b.onclick=()=>(navigator.clipboard?navigator.clipboard.writeText(full):Promise.reject()).then(done,()=>prompt('自动复制失败，请手动复制',full));
 return b}
const WF_NODE={w:B.workflow.nodeWidth,h:B.workflow.nodeHeight},WFLANE=B.workflow.laneGap;
function workflowPath(edge,from,to,nodes){
 const {x:x1,y:y1}=from,{x:x2,y:y2}=to,route=edge.channel;
 const minX=Math.min(...nodes.map(n=>n.x-WF_NODE.w/2)),maxX=Math.max(...nodes.map(n=>n.x+WF_NODE.w/2));
 if(route==='loop')return `M${x1+20},${y1-20} C${x1+20},${y1-48} ${x1+66},${y1-48} ${x1+60},${y1-20}`;
 if(route==='outer-right'||route==='return-right'){
  const lane=maxX+24+(edge.lane||0)*WFLANE;
  return `M${x1+WF_NODE.w/2},${y1} C${lane},${y1} ${lane},${y2} ${x2+WF_NODE.w/2},${y2}`;
 }
 if(route==='return-left'){
  const lane=minX-24-(edge.lane||0)*WFLANE;
  return `M${x1-WF_NODE.w/2},${y1} C${lane},${y1} ${lane},${y2} ${x2-WF_NODE.w/2},${y2}`;
 }
 if(route==='inner-right'){
  const main=nodes.find(n=>n.column==='main')?.x??x1;
  const lane=main+140+(edge.lane||0)*WFLANE;
  return `M${x1+WF_NODE.w/2},${y1} C${lane},${y1} ${lane},${y2} ${x2+WF_NODE.w/2},${y2}`;
 }
 if(route==='return-inner'||route==='inner-left'||route==='left-gap'){
  const plan=nodes.find(n=>n.column==='plan')?.x??(minX+WF_NODE.w/2),main=nodes.find(n=>n.column==='main')?.x??x1;
  const lane=route==='left-gap'?(plan+main)/2-(edge.lane||0)*WFLANE:main-140-(edge.lane||0)*WFLANE;
  return `M${x1-WF_NODE.w/2},${y1} C${lane},${y1} ${lane},${y2} ${x2-WF_NODE.w/2},${y2}`;
 }
 if(Math.abs(x2-x1)<1)return `M${x1},${y1+WF_NODE.h/2} L${x2},${y2-WF_NODE.h/2}`;
 const sign=x2>x1?1:-1,half=Math.abs(x2-x1)*.5;
 return `M${x1+sign*WF_NODE.w/2},${y1} C${x1+sign*half},${y1} ${x2-sign*half},${y2} ${x2-sign*WF_NODE.w/2},${y2}`;
}
function workflowBadgePoint(edge,from,to,nodes){
 const route=edge.channel;
 if(route==='outer-right'||route==='return-right'){
  const maxX=Math.max(...nodes.map(n=>n.x+WF_NODE.w/2));
  return [maxX+12+(edge.lane||0)*WFLANE,(from.y+to.y)/2];
 }
 if(route==='return-left'){
  const minX=Math.min(...nodes.map(n=>n.x-WF_NODE.w/2));
  return [minX-12-(edge.lane||0)*WFLANE,(from.y+to.y)/2];
 }
 return [(from.x+to.x)/2,(from.y+to.y)/2];
}
function openWorkflow(current){
 const box=$('wf'),workflow=B.workflow||{},nodes=workflow.situations||[],edges=workflow.edges||[],byName=new Map(nodes.map(n=>[n.name,n]));
 const info=h('div',{class:'wf-info','aria-live':'polite'}),g=document.createElementNS(NS,'svg');
 g.setAttribute('viewBox',workflow.viewBox||'0 -16 1000 220');
 const defs=el('defs',{},g);
 for(const [id,fill] of [['wm','#94a3b8'],['wmh','#7c3aed'],['wmo','#0f172a']]){
  const m=el('marker',{id,viewBox:'0 0 10 10',refX:8,refY:5,markerWidth:9,markerHeight:9,markerUnits:'userSpaceOnUse',orient:'auto'},defs);el('path',{d:'M0,1L9,5L0,9z',fill},m)}
 const describe=s=>{const out=edges.filter(e=>e.source===s.name);return [h('b',null,s.label+(s.name===current?'（当前局面）':'')),hint(' 状态表第 '+s.row+' 行 · '+s.state),
  out.length?out.map(e=>h('div',null,e.label+' → '+(WF[e.target]||e.target))):h('div',null,'终点，无下一步命令')]};
 const now=nodes.find(s=>s.name===current);
 const fill=content=>info.replaceChildren(...content.flat());
 const rest=()=>fill(now?describe(now):[hint('悬停节点看下一步命令，悬停连线看触发命令。')]);
 const lines=el('g',{},g),edgeEls=[];
 function hover(target,name,content){
  const on=()=>{fill(content());edgeEls.forEach(([a,e])=>e.classList.toggle('on',a===name))};
  const off=()=>{rest();edgeEls.forEach(([,e])=>e.classList.remove('on'))};
  for(const [type,fn] of [['mouseenter',on],['focus',on],['mouseleave',off],['blur',off]])target.addEventListener(type,fn)}
 for(const edge of edges){const from=byName.get(edge.source),to=byName.get(edge.target);if(!from||!to)continue;
  const key=edge.source+'>'+edge.target,d=workflowPath(edge,from,to,nodes),main=edge.main;
  const e=el('g',{class:'wf-e'+(main?' main':'')+(edge.source===current?' hl':''),'data-edge':key,tabindex:0,role:'img','aria-label':`${WF[edge.source]||edge.source} → ${WF[edge.target]||edge.target}：${edge.label}`},lines);
  el('path',{class:'line',d},e);el('path',{class:'hit',d},e);
  hover(e,edge.source,()=>[h('b',null,(WF[edge.source]||edge.source)+' → '+(WF[edge.target]||edge.target)),h('div',null,'触发：'+edge.label)]);edgeEls.push([edge.source,e])}
 for(const s of nodes){const {x,y}=s,on=s.name===current,c=COL[s.status]||IDLE;
  const n=el('g',{class:'wf-n','data-node':s.name,tabindex:0,role:'img','aria-label':s.label+(on?'，当前局面':'')},g);
  el('rect',{x:x-WF_NODE.w/2,y:y-WF_NODE.h/2,width:WF_NODE.w,height:WF_NODE.h,rx:14,fill:on?'#7c3aed':TINT[c]||'#fff',stroke:on?'#5b21b6':c,'stroke-width':1.5},n);
  el('circle',{cx:x-WF_NODE.w/2+18,cy:y,r:4.5,fill:on?'#fff':c},n);
  tx(n,x+6,y+5,s.label,{'text-anchor':'middle','font-size':14,'font-weight':600,fill:on?'#fff':'#0f172a'});
  hover(n,s.name,()=>describe(s))}
 for(const edge of edges)if(edge.badge){const from=byName.get(edge.source),to=byName.get(edge.target);if(!from||!to)continue;
  const [x,y]=workflowBadgePoint(edge,from,to,nodes);
  tx(g,x,y,edge.badge,{'data-label':edge.source+'>'+edge.target,'font-size':13,'font-weight':600,fill:'#475569',stroke:'#fff','stroke-width':4,'paint-order':'stroke'})}
 const close=h('button',{class:'close',onclick:()=>box.close()},'关闭');
 box.replaceChildren(close,h('h2',null,'正式审阅流程'),h('p',{class:'hint'},'粗线为主路径；紫色为当前局面及其出边；节点颜色同看板状态。'),g,info);
 rest();unfocus();box.showModal();
}
function openTicket(t,from){
 show(from,t.id+' '+t.title,
  h('div',{style:'margin-top:8px'},tag(t.status,COL[t.status]||IDLE),hint('state '+(t.state||'—'))),
  h('h3',null,'审阅下一步'),...reviewBlock(t.review),
  section('依赖',t.deps.map(d=>h('span',{class:'dep'},d.on+' · '+({implementation:'实现',acceptance:'验收',release:'发布'}[d.kind]||d.kind))),'无'),
  section(`审阅组（${t.groups.length}）`,t.groups.slice().reverse().map((g,i)=>{const box=h('details',{class:'round'},
    h('summary',null,h('b',null,g.id||'—'),' ',hint(count(g))),
    g.rounds.map(r=>h('div',{style:'margin-top:8px'},h('b',null,'R'+r.n),' ',hint((PHASE[r.phase]||r.phase||'')+(r.closed?'':' · 未关闭')),verdicts(r))),
    h('div',{style:'margin-top:10px'},g.findings.length?g.findings.map(finding):hint('无 finding 记录')));box.open=i===0;return box}),'无正式审阅'),
  section('终审打回记录',t.bounced.map(f=>[h('div',{class:'hint'},`终审 ${f.group} · R${f.round}`),finding(f)]),'未被终审打回'));
}
function openFinal(from){
 show(from,'包级终审',h('div',{style:'margin-top:8px'},tag(B.final.status,COL[B.final.status]||IDLE),hint(B.final.reason)),
  section('轮次',B.final.rounds.slice().reverse().map(r=>h('div',{class:'round'},h('b',null,'R'+r.n),' ',hint(r.group+(r.closed?'':' · 未关闭')),verdicts(r),
   r.returned.length?h('div',{style:'margin-top:8px;color:#b91c1c'},'打回 ',r.returned.map(id=>h('button',{class:'dep',onclick:()=>openTicket(byId.get(id))},id))):null,
   r.findings.filter(f=>f.tickets.length).map(finding),
   r.findings.some(f=>!f.tickets.length)?[h('div',{class:'hint'},'未归属 · finding 未登记 --ticket'),r.findings.filter(f=>!f.tickets.length).map(finding)]:null)),'尚未开始'));
}
const CELL={pass:['#10b981','走通'],fail:['#ef4444','失败'],carried:['#93c5fd','沿用'],none:['#e2e8f0','未走']};
function openJourney(from){
 show(from,'Journey 走查',h('div',{style:'margin-top:8px'},tag(B.journeyStatus,COL[B.journeyStatus]||IDLE)),
  B.journeys.length?B.journeys.map(j=>[h('h3',null,j.id),hint('步骤：'+j.steps.join('、')),j.runs.map(run=>[
    h('div',{class:'hint',style:'margin-top:8px'},run.id+' · '+run.type),
    h('div',{class:'grid',style:`grid-template-columns:repeat(${run.cells.length},minmax(0,1fr))`},run.cells.map((c,i)=>{const [color,text]=CELL[c.kind];
     return h('div',{style:`background:${color};color:${c.kind==='pass'||c.kind==='fail'?'#fff':'#0f172a'}`,title:[j.steps[i],text,c.note].filter(Boolean).join(' · ')},text+(c.forwarded?' ↓':''))}))])])
  :h('p',{class:'hint'},'尚无走查记录'));
}
</script>
</body>
</html>
"""
