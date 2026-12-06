"""Evaluate the declarative review table and render its next commands."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

from review_export import export_blockers, exported
from review_rules import FULL_SCOPE_PHASES, STATE_TABLE, TRACK_OPTIONAL
from review_state import (
    CONDITIONS,
    _ordered,
    all_rounds,
    build_report_facts,
    chain_view,
    default_tracks,
    finding_conclusion,
    fresh_group,
    full_scope_phase,
    group_status,
    group_status_data,
    later_closed_round,
    overall,
    round_key,
    unhandled_fail_rounds,
)

SCRIPT = Path(__file__).resolve().with_name("review_rounds.py")
STATE_TABLE_BEGIN = "<!-- BEGIN:REVIEW_WORKFLOW_STATE_TABLE -->"
STATE_TABLE_END = "<!-- END:REVIEW_WORKFLOW_STATE_TABLE -->"


def command(ledger: Path, *parts: str) -> str:
    def quote(value: str) -> str:
        if value.startswith("<") and value.endswith(">"):
            return value
        if value.startswith('"') and value.endswith('"'):
            return value
        if "'" in value and '"' not in value:
            return f'"{value}"'
        if any(char in value for char in "'\";|&$()`\\"):
            return shlex.quote(value)
        return f'"{value}"' if (" " in value or "\t" in value) else value

    return " ".join([quote(Path(sys.executable).as_posix()), quote(SCRIPT.as_posix()),
                     *(quote(part) for part in parts), "--ledger", f'"{ledger.as_posix()}"'])


def structured_action(parts: list[str]) -> dict:
    """One offered command as the CLI's parsed arguments; placeholders are left out."""
    raw: dict = {"command": parts[0]}
    rest = parts[1:]
    if parts[0] == "triage":
        raw["action"], rest = rest[0], rest[1:]
    while rest:
        key = rest[0][2:].replace("-", "_")
        if key in ("self_verified", "apply"):
            raw[key], rest = True, rest[1:]
            continue
        value, rest = rest[1].strip('"'), rest[2:]
        if value.startswith("<") and value.endswith(">"):
            continue
        if key == "track":
            raw.setdefault(key, []).append(value)
        else:
            raw[key] = int(value) if key in ("round", "candidate") else value
    return raw


def _track_flags(tracks: list[str]) -> list[str]:
    result: list[str] = []
    for label in tracks:
        result += ["--track", f'"{label}"']
    return result


def _pending_candidates(round_: dict, findings: list[dict], facts: dict) -> list[tuple[int, dict]]:
    candidates = facts.get(round_key(round_), {}).get("candidates") or []
    registered = {(f.get("ledger"), f.get("round"), f.get("candidate")) for f in findings}
    return [(index, candidate) for index, candidate in enumerate(candidates, start=1)
            if (round_.get("ledger"), round_["round"], index) not in registered]


def _decision_context(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict,
                      done: list[dict]) -> dict:
    ctx = {"ledger": ledger, "rounds": rounds, "findings": findings, "facts": facts, "done": done,
           "tail": None, "status": None, "group_state": None, "open_round": None, "unhandled": [],
           "impl": [], "covered": [], "fixed": [], "open_gaps": [], "fixed_gaps": [],
           "open_findings": [], "export_blockers": None, "already_exported": False}
    # Group names are unique per review directory, wider than the chain being judged.
    ctx["names"] = rounds + (all_rounds(ledger) if ledger.is_file() else [])
    full_phase = full_scope_phase(ledger)
    tracks, variants, _note = default_tracks(full_phase, rounds)
    ctx.update(full_phase=full_phase, rerun_tracks=_track_args(tracks),
               full_variants=[_track_args(extra) for extra in variants])
    if not rounds:
        return ctx
    tail = max((r.get("openSeq", 0), r["group"]) for r in rounds)[1]
    status = group_status_data(rounds, findings, tail, done)
    ctx.update(tail=tail, status=status, group_state=status["state"],
               open_round=next((r for r in rounds if not r.get("closed")), None),
               unhandled=unhandled_fail_rounds(tail, rounds, findings, done, facts))
    ctx["fixed"] = [f for f in findings if f.get("group") == tail and f["status"] == "fixed"]
    ctx["impl"] = sorted(
        [f for f in ctx["fixed"] if f["source"] == "impl-drift" and later_closed_round(rounds, tail, f) is not None],
        key=lambda f: f.get("fixedSeq", 0),
    )
    ctx["covered"] = [f for f in ctx["impl"]
                       if finding_conclusion(f, later_closed_round(rounds, tail, f), facts)]
    ctx["open_gaps"] = [f for f in findings
                        if f.get("group") == tail and f["status"] == "open" and f["source"] == "plan-gap"]
    ctx["fixed_gaps"] = [f for f in findings
                         if f.get("group") == tail and f["status"] == "fixed" and f["source"] == "plan-gap"]
    ctx["open_findings"] = [f for f in findings if f.get("group") == tail and f["status"] == "open"]
    if status["converged"]:
        ctx["export_blockers"] = export_blockers(ledger, rounds, findings, facts, done, tail)
        if not ctx["export_blockers"]:
            ctx["already_exported"] = exported(ledger, tail, rounds)
    return ctx






































































