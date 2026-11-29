"""Static HTML board for a package: status_view plus raw ledger rows and journey evidence, read only."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from . import engine, facts


def ticket_status(state: str | None, in_flight: set[str], open_round: bool,
                  open_findings: bool, returned: bool) -> str:
    """Capsule for one Ticket; the first matching line wins."""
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


def _mentions(text: str, tickets: list[str]) -> list[str]:
    return [ticket for ticket in tickets
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(ticket)}(?![0-9])", text, re.IGNORECASE)]


def _summaries(status: dict) -> list[dict]:
    rows = list(status.get("review_rounds") or [])
    rows += [batch.get("rounds_summary") for batch in status.get("batches") or []]
    return [row for row in rows if isinstance(row, dict) and row.get("path")]


def collect_extra(package: str | Path, status: dict) -> dict:
    """What status_view does not carry: Ticket titles, round history, journey-step evidence."""
    root = Path(package).expanduser().absolute()
    state = facts.read_package_state(root)[0] or {}
    extra = {"titles": {}, "ledgers": [], "journey_steps": [], "warnings": []}
    try:
        documents = facts._package_engine_module()._ticket_documents(root, state["attempt"]["id"], [])
        for document in documents:
            heading = re.search(r"^#\s+(.+)$", document["text"], re.MULTILINE)
            if heading:
                # The board already prints the id, so drop a leading "T01 —" / "01 —".
                names = "|".join(map(re.escape, (document["id"], document["id"].lstrip("T"))))
                extra["titles"][document["id"]] = re.sub(rf"^(?:{names})\s*[—–:：·-]+\s*", "",
                                                         heading.group(1).strip())
    except Exception as error:  # titles are decoration; the board still renders
        extra["warnings"].append(f"Ticket 标题无法读取：{error}")
    seen = set()
    for summary in _summaries(status):
        path = summary["path"]
        if _key(path) in seen or not engine._current_attempt_round(summary, state, root):
            continue
        seen.add(_key(path))
        try:
            if Path(path).is_symlink():
                raise ValueError("拒绝读取 symlink")
            ledger = json.loads(Path(path).read_text(encoding="utf-8"))
            extra["ledgers"].append({"path": path, "rounds": ledger["rounds"], "findings": ledger["findings"]})
        except (OSError, ValueError, KeyError, TypeError) as error:
            extra["warnings"].append(f"轮次文件无法读取：{path}（{error}）")
    index = state.get("evidenceIndex")
    for records in (index.values() if isinstance(index, dict) else []):
        extra["journey_steps"] += [row for row in records
                                   if isinstance(row, dict) and row.get("kind") == "journey-step"]
    return extra


def _latest_only_ledgers(status: dict) -> list[dict]:
    """A plain `status --json` file has only the latest round per ledger."""
    result = {}
    for row in _summaries(status):
        if row.get("round") is None:
            continue
        tracks = {t["track"]: {"verdict": t.get("verdict")} for t in row.get("tracks") or []}
        result[_key(row["path"])] = {
            "path": row["path"], "findings": [],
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
            runs.append({"id": run, "cells": cells})
        result.append({"id": journey, "steps": steps, "runs": runs})
    return result


def build_board(status: dict) -> dict:
    extra = status.get("view_extra") or {}
    summaries = {_key(row["path"]): row for row in _summaries(status)}
    batches = [b for b in status.get("batches") or [] if isinstance(b, dict)]
    batch_tickets: dict[str, set[str]] = {}
    batch_ids: dict[str, list[str]] = {}
    superseded = set()
    for batch in batches:
        path = (batch.get("rounds_summary") or {}).get("path")
        if not path:
            continue
        if batch.get("status") == "superseded":
            superseded.add(_key(path))
            continue
        batch_tickets.setdefault(_key(path), set()).update(batch.get("tickets") or [])
        batch_ids.setdefault(_key(path), []).append(batch.get("batch_id"))
    items = (status.get("tickets") or {}).get("items") or []
    ids = [item["id"] for item in items]

    rounds = []
    for ledger in extra.get("ledgers") or _latest_only_ledgers(status):
        key = _key(ledger["path"])
        if key in superseded:
            continue
        summary = summaries.get(key) or {}
        # A batch names its Tickets; an unlinked ledger is matched by its file name.
        owners = batch_tickets.get(key) or set(_mentions(Path(ledger["path"]).name, ids))
        for row in ledger.get("rounds") or []:
            tracks = [{"track": name, "verdict": (t or {}).get("verdict"), "report": (t or {}).get("report")}
                      for name, t in (row.get("tracks") or {}).items()]
            findings = []
            for finding in ledger.get("findings") or []:
                if finding.get("round") != row.get("round") or finding.get("group") != row.get("group"):
                    continue
                targets = _mentions(str(finding.get("summary") or ""), ids)
                if not targets:
                    from_reports = _mentions(" ".join(t["report"] or "" for t in tracks), ids)
                    targets = from_reports if len(from_reports) == 1 else []
                findings.append({**{k: finding.get(k) for k in
                                    ("id", "source", "class", "severity", "status", "summary")},
                                 "tickets": targets})
            latest_group = summary.get("group") == row.get("group")
            rounds.append({
                "path": ledger["path"], "batches": batch_ids.get(key, []), "tickets": sorted(owners),
                "round": row.get("round"), "group": row.get("group"), "phase": row.get("phase"),
                "closed": row.get("closed") is True, "openSeq": row.get("openSeq") or 0,
                "tracks": tracks, "findings": findings,
                "converged": bool(summary.get("converged")) if latest_group else None,
                "groupState": summary.get("group_state") if latest_group else None,
                "nextAction": summary.get("group_next_action") if latest_group else None})
    rounds.sort(key=lambda r: (r["openSeq"], r["path"], r["round"] or 0))

    agents = (status.get("agents") or {}).get("items") or []
    tickets = []
    for item in items:
        ticket = item["id"]
        own = [r for r in rounds if r["phase"] != "terminal-final" and ticket in r["tickets"]]
        mine = []
        for agent in agents:
            scope = agent.get("scope")
            scopes = scope if isinstance(scope, list) else [scope]
            if ticket in scopes or agent.get("subject") == f"ticket:{ticket}":
                mine.append({k: agent.get(k) for k in
                             ("id", "role", "mode", "host", "agent_id", "model", "effort",
                              "status", "returned", "dispatched_at")})
        in_flight = {a["mode"] for a in mine
                     if a["returned"] is False and a["status"] == "active" and a["mode"]}
        last = own[-1] if own else None
        open_findings = any(f["status"] == "open" for r in own for f in r["findings"]) or bool(
            last and last["closed"] and any(t["verdict"] != "PASS" for t in last["tracks"]))
        returned = any(a["returned"] and a["mode"] in ("implement", "fix") for a in mine) or any(
            r.get("subject") == f"ticket:{ticket}" for r in status.get("pending_returns") or [])
        dots = {}
        for row in own:
            for track in row["tracks"]:
                verdict = track["verdict"]
                dots[track["track"]] = verdict or ("未返回" if row["closed"] else "进行中")
        tickets.append({
            "id": ticket, "title": (extra.get("titles") or {}).get(ticket, ""), "state": item.get("state"),
            "status": ticket_status(item.get("state"), in_flight,
                                    any(not r["closed"] for r in own), open_findings, returned),
            "dots": [{"track": k, "verdict": v} for k, v in dots.items()],
            "roundCount": len(own), "converged": last["converged"] if last else None,
            "rounds": own, "agents": mine})

    final = [r for r in rounds if r["phase"] == "terminal-final"]
    raised = [r for r in final if any(f["status"] != "downgraded" for f in r["findings"])
              or any(t["verdict"] == "FAIL" for t in r["tracks"])]
    # shortcut: rounds carry no timestamp, so "fixed after the final round" means any fix evidence at all.
    has_fix = any(a.get("mode") == "fix" for a in agents)
    bounces = sum(1 for r in raised
                  if has_fix or any(f["status"] in ("fixed", "verified") for f in r["findings"]))

    stages = status.get("pipeline") or []
    current = next((s["id"] for s in stages if s.get("status") != "done"), None)
    return {
        "package": status.get("package") or "",
        "stages": [{**{k: s.get(k) for k in ("id", "label", "status", "reason")},
                    "current": s.get("id") == current} for s in stages],
        "bounces": bounces,
        "nextStep": status.get("next_step") or {},
        "important": sum(1 for a in status.get("actions") or [] if a.get("important")),
        "warnings": list(status.get("warnings") or []) + list(extra.get("warnings") or []),
        "tickets": tickets, "finalRounds": final,
        "journeys": _journeys(extra.get("journey_steps") or []),
    }


def render_html(status: dict) -> str:
    # "<" is escaped so no data can close the script element.
    data = json.dumps(build_board(status), ensure_ascii=False).replace("<", "\\u003c")
    return TEMPLATE.replace("__BOARD_DATA__", data)


def write_view(package: str | Path | None = None, status_file: str | Path | None = None,
               out: str | Path | None = None) -> Path:
    if status_file:
        source = Path(status_file)
        status = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(status, dict) or not isinstance(status.get("pipeline"), list):
            raise ValueError(f"不是 status JSON：{source}")
        name = source.stem
    else:
        source = Path(package).expanduser().absolute()
        status = engine.status_view(source)
        status["view_extra"] = collect_extra(source, status)
        name = source.name
    if out:
        target = Path(out).expanduser().absolute()
    else:
        digest = hashlib.sha256(str(source.absolute()).encode("utf-8")).hexdigest()[:8]
        target = Path(tempfile.gettempdir()) / "dev-loop-view" / f"{name}-{digest}.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(status), encoding="utf-8")
    return target


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>dev-loop 看板</title>
<style>
:root{--ink:#1f2933;--sub:#667085;--line:#e4e7ec;--green:#12805c;--green-bg:#e3f5ec;--red:#b42318;--red-bg:#fde8e6;
--amber:#93590a;--amber-bg:#fdf0d3;--grey:#667085;--grey-bg:#eef0f3;--blue:#175cd3;--blue-bg:#e5efff}
*{box-sizing:border-box}
body{margin:0;background:#f6f7f9;color:var(--ink);font:14px/1.5 system-ui,"Segoe UI","Microsoft YaHei",sans-serif}
main{max-width:1200px;margin:0 auto;padding:20px}
section{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:14px}
h1{font-size:18px;margin:0}h2{font-size:15px;margin:0 0 10px}h3{font-size:13px;margin:14px 0 6px}
.sub{color:var(--sub);font-size:12px;overflow-wrap:anywhere}
.head{display:flex;gap:16px;justify-content:space-between;flex-wrap:wrap;margin-bottom:14px}
.head>div:first-child{flex:1 1 360px;min-width:0}.next{flex:0 1 560px;margin-left:auto;text-align:right}
.next .sub{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.green{color:var(--green);background:var(--green-bg)}.red{color:var(--red);background:var(--red-bg)}
.amber{color:var(--amber);background:var(--amber-bg)}.grey{color:var(--grey);background:var(--grey-bg)}
.blue{color:var(--blue);background:var(--blue-bg)}
.pill{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;white-space:nowrap;margin-right:4px}
.stages{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:8px}
.stage{border-radius:8px;padding:8px;text-align:center;border:2px solid transparent}
.stage.current{border-color:currentColor;font-weight:600}
.stage small{display:block;font-size:11px;font-weight:400}
.arcrow{position:relative;height:34px}
.arc{position:absolute;left:25%;width:16.67%;top:3px;height:14px;border:2px solid var(--red);border-top:0;border-radius:0 0 14px 14px}
.arc:before{content:"▲";position:absolute;left:-7px;top:-9px;color:var(--red);font-size:10px}
.arc span{position:absolute;top:13px;left:0;right:0;text-align:center;color:var(--red);font-size:12px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%}
th,td{border-bottom:1px solid var(--line);padding:7px 8px;text-align:left;vertical-align:middle}
th{color:var(--sub);font-size:12px;font-weight:500}
tr.ticket{cursor:pointer}tr.ticket:hover,tr.ticket:focus{background:#f2f6ff}
.cards{display:flex;gap:12px;overflow-x:auto;align-items:stretch}
.card{flex:0 0 290px;border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.empty{color:var(--sub);background:#fafbfc;border:1px dashed var(--line);border-radius:8px;padding:14px;text-align:center}
.grid{width:auto}.grid td,.grid th{text-align:center;border:1px solid var(--line);min-width:64px}
.grid th:first-child{text-align:left}
#drawer{position:fixed;top:0;right:0;bottom:0;width:min(560px,100%);background:#fff;border-left:1px solid var(--line);
box-shadow:-8px 0 24px rgba(0,0,0,.12);padding:16px 20px;overflow-y:auto}
#drawer[hidden]{display:none}
button{float:right;border:1px solid var(--line);background:#fff;border-radius:6px;padding:4px 12px;cursor:pointer}
.round{border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:10px}
.finding{border-top:1px solid var(--line);padding-top:6px;margin-top:6px}
</style>
</head>
<body>
<main id="main"></main>
<aside id="drawer" role="dialog" aria-label="Ticket 详情" hidden></aside>
<script type="application/json" id="board-data">__BOARD_DATA__</script>
<script>
const board = JSON.parse(document.getElementById('board-data').textContent);
function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter(c => c !== null && c !== undefined && c !== false));
  return node;
}
const pill = (text, color, title) => { const n = el('span', 'pill ' + color, String(text)); if (title) n.title = title; return n; };
const empty = text => el('div', 'empty', text);
const STAGE = {done:['green','✓ 完成'], active:['blue','进行中'], pending:['grey','未到'], blocked:['red','阻塞'], attention:['amber','需核对']};
const TICKET = {'未开始':'grey','开发中':'blue','审阅中':'amber','修复中':'red','已通过':'green','阻塞':'red','已退役':'grey'};
const VERDICT = {PASS:['green','✓'], FAIL:['red','✗'], UNCERTAIN:['red','?'], INCOMPLETE:['red','!'], '进行中':['amber','…'], '未返回':['grey','–']};
const verdictPill = (track, verdict, open) => {
  const v = verdict || (open ? '进行中' : '未返回'), [color, mark] = VERDICT[v] || ['grey', '–'];
  return pill(track + ' ' + mark, color, track + '：' + v);
};
const convergence = value => value === true ? pill('已收敛', 'green') : value === false ? pill('未收敛', 'amber') : el('span', 'sub', '—');

const main = document.getElementById('main');
function block(title, ...children) { main.append(el('section', '', title && el('h2', '', title), ...children)); }

// 1 主链
const stages = el('div', 'stages', ...board.stages.map(s => {
  const [color, text] = STAGE[s.status] || ['grey', s.status];
  const node = el('div', 'stage ' + color + (s.current ? ' current' : ''), (s.status === 'done' ? '✓ ' : '') + s.label,
    el('small', '', (s.current ? '当前 · ' : '') + text));
  node.title = s.reason || '';
  return node;
}));
const arc = board.bounces ? el('div', 'arcrow', el('div', 'arc', el('span', '', '终审打回 ' + board.bounces + ' 次'))) : null;
block(null,
  el('div', 'head',
    el('div', '', el('h1', '', board.package.split(/[\\/]/).pop() || '实施包'), el('div', 'sub', board.package)),
    el('div', 'next', pill('【重要】动作 ' + board.important, board.important ? 'red' : 'grey'),
      el('div', '', '下一步：' + (board.nextStep.command || '—')),
      Object.assign(el('div', 'sub', board.nextStep.reason || ''), {title: board.nextStep.reason || ''}))),
  board.stages.length ? el('div', 'scroll', stages, arc) : empty('尚无主链数据'),
  board.warnings.length ? el('details', 'sub', el('summary', '', '数据告警 ' + board.warnings.length + ' 条'),
    ...board.warnings.map(w => el('div', '', w))) : null);

// 2 Ticket 看板
const drawer = document.getElementById('drawer');
let opener = null;
function closeDrawer() { drawer.hidden = true; if (opener) opener.focus(); }
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !drawer.hidden) closeDrawer(); });
function findingRow(f) {
  return el('div', 'finding', el('b', '', f.id + ' '), pill(f.severity, f.severity === 'P2' ? 'grey' : 'red'),
    pill(f.status, f.status === 'open' ? 'red' : f.status === 'fixed' ? 'amber' : 'green'),
    el('span', 'sub', '来源 ' + f.source + ' · 分类 ' + f.class), el('div', '', f.summary || ''));
}
function roundBox(r) {
  return el('div', 'round', el('b', '', 'R' + r.round + ' · 组 ' + r.group + ' · ' + r.phase + (r.closed ? '' : ' · 未关闭')),
    el('div', 'sub', r.path),
    ...r.tracks.map(t => el('div', '', verdictPill(t.track, t.verdict, !r.closed), el('span', 'sub', t.report || '无报告'))),
    ...(r.findings.length ? r.findings.map(findingRow) : [el('div', 'sub', '本轮无分诊 finding 记录')]));
}
function openDrawer(t, row) {
  opener = row;
  const close = el('button', '', '关闭');
  close.onclick = closeDrawer;
  const groups = new Map(t.rounds.filter(r => r.groupState || r.nextAction).map(r => [r.path + r.group, r]));
  drawer.replaceChildren(close, el('h2', '', t.id + ' ' + t.title), pill(t.status, TICKET[t.status]),
    el('span', 'sub', 'state ' + t.state),
    el('h3', '', '审阅组'),
    ...(groups.size ? [...groups.values()].map(r => el('div', '', el('b', '', r.group + ' '), convergence(r.converged),
      el('span', 'sub', (r.groupState || '') + ' · 下一步：' + (r.nextAction || '—')))) : [empty('尚无审阅组状态')]),
    el('h3', '', '审阅轮次'), ...(t.rounds.length ? t.rounds.map(roundBox) : [empty('尚无审阅轮次')]),
    el('h3', '', '相关 agent'),
    ...(t.agents.length ? t.agents.map(a => el('div', 'finding', el('b', '', (a.role || '未知职责') + ' '),
      pill(a.returned === false ? '在途' : a.returned ? '已返回' : a.status || '—', a.returned === false ? 'blue' : 'grey'),
      el('div', 'sub', [a.id, a.agent_id, a.host, a.model, a.effort, a.dispatched_at].filter(Boolean).join(' · '))))
      : [empty('尚无 agent 记录')]));
  drawer.hidden = false;
  drawer.scrollTop = 0;
  close.focus();
}
const rows = board.tickets.map(t => {
  const row = el('tr', 'ticket',
    el('td', '', el('b', '', t.id + ' '), t.title),
    el('td', '', pill(t.status, TICKET[t.status])),
    el('td', '', ...(t.dots.length ? t.dots.map(d => verdictPill(d.track, d.verdict)) : [el('span', 'sub', '尚无审阅轮次')])),
    el('td', '', t.roundCount ? 'R' + t.roundCount : '—'),
    el('td', '', convergence(t.converged)));
  row.tabIndex = 0;
  row.title = t.id + ' · ' + t.status + ' · ' + t.roundCount + ' 轮 · agent ' + t.agents.length + '（点击看详情）';
  row.onclick = () => openDrawer(t, row);
  row.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openDrawer(t, row); } };
  return row;
});
block('Ticket 看板', rows.length ? el('div', 'scroll', el('table', '',
  el('thead', '', el('tr', '', ...['Ticket', '状态', '审阅轨道', '轮次', '新组确认'].map(h => el('th', '', h)))),
  el('tbody', '', ...rows))) : empty('尚无 Ticket'));

// 3 终审轨道
block('终审轨道', board.finalRounds.length ? el('div', 'cards', ...board.finalRounds.map(r => {
  const targets = new Map();
  r.findings.forEach(f => (f.tickets.length ? f.tickets : ['未归属']).forEach(t => targets.set(t, [...(targets.get(t) || []), f.id])));
  return el('div', 'card', el('b', '', 'R' + r.round + ' · 组 ' + r.group), ' ', r.closed ? convergence(r.converged) : pill('进行中', 'amber'),
    el('div', 'sub', r.batches.join('、') || r.path.split(/[\\/]/).pop()),
    el('div', '', ...r.tracks.map(t => verdictPill(t.track, t.verdict, !r.closed))),
    el('div', '', 'finding ' + r.findings.length + ' 个'),
    ...[...targets].map(([t, ids]) => el('div', '', '→ ', pill(t, t === '未归属' ? 'grey' : 'red'), el('span', 'sub', ids.join('、')))));
})) : empty('尚无终审轮次'));

// 4 Journey 走查
const CELL = {pass:['green','走通'], fail:['red','失败'], carried:['blue','沿用'], none:['grey','未走']};
block('Journey 走查', ...(board.journeys.length ? board.journeys.map(j => el('div', 'scroll', el('h3', '', j.id),
  el('table', 'grid', el('thead', '', el('tr', '', el('th', '', 'run'), ...j.steps.map(s => el('th', '', s)))),
    el('tbody', '', ...j.runs.map(run => el('tr', '', el('th', '', run.id), ...run.cells.map(c => {
      const [color, text] = CELL[c.kind], td = el('td', color, text + (c.forwarded ? ' ↓' : ''));
      td.title = c.note;
      return td;
    })))))))
  : [empty('尚无 Journey 走查证据')]));
</script>
</body>
</html>
"""