def _template_command(ledger: Path, template: dict, ctx: dict) -> str | None:
    pattern = template["pattern"]
    if pattern is None:
        return None
    values = {
        "tail": ctx.get("tail") or "<group>",
        "blocked_group": ctx.get("template_group") or ctx.get("tail") or "<group>",
        "finding": ctx.get("template_finding") or "<id>",
        "round": ctx.get("template_round") or "<round>",
        "phase": ctx.get("template_phase") or "<phase>",
        "candidate": ctx.get("template_candidate") or "<下一条>",
        "rerun_tracks": ctx.get("rerun_tracks") or '--track "Track A" --track "Track C"',
        "full_phase": ctx.get("full_phase"),
        "variant_tracks": ctx.get("variant_tracks") or "",
        "fresh_group": fresh_group(ctx["names"], ctx["tail"]) if ctx.get("tail") else "<new-group>",
    }
    parts = []
    for part in shlex.split(pattern):
        if part in ("{rerun_tracks}", "{variant_tracks}"):
            parts.extend(shlex.split(values[part[1:-1]]))
            continue
        for key, value in values.items():
            if not key.endswith("_tracks"):
                part = part.replace("{" + key + "}", str(value))
        parts.append(part)
    for index, part in enumerate(parts[:-1]):
        if part == "--track":
            parts[index + 1] = f'"{parts[index + 1]}"'
    rendered = command(ledger, *parts)
    if ctx["actions"] is not None:
        ctx["actions"][rendered] = structured_action(parts)
    return rendered


def _commands_for(ledger: Path, templates: tuple[dict, ...], ctx: dict,
                  first_only: bool = False) -> list[str] | str | None:
    result = []
    for template in templates:
        condition = CONDITIONS[template.get("when", "_always")]
        if not condition(ctx):
            continue
        # `each` repeats the template once per value the context lists under that name.
        values = ctx.get(template["each"], []) if "each" in template else [None]
        for value in values:
            if value is not None:
                ctx["variant_tracks"] = value
            rendered = _template_command(ledger, template, ctx)
            if rendered is not None:
                result.append(rendered)
            if first_only:
                return rendered
    return None if first_only else result


def _triage_context(ctx: dict) -> None:
    if ctx["unhandled"]:
        offending = max(ctx["unhandled"], key=lambda r: r.get("closeSeq", 0))
        candidates = ctx["facts"].get(round_key(offending), {}).get("candidates") or []
        registered = {(f.get("ledger"), f.get("round"), f.get("candidate")) for f in ctx["findings"]}
        pending = [(index, candidate) for index, candidate in enumerate(candidates, start=1)
                   if (offending.get("ledger"), offending["round"], index) not in registered]
        if offending["phase"] in TRACK_OPTIONAL:
            ctx["track_variants"] = [_track_args(tracks)
                                     for tracks in default_tracks(offending["phase"], ctx["rounds"])[1]]
        ctx.update(offending=offending, pending_candidates=pending,
                   template_round=offending["round"], template_phase=offending["phase"],
                   rerun_tracks=_track_args(default_tracks(offending["phase"], ctx["rounds"])[0]))
        if pending:
            ctx["template_candidate"] = pending[0][0]
    elif ctx["export_blockers"]:
        blocked = ctx["export_blockers"]
        parts = shlex.split(blocked["next"])
        start = parts.index("triage")
        action = parts[start:parts.index("--ledger", start)]
        group = action[action.index("--group") + 1]
        round_number = action[action.index("--round") + 1]
        ctx.update(export_gate_blocked=True, template_group=group, template_round=round_number,
                   pending_candidates=[(row["index"], row) for row in blocked["candidates"]])
        if "--candidate" in action:
            ctx["template_candidate"] = action[action.index("--candidate") + 1]


def _track_args(tracks: list[str]) -> str:
    return " ".join(f'--track "{track}"' for track in tracks)


def _prepare(name: str | None, ctx: dict) -> None:
    if name == "triage":
        _triage_context(ctx)
    elif name == "verify":
        finding = ctx["covered"][0] if ctx["covered"] else ctx["impl"][0]
        ctx["template_finding"] = finding["id"]
    elif name == "open-plan-gap":
        ctx["template_finding"] = ctx["open_gaps"][0]["id"]
    elif name == "open-finding":
        ctx["template_finding"] = ctx["open_findings"][0]["id"]
    elif name == "fixed-finding":
        ctx["template_finding"] = ctx["fixed"][0]["id"]


def _reason(row: dict, ctx: dict) -> str:
    reason = row["reason"]
    if reason == "triage":
        if ctx.get("export_gate_blocked"):
            return ctx["export_blockers"]["reason"]
        return f"round {ctx['offending']['round']} did not pass and has no triage record"
    if reason == "verify":
        if not ctx["covered"]:
            return f"round after {ctx['impl'][0]['id']} has no per-finding conclusion"
        finding = ctx["covered"][0]
        verdict = finding_conclusion(finding, later_closed_round(ctx["rounds"], ctx["tail"], finding), ctx["facts"])
        return "closure concluded PASS" if verdict == "PASS" else f"closure concluded {verdict}"
    if reason == "complete":
        return "a fresh group must confirm convergence" if ctx["status"]["complete"] else "the group has not converged"
    return reason


def _extra(row: dict, ctx: dict) -> dict:
    if row["detail"] == "missing":
        return {"missing": [label for label, track in ctx["open_round"]["tracks"].items()
                             if track.get("verdict") is None]}
    if row["detail"] == "triage":
        if ctx["export_blockers"] and not ctx["unhandled"]:
            return {"candidates": ctx["export_blockers"].get("candidates", [])}
        return {"candidates": [{"index": index, **candidate}
                                for index, candidate in ctx["pending_candidates"]]}
    return {}


def _candidate_add(ledger: Path, group: str, round_number, index: int, actions: dict | None) -> str:
    parts = ["triage", "add", "--group", group, "--round", str(round_number),
             "--candidate", str(index), "--severity", "<P0|P1|P2>"]
    rendered = command(ledger, *parts)
    if actions is not None:
        actions[rendered] = structured_action(parts)
    return rendered


def _render_row(row: dict, ctx: dict) -> dict:
    _prepare(row["prepare"], ctx)
    next_step = _commands_for(ctx["ledger"], row["next_template"], ctx, first_only=True)
    alternatives = _commands_for(ctx["ledger"], row["alternatives_template"], ctx)
    details = _extra(row, ctx)
    if row["prepare"] == "triage":
        # `next` takes the first pending candidate; the parent may register any other one instead.
        group = ctx.get("template_group") or ctx["tail"]
        alternatives += [_candidate_add(ctx["ledger"], group, ctx["template_round"], index, ctx["actions"])
                         for index, _candidate in ctx["pending_candidates"][1:]]
    result = {"state": row["name"], "groupState": ctx["group_state"], "group": ctx["tail"],
              "next": next_step, "alternatives": alternatives}
    if "missing" in details:
        result["missing"] = details["missing"]
    result["reason"] = _reason(row, ctx)
    result["candidates"] = details.get("candidates", [])
    result.update({key: value for key, value in details.items() if key not in result})
    return result


def _row_by_name(name: str) -> dict:
    return next(row for row in STATE_TABLE if row["name"] == name)


def _derive_next(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict, done: list[dict],
                 actions: dict | None) -> dict:
    """Evaluate the ordered declarative table; the first matching condition wins."""
    ctx = _decision_context(ledger, rounds, findings, facts, done)
    ctx["actions"] = actions
    for row in STATE_TABLE:
        if CONDITIONS[row["condition"]](ctx):
            return _render_row(row, ctx)
    raise AssertionError("review state table has no matching row")


def derive_next(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict, done: list[dict],
                actions: dict | None = None) -> dict:
    """The state table, plus leftover report candidates that do not gate the next step.

    `actions`, when passed, receives the structured form of every rendered command.
    """
    decision = _derive_next(ledger, rounds, findings, facts, done, actions)
    if not rounds:
        return decision
    tail = max((r.get("openSeq", 0), r["group"]) for r in rounds)[1]
    rows = _ordered([r for r in rounds if r["group"] == tail and r.get("closed")
                     and r["phase"] in FULL_SCOPE_PHASES and overall(r["tracks"]) != "PASS"])
    rows.sort(key=lambda r: r.get("closeSeq", 0), reverse=True)
    for round_ in rows:
        key = round_key(round_)
        if any((row.get("ledger"), row.get("round")) == key for row in done):
            continue
        pending = _pending_candidates(round_, findings, facts)
        if not pending or not any((f.get("ledger"), f.get("round")) == key for f in findings):
            continue
        if not decision.get("candidates"):
            decision["candidates"] = [{"index": index, **candidate} for index, candidate in pending]
        alternatives = decision.setdefault("alternatives", [])
        for index, _candidate in pending:
            add = _candidate_add(ledger, tail, round_["round"], index, actions)
            if add not in alternatives:
                alternatives.append(add)
        break
    return decision


def payload(ledger_path: Path, **extra) -> dict:
    rounds, findings, done = chain_view(ledger_path)
    decision = derive_next(ledger_path, rounds, findings, build_report_facts(ledger_path, rounds), done)
    return {**decision, **{k: v for k, v in extra.items() if not k.startswith("_")}}


def review_workflow() -> dict:
    """State and board projections of the one executable situation table."""
    situations = [{"name": row["name"], "label": row["label"], "row": row["row"],
                   "column": row["column"], "status": row["board_status"]} for row in STATE_TABLE]
    nodes = []
    variants = {}
    for row in STATE_TABLE:
        rendered = []
        for node in row["nodes"] or ({"name": row["name"], "label": row["label"],
                                      "column": row["column"], "phases": ()},):
            value = {"name": node["name"], "label": node["label"], "row": row["row"],
                     "state": row["name"], "status": row["board_status"], "column": node["column"],
                     "phases": list(node.get("phases", ()))}
            nodes.append(value)
            rendered.append(value)
        variants[row["name"]] = rendered
    edges: dict[tuple, dict] = {}
    for row in STATE_TABLE:
        for edge in row["edges"]:
            source_nodes = [node for node in variants[row["name"]]
                            if not edge.get("source_phases") or not node["phases"]
                            or set(edge["source_phases"]) & set(node["phases"])]
            target_nodes = [node for node in variants[edge["target"]]
                            if not edge.get("target_phases") or not node["phases"]
                            or set(edge["target_phases"]) & set(node["phases"])]
            if row["name"] == edge["target"] == "round-open":
                pairs = [(node, node) for node in source_nodes if any(t["name"] == node["name"] for t in target_nodes)]
            else:
                pairs = [(source, target) for source in source_nodes for target in target_nodes]
            for source, target in pairs:
                is_main = bool(edge.get("main") and
                               (not edge.get("main_source_phases") or not source["phases"]
                                or set(edge["main_source_phases"]) & set(source["phases"]))
                               and (not edge.get("main_target_phases") or not target["phases"]
                                    or set(edge["main_target_phases"]) & set(target["phases"])))
                route = edge.get("channel", "direct")
                if route == "return":
                    route = ("return-left" if source["column"] == "main" and target["column"] == "plan"
                             else "return-right" if (target["column"] == "cap"
                                                       or source["column"] == target["column"] == "main")
                             else "return-inner")
                key = (source["name"], target["name"], row["name"], edge["target"], edge["label"])
                edges[key] = {"source": source["name"], "target": target["name"],
                              "source_state": row["name"], "target_state": edge["target"],
                              "label": edge["label"], "channel": route, "main": is_main,
                              "badge": edge.get("badge")}
    situation_edges = tuple((row["name"], edge["target"], edge["label"])
                            for row in STATE_TABLE for edge in row["edges"])
    return {"situations": situations, "edges": [list(edge) for edge in situation_edges],
            "display_nodes": nodes, "display_edges": list(edges.values())}


SITUATIONS = {row["name"]: (row["label"], row["row"]) for row in STATE_TABLE}
SITUATION_EDGES = tuple((row["name"], edge["target"], edge["label"])
                        for row in STATE_TABLE for edge in row["edges"])
