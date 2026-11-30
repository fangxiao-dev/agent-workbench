#!/usr/bin/env python3
"""Track do-review rounds beside the canonical, package-external ledger.

`open` registers the tracks a round runs; `record` stores each track's return and
closes the round when the last track returns. `triage` records accepted findings and
their lifecycle; `export` writes review evidence for the converged group.

Every command prints `state`, `next` (one complete executable command) and
`alternatives`. `derive_next` evaluates the ordered table declared in this module
against the group chain, rounds, findings and report candidates. Errors print
`<state>: <reason>` and `改正：<command>` on stderr.

The only ledger is the package-external review directory; round counts are shared by
every ledger in that directory. A group stops at CODE_ROUND_CAP code rounds and a
fresh group takes over through `open --succeeds`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Callable, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_ledger import (  # noqa: E402
    ledger_package,
    ledger_tickets,
    package_review_directory,
    resolve_review_home_ref,
    review_home,
    review_home_ref,
    validate_ledger_path,
)

PLAN_WARN_ROUND = 3
CODE_ROUND_CAP = 5
GROUP_CHAIN_WARN = 3
REOPEN_ROOT_CUT = 2
PHASES = ("plan", "initial", "finding-closure", "terminal-final")
FULL_SCOPE_PHASES = ("plan", "initial", "terminal-final")
SOURCES = ("plan-gap", "impl-drift")
CLASSES = ("design", "control")
SEVERITIES = ("P0", "P1", "P2")
FINDING_STATES = ("open", "fixed", "verified", "downgraded")
VERDICTS = ("PASS", "FAIL", "UNCERTAIN", "INCOMPLETE")
SCRIPT = Path(__file__).resolve()

class DiagramNode(NamedTuple):
    name: str
    label: str
    column: str
    phases: tuple[str, ...] = ()


class SituationEdge(NamedTuple):
    target: str
    label: str
    channel: str = "direct"
    main: bool = False
    source_phases: tuple[str, ...] = ()
    target_phases: tuple[str, ...] = ()
    main_source_phases: tuple[str, ...] = ()
    main_target_phases: tuple[str, ...] = ()
    badge: str | None = None


class Situation(NamedTuple):
    row: int
    name: str
    label: str
    condition: Callable[[dict], bool]
    condition_text: str
    render_next: Callable[[dict], str | None]
    render_alternatives: Callable[[dict], list[str]]
    reason: Callable[[dict], str]
    edges: tuple[SituationEdge, ...]
    column: str
    board_status: str
    nodes: tuple[DiagramNode, ...] = ()
    next_template: tuple["CommandTemplate", ...] = ()
    alternatives_template: tuple["CommandTemplate", ...] = ()
    extra: Callable[[dict], dict] = lambda _ctx: {}


STATE_TABLE_BEGIN = "<!-- BEGIN:REVIEW_WORKFLOW_STATE_TABLE -->"
STATE_TABLE_END = "<!-- END:REVIEW_WORKFLOW_STATE_TABLE -->"


# --- state file -----------------------------------------------------------------

def state_path(ledger: Path) -> Path:
    if not ledger.is_file():
        raise ValueError(f"ledger does not exist, create it first: {ledger}")
    return ledger.with_suffix(".rounds.json")


def load(path: Path) -> dict:
    if not path.exists():
        return {"schemaVersion": 2, "rounds": [], "findings": [], "triageDone": []}
    state = json.loads(path.read_text(encoding="utf-8"))
    state.setdefault("findings", [])
    state.setdefault("triageDone", [])
    return state


def save(path: Path, state: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def sibling_states(ledger: Path) -> list[tuple[Path, dict]]:
    """Every rounds file beside this ledger in the review directory (this ledger first)."""
    own = state_path(ledger)
    others = sorted(p for p in ledger.parent.glob("*.rounds.json") if p != own)
    return [(p, load(p)) for p in [own, *others]]


def all_rounds(ledger: Path) -> list[dict]:
    return [r for _, state in sibling_states(ledger) for r in state["rounds"]]


def all_findings(ledger: Path) -> list[tuple[Path, dict, dict]]:
    return [(p, state, f) for p, state in sibling_states(ledger) for f in state["findings"]]


def triage_done_rows(ledger: Path) -> list[dict]:
    return [row for _, state in sibling_states(ledger) for row in state.get("triageDone", [])]


def round_key(round_: dict) -> tuple[str | None, int | None]:
    return round_.get("ledger"), round_.get("round")


def finding_round_key(finding: dict) -> tuple[str | None, int | None]:
    return finding.get("ledger"), finding.get("round")


# --- group state (main semantics) ----------------------------------------------

def overall(tracks: dict) -> str:
    verdicts = [track["verdict"] for track in tracks.values()]
    if "FAIL" in verdicts:
        return "FAIL"
    if "UNCERTAIN" in verdicts:
        return "UNCERTAIN"
    return "PASS" if all(v == "PASS" for v in verdicts) else "INCOMPLETE"


def blocking(finding: dict) -> bool:
    return finding["status"] in ("open", "fixed")


def _ordered(group_rounds_: list[dict]) -> list[dict]:
    return sorted(group_rounds_, key=lambda r: r.get("openSeq", r.get("closeSeq", 0)))


def group_status(ledger: Path, group: str) -> dict:
    rounds, findings = all_rounds(ledger), [f for _, _, f in all_findings(ledger)]
    return group_status_data(rounds, findings, group)


def _action_for(state: str, complete: bool, capped: bool, unresolved: list[str],
                predecessors: list[str], raised: list[str], group: str) -> str:
    if state in ("plan-open", "code-open"):
        return "record every track and close the open round"
    if state == "plan-pass":
        return "open a code round (--phase initial)"
    if capped:
        return f"code round cap reached: open a fresh group (--succeeds {group})"
    if state == "converged":
        return "review converged"
    if unresolved:
        return "fix the open findings, then verify them in the next round (只核实关闭)"
    if not complete:
        return "open another round in this group"
    if raised:
        return f"this fresh group raised design findings ({', '.join(raised)}): open another fresh group (--succeeds {group})"
    return f"open a fresh group (--succeeds {group}) for one full-scope round"


def group_rounds(ledger: Path, group: str) -> list[dict]:
    return [r for r in all_rounds(ledger) if r["group"] == group]


def group_findings(ledger: Path, group: str) -> list[tuple[Path, dict, dict]]:
    return [(p, state, f) for p, state, f in all_findings(ledger) if f.get("group") == group]


def rounds_used(ledger: Path, group: str, plan: bool) -> int:
    return sum(1 for r in group_rounds(ledger, group) if (r["phase"] == "plan") == plan)


def plan_streak(ledger: Path, group: str) -> int:
    streak = 0
    for r in sorted(group_rounds(ledger, group), key=lambda r: r.get("openSeq", 0)):
        if r["phase"] == "plan":
            streak = 0 if r["closed"] and overall(r["tracks"]) == "PASS" else streak + 1
    return streak


def next_seq(ledger: Path) -> int:
    seqs = [0]
    for _, state in sibling_states(ledger):
        seqs += [r.get(key, 0) for r in state["rounds"] for key in ("openSeq", "closeSeq")]
        seqs += [f.get("fixedSeq", 0) for f in state["findings"]]
        seqs += [row.get("seq", 0) for row in state.get("triageDone", [])]
    return max(seqs) + 1


def next_finding_id(ledger: Path, group: str) -> str:
    numbers = [int(f["id"][1:]) for _, _, f in group_findings(ledger, group) if re.fullmatch(r"F\d+", f["id"])]
    return f"F{max(numbers, default=0) + 1}"


def chain_depth(ledger: Path, group: str) -> int:
    depth, seen = 1, {group}
    while True:
        previous = next((r["succeeds"] for r in group_rounds(ledger, group) if r.get("succeeds")), None)
        if previous is None or previous in seen:
            return depth
        depth, group = depth + 1, previous
        seen.add(group)


def latest_group(ledger: Path) -> str | None:
    groups = [(r.get("openSeq", 0), r["group"]) for r in all_rounds(ledger)]
    return max(groups)[1] if groups else None


def chain_groups(rounds: list[dict], tail: str) -> list[str]:
    """Tail group and every group it succeeds, deepest first."""
    result, current, seen = [], tail, set()
    while current and current not in seen:
        seen.add(current)
        result.append(current)
        owner = next((r["succeeds"] for r in rounds if r["group"] == current and r.get("succeeds")), None)
        current = owner
    return result


# --- reports and candidates -----------------------------------------------------

def resolve_report_path(ledger: Path, value: str) -> Path:
    external = resolve_review_home_ref(value)
    if external is not None:
        return external.resolve()
    candidate = Path(value)
    return candidate.resolve() if candidate.is_absolute() else (ledger.parent / candidate).resolve()


HEADER_KEYS = ("verdict", "reviewed-head", "review-run", "review-track")
COMMIT_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def read_report_header(report: Path) -> dict[str, str]:
    if not report.is_file():
        raise ValueError(f"report does not exist: {report}")
    lines = report.read_text(encoding="utf-8-sig").splitlines()[:4]
    header: dict[str, str] = {}
    for line in lines:
        key, separator, value = line.partition(":")
        if not separator:
            raise ValueError(f"report must start with four header lines: {report}")
        header[key.strip()] = value.strip()
    if tuple(header) != HEADER_KEYS:
        raise ValueError(f"report must start with exactly {', '.join(HEADER_KEYS)}: {report}")
    if header["verdict"] not in VERDICTS:
        raise ValueError(f"report verdict must be one of {', '.join(VERDICTS)}: {header['verdict']!r}")
    if COMMIT_SHA.fullmatch(header["reviewed-head"]) is None:
        raise ValueError(f"report reviewed-head must be a full commit SHA: {header['reviewed-head']!r}")
    if not header["review-run"]:
        raise ValueError("report review-run must be non-empty")
    if not header["review-track"]:
        raise ValueError("report review-track must be non-empty")
    return header


def parse_findings_section(text: str, track: str) -> dict:
    """Read the `## Findings` index after the four-line header.

    Full-round lines are `- <slug> | <file>:<line> | <severity> | <sentence>`;
    closure lines are `- <finding-id> | <PASS|FAIL|UNCERTAIN> | <sentence>`.
    """
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "## Findings"), None)
    if start is None:
        return {"candidates": [], "conclusions": {}, "hasIndex": False}
    candidates: list[dict] = []
    conclusions: dict[str, str] = {}
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        value = line.strip()
        if not value.startswith("-"):
            continue
        parts = [part.strip() for part in value[1:].split("|")]
        if len(parts) >= 4:
            candidates.append({"slug": parts[0], "location": parts[1], "severity": parts[2],
                               "summary": parts[3], "track": track})
        elif len(parts) == 3 and parts[1].upper() in VERDICTS:
            conclusions[parts[0]] = parts[1].upper()
    return {"candidates": candidates, "conclusions": conclusions, "hasIndex": True}


def report_facts(ledger: Path, round_: dict) -> dict:
    """Candidates and per-finding conclusions of one round, from its recorded tracks."""
    candidates: list[dict] = []
    conclusions: dict[str, str] = {}
    has_index = False
    for label, track in round_["tracks"].items():
        stored_candidates = track.get("candidates")
        stored_conclusions = track.get("conclusions")
        if stored_candidates is None and isinstance(track.get("report"), str):
            try:
                parsed = parse_findings_section(
                    resolve_report_path(ledger, track["report"]).read_text(encoding="utf-8-sig"), label)
            except (OSError, UnicodeError):
                parsed = {"candidates": [], "conclusions": {}, "hasIndex": False}
            stored_candidates, stored_conclusions = parsed["candidates"], parsed["conclusions"]
            has_index = has_index or parsed["hasIndex"]
        else:
            has_index = has_index or stored_candidates is not None
        for candidate in stored_candidates or []:
            candidates.append({**candidate, "track": candidate.get("track") or label})
        for finding_id, verdict in (stored_conclusions or {}).items():
            conclusions[finding_id] = verdict
    return {"candidates": candidates, "conclusions": conclusions, "hasIndex": has_index}


def build_report_facts(ledger: Path, rounds: list[dict]) -> dict:
    return {round_key(r): report_facts(ledger, r) for r in rounds}


# --- next step (pure state table) ----------------------------------------------

def command(ledger: Path, *parts: str) -> str:
    def quote(value: str) -> str:
        if value.startswith('<') and value.endswith('>'):
            return value
        if value.startswith('"') and value.endswith('"'):
            return value
        if "'" in value and '"' not in value:
            return f'"{value}"'
        if any(char in value for char in "'\";|&$`()\\"):
            return shlex.quote(value)
        return f'"{value}"' if (" " in value or "\t" in value) else value

    return " ".join([quote(Path(sys.executable).as_posix()), quote(SCRIPT.as_posix()),
                     *(quote(part) for part in parts), "--ledger", f'"{ledger.as_posix()}"'])


def default_tracks(phase: str, rounds: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """(next tracks, alternatives, note) for a phase per the track defaults."""
    if phase == "plan":
        return ["Track C"], [], ""
    if phase == "finding-closure":
        return ["Closure"], [], ""
    prior = [r for r in rounds if r["phase"] == "initial"]
    prior.sort(key=lambda r: r.get("openSeq", 0))
    safety = bool(prior and any("Safety" in label for label in prior[-1]["tracks"]))
    base = ["Track A", "Track C"]
    if phase == "terminal-final":
        return base, [base + ["Safety"]], "Safety 按本次 diff 判断"
    if safety:
        return base + ["Safety"], [base], ""
    return base, [base + ["Safety"]], ""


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


def _handled_round(round_: dict, group_rounds_: list[dict], findings: list[dict],
                   done: list[dict]) -> bool:
    """A finding or an explicit `triage done` is the triage record; leftover candidates never gate."""
    key = round_key(round_)
    if any((row.get("ledger"), row.get("round")) == key for row in done):
        return True
    if any(finding_round_key(f) == key for f in findings):
        return True
    return any(
        other.get("closed") and other["phase"] == round_["phase"]
        and other.get("openSeq", 0) > round_.get("openSeq", 0) and overall(other["tracks"]) == "PASS"
        for other in group_rounds_
    )


def unhandled_fail_rounds(group: str, rounds: list[dict], findings: list[dict],
                          done: list[dict], facts: dict | None = None) -> list[dict]:
    rows = _ordered([r for r in rounds if r["group"] == group])
    facts = facts if facts is not None else {round_key(r): {"candidates": []} for r in rows}
    return [
        r for r in rows
        if r.get("closed") and r["phase"] in FULL_SCOPE_PHASES and overall(r["tracks"]) != "PASS"
        and not _handled_round(r, rows, findings, done)
    ]


def later_closed_round(rounds: list[dict], group: str, finding: dict) -> dict | None:
    after = [
        r for r in rounds
        if r["group"] == group and r.get("closed") and r.get("closeSeq", 0) > finding.get("fixedSeq", 0)
    ]
    return max(after, key=lambda r: r.get("closeSeq", 0)) if after else None


def _finding_conclusion(finding: dict, round_: dict, facts: dict) -> str | None:
    return (facts.get(round_key(round_), {}).get("conclusions") or {}).get(finding["id"])


def _fixed_command(ledger: Path, finding: dict) -> str:
    parts = ["triage", "fixed", "--id", finding["id"], "--commit", "<修复提交>"]
    return command(ledger, *parts)


def _open_command(ledger: Path, phase: str, tracks: list[str], *, group: str | None = None,
                  succeeds: str | None = None) -> str:
    parts = ["open"]
    if group:
        parts += ["--group", group]
    parts += ["--phase", phase, *_track_flags(tracks)]
    if succeeds:
        parts += ["--succeeds", succeeds]
    return command(ledger, *parts)


def _always(_ctx: dict) -> bool:
    return True


class CommandTemplate(NamedTuple):
    pattern: str | None
    when: Callable[[dict], bool] = _always
    when_text: str = ""


def _decision_context(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict,
                      done: list[dict]) -> dict:
    ctx = {"ledger": ledger, "rounds": rounds, "findings": findings, "facts": facts, "done": done,
           "tail": None, "status": None, "group_state": None, "open_round": None, "unhandled": [],
           "impl": [], "covered": [], "fixed": [], "open_gaps": [], "fixed_gaps": [],
           "open_findings": [], "export_blockers": None, "already_exported": False}
    if not rounds:
        return ctx
    tail = max((r.get("openSeq", 0), r["group"]) for r in rounds)[1]
    status = group_status_data(rounds, findings, tail)
    ctx.update(tail=tail, status=status, group_state=status["state"],
               open_round=next((r for r in rounds if not r.get("closed")), None),
               unhandled=unhandled_fail_rounds(tail, rounds, findings, done, facts))
    ctx["fixed"] = [f for f in findings if f.get("group") == tail and f["status"] == "fixed"]
    ctx["impl"] = sorted(
        [f for f in ctx["fixed"] if f["source"] == "impl-drift" and later_closed_round(rounds, tail, f) is not None],
        key=lambda f: f.get("fixedSeq", 0),
    )
    ctx["covered"] = [f for f in ctx["impl"]
                       if _finding_conclusion(f, later_closed_round(rounds, tail, f), facts)]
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


def _no_group(ctx: dict) -> bool:
    return not ctx["rounds"]


def _round_is_open(ctx: dict) -> bool:
    return ctx["open_round"] is not None


def _needs_triage(ctx: dict) -> bool:
    return bool(ctx["unhandled"] or ctx["export_blockers"])


def _needs_verify(ctx: dict) -> bool:
    return bool(ctx["impl"])


def _has_open_plan_gap(ctx: dict) -> bool:
    return bool(ctx["open_gaps"])


def _needs_plan_recheck(ctx: dict) -> bool:
    return bool(ctx["fixed_gaps"] or
                (ctx["group_state"] == "plan-open" and ctx["status"]["codeRounds"] == 0))


def _is_capped(ctx: dict) -> bool:
    return bool(ctx["status"]["capReached"])


def _has_open_finding(ctx: dict) -> bool:
    return bool(ctx["open_findings"])


def _has_fixed_finding(ctx: dict) -> bool:
    return bool(ctx["fixed"])


def _plan_passed(ctx: dict) -> bool:
    return ctx["group_state"] == "plan-pass"


def _is_not_converged(ctx: dict) -> bool:
    return not ctx["status"]["converged"]


def _is_converged_unexported(ctx: dict) -> bool:
    return bool(ctx["status"]["converged"] and not ctx["export_blockers"]
                and not ctx["already_exported"])


def _is_exported(ctx: dict) -> bool:
    return bool(ctx["status"]["converged"] and not ctx["export_blockers"]
                and ctx["already_exported"])


def _has_pending_triage_candidate(ctx: dict) -> bool:
    return bool(ctx.get("pending_candidates"))


def _has_covered_finding(ctx: dict) -> bool:
    return bool(ctx["covered"])


def _covered_verdict_is_pass(ctx: dict) -> bool:
    finding = ctx["covered"][0]
    round_ = later_closed_round(ctx["rounds"], ctx["tail"], finding)
    return _finding_conclusion(finding, round_, ctx["facts"]) == "PASS"


def _covered_reopen_needs_cut(ctx: dict) -> bool:
    return ctx["covered"][0].get("reopens", 0) + 1 >= REOPEN_ROOT_CUT


def _has_uncovered_finding(ctx: dict) -> bool:
    return bool(ctx["impl"] and not ctx["covered"])


def _control_finding(ctx: dict) -> bool:
    return ctx["open_findings"][0].get("class") == "control"


def _template_command(ledger: Path, template: CommandTemplate, ctx: dict) -> str | None:
    if template.pattern is None:
        return None
    values = {
        "tail": ctx.get("tail") or "<group>",
        "blocked_group": ctx.get("template_group") or ctx.get("tail") or "<group>",
        "finding": ctx.get("template_finding") or "<id>",
        "round": ctx.get("template_round") or "<round>",
        "phase": ctx.get("template_phase") or "<phase>",
        "candidate": ctx.get("template_candidate") or "<下一条>",
        "rerun_tracks": ctx.get("rerun_tracks") or '--track "Track A" --track "Track C"',
        "fresh_group": _fresh_group(ctx["rounds"], ctx["tail"]) if ctx.get("tail") else "<new-group>",
    }
    parts = []
    for part in shlex.split(template.pattern):
        if part == "{rerun_tracks}":
            parts.extend(shlex.split(values["rerun_tracks"]))
            continue
        for key, value in values.items():
            if key != "rerun_tracks":
                part = part.replace("{" + key + "}", str(value))
        parts.append(part)
    for index, part in enumerate(parts[:-1]):
        if part == "--track":
            parts[index + 1] = f'"{parts[index + 1]}"'
    return command(ledger, *parts)


def _commands_for(ledger: Path, templates: tuple[CommandTemplate, ...], ctx: dict,
                  first_only: bool = False) -> list[str] | str | None:
    result = []
    for template in templates:
        if not template.when(ctx):
            continue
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
        ctx.update(offending=offending, pending_candidates=pending,
                   template_round=offending["round"], template_phase=offending["phase"],
                   rerun_tracks=" ".join(f'--track "{track}"'
                                          for track in default_tracks(offending["phase"], ctx["rounds"])[0]))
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


def _triage_reason(ctx: dict) -> str:
    if ctx.get("export_gate_blocked"):
        return ctx["export_blockers"]["reason"]
    return f"round {ctx['offending']['round']} did not pass and has no triage record"


def _triage_alternatives(ctx: dict) -> list[str]:
    return _commands_for(ctx["ledger"], _row_by_name("needs-triage").alternatives_template, ctx)  # type: ignore[return-value]


def _triage_extra(ctx: dict) -> dict:
    if ctx["export_blockers"] and not ctx["unhandled"]:
        return {"candidates": ctx["export_blockers"].get("candidates", [])}
    return {"candidates": [{"index": index, **candidate}
                            for index, candidate in ctx["pending_candidates"]]}


def _verify_next(ctx: dict) -> str | None:
    if not ctx["covered"]:
        return None
    finding = ctx["covered"][0]
    ctx["template_finding"] = finding["id"]
    templates = _row_by_name("needs-verify").next_template
    return _commands_for(ctx["ledger"], templates, ctx, first_only=True)  # type: ignore[return-value]


def _verify_alternatives(ctx: dict) -> list[str]:
    if ctx["covered"]:
        return []
    ctx["template_finding"] = ctx["impl"][0]["id"]
    return _commands_for(ctx["ledger"], _row_by_name("needs-verify").alternatives_template, ctx)  # type: ignore[return-value]


def _verify_reason(ctx: dict) -> str:
    if not ctx["covered"]:
        return f"round after {ctx['impl'][0]['id']} has no per-finding conclusion"
    finding = ctx["covered"][0]
    verdict = _finding_conclusion(finding, later_closed_round(ctx["rounds"], ctx["tail"], finding), ctx["facts"])
    return "closure concluded PASS" if verdict == "PASS" else f"closure concluded {verdict}"


def _finding_template(ctx: dict, field: str) -> None:
    ctx["template_finding"] = ctx[field][0]["id"]


def _no_group_reason(_ctx: dict) -> str:
    return "no review group yet"


def _round_open_reason(_ctx: dict) -> str:
    return "round still open; record every track"


def _plan_fixing_reason(_ctx: dict) -> str:
    return "a plan gap is still open"


def _plan_recheck_reason(_ctx: dict) -> str:
    return "the plan must pass before code"


def _capped_reason(_ctx: dict) -> str:
    return "code round cap reached"


def _fixing_reason(_ctx: dict) -> str:
    return "an accepted finding is open"


def _closure_reason(_ctx: dict) -> str:
    return "verify the fixed finding in a closure round"


def _plan_pass_reason(_ctx: dict) -> str:
    return "the plan passed; review the code"


def _complete_reason(ctx: dict) -> str:
    return "a fresh group must confirm convergence" if ctx["status"]["complete"] else "the group has not converged"


def _converged_reason(_ctx: dict) -> str:
    return "converged; export review evidence"


def _exported_reason(_ctx: dict) -> str:
    return "review evidence already exported"


def _detail_missing(ctx: dict) -> dict:
    return {"missing": [label for label, track in ctx["open_round"]["tracks"].items()
                         if track.get("verdict") is None]}


def _detail_row3(ctx: dict) -> dict:
    return _triage_extra(ctx)


def _fresh_group_template(ctx: dict) -> None:
    ctx["template_phase"] = "initial"
    ctx["rerun_tracks"] = " ".join(f'--track "{track}"'
                                    for track in default_tracks("initial", ctx["rounds"])[0])


def _render_row(row: Situation, ctx: dict) -> dict:
    next_step = row.render_next(ctx)
    alternatives = row.render_alternatives(ctx)
    details = row.extra(ctx)
    result = {"state": row.name, "groupState": ctx["group_state"], "group": ctx["tail"],
              "next": next_step, "alternatives": alternatives}
    if "missing" in details:
        result["missing"] = details["missing"]
    result["reason"] = row.reason(ctx)
    result["candidates"] = details.get("candidates", [])
    result.update({key: value for key, value in details.items() if key not in result})
    return result


def _open_tracks_initial(ctx: dict) -> None:
    ctx["rerun_tracks"] = '--track "Track A" --track "Track C"'


def _open_tracks_plan(ctx: dict) -> None:
    ctx["rerun_tracks"] = '--track "Track C"'


def _open_tracks_closure(ctx: dict) -> None:
    ctx["rerun_tracks"] = '--track "Closure"'


def _next_no_group(ctx: dict) -> str | None:
    ctx["template_phase"] = "initial"
    _open_tracks_initial(ctx)
    return _commands_for(ctx["ledger"], _row_by_name("no-group").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _alternatives_no_group(ctx: dict) -> list[str]:
    return _commands_for(ctx["ledger"], _row_by_name("no-group").alternatives_template, ctx)  # type: ignore[return-value]


def _next_open_round(ctx: dict) -> str | None:
    return _commands_for(ctx["ledger"], _row_by_name("round-open").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_triage(ctx: dict) -> str | None:
    _triage_context(ctx)
    return _commands_for(ctx["ledger"], _row_by_name("needs-triage").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_plan_fixing(ctx: dict) -> str | None:
    _finding_template(ctx, "open_gaps")
    return _commands_for(ctx["ledger"], _row_by_name("plan-fixing").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _alternatives_plan_fixing(ctx: dict) -> list[str]:
    _finding_template(ctx, "open_gaps")
    return _commands_for(ctx["ledger"], _row_by_name("plan-fixing").alternatives_template, ctx)  # type: ignore[return-value]


def _next_plan_recheck(ctx: dict) -> str | None:
    ctx["template_phase"] = "plan"
    _open_tracks_plan(ctx)
    return _commands_for(ctx["ledger"], _row_by_name("plan-recheck").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_capped(ctx: dict) -> str | None:
    _fresh_group_template(ctx)
    return _commands_for(ctx["ledger"], _row_by_name("capped").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_fixing(ctx: dict) -> str | None:
    _finding_template(ctx, "open_findings")
    return _commands_for(ctx["ledger"], _row_by_name("fixing").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _alternatives_fixing(ctx: dict) -> list[str]:
    _finding_template(ctx, "open_findings")
    return _commands_for(ctx["ledger"], _row_by_name("fixing").alternatives_template, ctx)  # type: ignore[return-value]


def _next_closure(ctx: dict) -> str | None:
    _finding_template(ctx, "fixed")
    ctx["template_phase"] = "finding-closure"
    _open_tracks_closure(ctx)
    return _commands_for(ctx["ledger"], _row_by_name("needs-closure").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_plan_pass(ctx: dict) -> str | None:
    ctx["template_phase"] = "initial"
    ctx["rerun_tracks"] = " ".join(f'--track "{track}"'
                                    for track in default_tracks("initial", ctx["rounds"])[0])
    return _commands_for(ctx["ledger"], _row_by_name("plan-pass").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_complete(ctx: dict) -> str | None:
    _fresh_group_template(ctx)
    return _commands_for(ctx["ledger"], _row_by_name("complete").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_converged(ctx: dict) -> str | None:
    return _commands_for(ctx["ledger"], _row_by_name("converged").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _next_exported(ctx: dict) -> str | None:
    return _commands_for(ctx["ledger"], _row_by_name("exported").next_template, ctx, first_only=True)  # type: ignore[return-value]


def _alternatives_triage(ctx: dict) -> list[str]:
    _triage_context(ctx)
    return _triage_alternatives(ctx)


def _alternatives_verify(ctx: dict) -> list[str]:
    return _verify_alternatives(ctx)


def _reason_triage(ctx: dict) -> str:
    _triage_context(ctx)
    return _triage_reason(ctx)


def _export_gate_blocked(ctx: dict) -> bool:
    return bool(ctx.get("export_gate_blocked"))


def _export_gate_candidate(ctx: dict) -> bool:
    return _export_gate_blocked(ctx) and bool(ctx.get("pending_candidates"))


def _export_gate_manual(ctx: dict) -> bool:
    return _export_gate_blocked(ctx) and not ctx.get("pending_candidates")


def _normal_triage(ctx: dict) -> bool:
    return not _export_gate_blocked(ctx)


def _pending(ctx: dict) -> bool:
    return _normal_triage(ctx) and bool(ctx.get("pending_candidates"))


def _manual(ctx: dict) -> bool:
    return _normal_triage(ctx) and not ctx.get("pending_candidates")


def _covered(ctx: dict) -> bool:
    return bool(ctx["covered"])


def _uncovered(ctx: dict) -> bool:
    return bool(ctx["impl"] and not ctx["covered"])


def _covered_pass(ctx: dict) -> bool:
    return _covered(ctx) and _covered_verdict_is_pass(ctx)


def _covered_nonpass(ctx: dict) -> bool:
    return _covered(ctx) and not _covered_verdict_is_pass(ctx)


def _control(ctx: dict) -> bool:
    return bool(ctx["open_findings"] and _control_finding(ctx))


def _no_cut(ctx: dict) -> bool:
    return _covered_nonpass(ctx) and not _covered_reopen_needs_cut(ctx)


def _with_cut(ctx: dict) -> bool:
    return _covered_nonpass(ctx) and _covered_reopen_needs_cut(ctx)


def _edge(target: str, label: str, channel: str = "direct", **options) -> SituationEdge:
    return SituationEdge(target, label, channel=channel, **options)


STATE_TABLE = (
    Situation(1, "no-group", "无组", _no_group, "没有审阅轮次",
              _next_no_group, _alternatives_no_group, _no_group_reason,
              (_edge("round-open", "open（A/C，可加 Safety；或 plan）", target_phases=("initial", "plan"),
                     main=True, main_target_phases=("initial",), channel="cross"),),
              "main", "未开始",
              next_template=(CommandTemplate('open --phase initial --track "Track A" --track "Track C"'),),
              alternatives_template=(CommandTemplate('open --phase initial --track "Track A" --track "Track C" --track Safety'),
                                     CommandTemplate('open --phase plan --track "Track C"'))),
    Situation(2, "round-open", "轮次进行中", _round_is_open, "存在未关闭轮",
              _next_open_round, lambda ctx: [], _round_open_reason,
              (_edge("round-open", "record（还有轨未回）", "loop"),
               _edge("needs-triage", "最后一轨 record，非 PASS", "cross", main=True,
                     source_phases=FULL_SCOPE_PHASES, main_source_phases=("initial", "terminal-final")),
               _edge("needs-verify", "closure 轮关闭", main=True, source_phases=("finding-closure",),
                     main_source_phases=("finding-closure",)),
               _edge("complete", "全范围轮 PASS，无未决 finding", "outer-right",
                     source_phases=FULL_SCOPE_PHASES),
               _edge("fixing", "record（接替组仍有未决 finding）", "inner-right",
                     source_phases=("initial", "terminal-final")),
               _edge("converged", "最后一轨 record（本组接替完成组且未提出 design finding）", "outer-right",
                     source_phases=("initial", "terminal-final", "finding-closure")),
               _edge("plan-pass", "plan 轮 PASS", source_phases=("plan",))),
              "main", "审阅中",
              nodes=(DiagramNode("ro-initial", "初审中", "main", ("initial", "terminal-final")),
                     DiagramNode("ro-closure", "复审中", "main", ("finding-closure",)),
                     DiagramNode("ro-plan", "方案审阅中", "plan", ("plan",))),
              next_template=(CommandTemplate('record --report <报告>'),), extra=_detail_missing),
    Situation(3, "needs-triage", "待分诊", _needs_triage, "有未分诊的非 PASS 全范围轮，或导出链上有阻塞轮",
              _next_triage, _alternatives_triage, _reason_triage,
              (_edge("fixing", "triage add（impl-drift）", main=True),
               _edge("plan-fixing", "triage add（plan-gap）", "cross"),
               _edge("complete", "triage done（候选不成立）", "left-gap"),
               _edge("round-open", "证据不足，同 phase 重跑", "return-left",
                     target_phases=FULL_SCOPE_PHASES)),
              "main", "修复中",
              next_template=(CommandTemplate('triage add --group {blocked_group} --round {round} --candidate {candidate} --severity <P0|P1|P2>', _export_gate_candidate, "导出链阻塞且有候选"),
                             CommandTemplate('triage add --group {blocked_group} --round {round} --summary <summary> --severity <P?>', _export_gate_manual, "导出链阻塞且无候选"),
                             CommandTemplate('triage add --group {tail} --round {round} --candidate {candidate} --severity <P0|P1|P2>', _pending, "本组有候选"),
                             CommandTemplate('triage add --group {tail} --round {round} --summary <summary> --severity <P?>', _manual, "本组无待登记候选")),
              alternatives_template=(CommandTemplate('triage done --group {blocked_group} --round {round} --reason <原因>', _export_gate_blocked, "导出链阻塞"),
                                     CommandTemplate('triage done --group {tail} --round {round} --reason <原因>', _normal_triage, "非导出链阻塞时，本组候选不成立"),
                                     CommandTemplate('open --group {tail} --phase {phase} {rerun_tracks}', _normal_triage, "非导出链阻塞且证据不足时同 phase 重跑")),
              extra=_detail_row3),
    Situation(4, "needs-verify", "待核实", _needs_verify, "fixed 的 impl-drift finding 有后续已关闭轮",
              _verify_next, _verify_alternatives, _verify_reason,
              (_edge("complete", "verify（该条 PASS，且无其他未决）", main=True),
               _edge("converged", "verify（接替组最后一条，且无其他未决）", "outer-right"),
               _edge("fixing", "reopen（该条 FAIL/UNCERTAIN）", "return"),
               _edge("capped", "reopen / verify 后已达 5 个代码轮", "cross")),
              "main", "修复中",
              next_template=(CommandTemplate('triage verify --id {finding}', _covered_pass, "结论 PASS"),
                             CommandTemplate('triage reopen --id {finding}', _no_cut, "结论 FAIL/UNCERTAIN"),
                             CommandTemplate('triage reopen --id {finding} --root-cut <一句话>', _with_cut, "第二次 reopen"),
                             CommandTemplate(None, _uncovered, "缺逐条结论")),
              alternatives_template=(CommandTemplate('triage verify --id {finding}', _uncovered),
                                     CommandTemplate('triage reopen --id {finding}', _uncovered),
                                     CommandTemplate('open --phase finding-closure --track "Closure"', _uncovered))),
    Situation(5, "plan-fixing", "方案修订中", _has_open_plan_gap, "存在 open 的 plan-gap",
              _next_plan_fixing, _alternatives_plan_fixing,
              _plan_fixing_reason, (_edge("plan-recheck", "triage fixed --commit"),), "plan", "修复中",
              next_template=(CommandTemplate('triage fixed --id {finding} --commit <修复提交>'),),
              alternatives_template=(CommandTemplate('triage downgrade --id {finding} --reason <原因>'),)),
    Situation(6, "plan-recheck", "待方案复审", _needs_plan_recheck, "plan-gap 已 fixed，或 plan 尚未通过且没有代码轮",
              _next_plan_recheck, lambda ctx: [], _plan_recheck_reason,
              (_edge("round-open", "open --phase plan", "return-left", target_phases=("plan",)),),
              "plan", "修复中",
              next_template=(CommandTemplate('open --group {tail} --phase plan --track "Track C"'),)),
    Situation(7, "capped", "封顶", _is_capped, "code-closed 且代码轮达到 5 轮、仍未完成",
              _next_capped, lambda ctx: [], _capped_reason,
              (_edge("round-open", "open --succeeds（新组，未决 finding 迁入）", "return-right",
                     target_phases=("initial",), badge="封顶接替"),),
              "cap", "修复中",
              next_template=(CommandTemplate('open --group {fresh_group} --phase initial {rerun_tracks} --succeeds {tail}'),)),
    Situation(8, "fixing", "修复中", _has_open_finding, "存在 open finding",
              _next_fixing, _alternatives_fixing, _fixing_reason,
              (_edge("needs-closure", "triage fixed --commit", main=True),
               _edge("complete", "fixed --self-verified / downgrade（最后一条）", "left-gap")),
              "main", "修复中",
              next_template=(CommandTemplate('triage fixed --id {finding} --commit <修复提交>'),),
              alternatives_template=(CommandTemplate('triage fixed --id {finding} --commit <修复提交> --self-verified', _control, "仅 control finding"),
                                     CommandTemplate('triage downgrade --id {finding} --reason <原因>'),
                                     CommandTemplate('triage add --summary <summary> --severity <P?>'))),
    Situation(9, "needs-closure", "待复审", _has_fixed_finding, "存在 fixed finding，且没有后续已关闭轮",
              _next_closure, lambda ctx: [], _closure_reason,
              (_edge("round-open", "open --phase finding-closure", main=True,
                     target_phases=("finding-closure",), main_target_phases=("finding-closure",)),),
              "main", "修复中",
              next_template=(CommandTemplate('open --phase finding-closure --track "Closure"'),)),
    Situation(10, "plan-pass", "方案通过", _plan_passed, "plan 已通过且尚无代码轮",
              _next_plan_pass, lambda ctx: [], _plan_pass_reason,
              (_edge("round-open", "open（initial）", "cross", target_phases=("initial",)),),
              "plan", "方案已通过",
              next_template=(CommandTemplate('open --phase initial {rerun_tracks}'),)),
    Situation(11, "complete", "组完成", _is_not_converged, "组已完成，或前述优先局面均不成立且尚未收敛",
              _next_complete, lambda ctx: [], _complete_reason,
              (_edge("round-open", "open --succeeds（新组全范围确认）", "return-right", main=True,
                     target_phases=("initial",), main_target_phases=("initial",), badge="新组确认"),),
              "main", "待新组确认",
              next_template=(CommandTemplate('open --group {fresh_group} --phase initial {rerun_tracks} --succeeds {tail}'),)),
    Situation(12, "converged", "已收敛", _is_converged_unexported, "已收敛、导出门槛通过且尚未导出",
              _next_converged, lambda ctx: _commands_for(ctx["ledger"], _row_by_name("converged").alternatives_template, ctx),
              _converged_reason,
              (_edge("exported", "export --apply（链上 FAIL 轮都有分诊记录）", main=True),),
              "main", "已通过",
              next_template=(CommandTemplate('export --apply'),),
              alternatives_template=(CommandTemplate('export'),)),
    Situation(13, "exported", "已导出", _is_exported, "审阅证据已导出",
              _next_exported, lambda ctx: [], _exported_reason, (), "main", "已通过",
              next_template=(CommandTemplate(None),)),
)

SITUATIONS = {row.name: (row.label, row.row) for row in STATE_TABLE}
SITUATION_EDGES = tuple((row.name, edge.target, edge.label)
                        for row in STATE_TABLE for edge in row.edges)


def _row_by_name(name: str) -> Situation:
    return next(row for row in STATE_TABLE if row.name == name)


def _display_nodes(row: Situation) -> tuple[DiagramNode, ...]:
    return row.nodes or (DiagramNode(row.name, row.label, row.column),)


def review_workflow() -> dict:
    """State and board projections of the one executable situation table."""
    situations = [{"name": row.name, "label": row.label, "row": row.row,
                   "column": row.column, "status": row.board_status} for row in STATE_TABLE]
    nodes = []
    variants = {}
    for row in STATE_TABLE:
        rendered = []
        for node in _display_nodes(row):
            value = {"name": node.name, "label": node.label, "row": row.row, "state": row.name,
                     "status": row.board_status, "column": node.column, "phases": list(node.phases)}
            nodes.append(value)
            rendered.append(value)
        variants[row.name] = rendered
    edges: dict[tuple, dict] = {}
    for row in STATE_TABLE:
        for edge in row.edges:
            source_nodes = [node for node in variants[row.name]
                            if not edge.source_phases or not node["phases"]
                            or set(edge.source_phases) & set(node["phases"])]
            target_nodes = [node for node in variants[edge.target]
                            if not edge.target_phases or not node["phases"]
                            or set(edge.target_phases) & set(node["phases"])]
            if row.name == edge.target == "round-open":
                pairs = [(node, node) for node in source_nodes if any(t["name"] == node["name"] for t in target_nodes)]
            else:
                pairs = [(source, target) for source in source_nodes for target in target_nodes]
            for source, target in pairs:
                is_main = edge.main and bool((not edge.main_source_phases or not source["phases"]
                                              or set(edge.main_source_phases) & set(source["phases"]))
                               and (not edge.main_target_phases or not target["phases"]
                                    or set(edge.main_target_phases) & set(target["phases"])))
                route = edge.channel
                if route == "return":
                    route = ("return-left" if source["column"] == "main" and target["column"] == "plan"
                             else "return-right" if (target["column"] == "cap"
                                                       or source["column"] == target["column"] == "main")
                             else "return-inner")
                key = (source["name"], target["name"], row.name, edge.target, edge.label)
                edges[key] = {"source": source["name"], "target": target["name"],
                              "source_state": row.name, "target_state": edge.target,
                              "label": edge.label, "channel": route, "main": is_main,
                              "badge": edge.badge}
    return {"situations": situations, "edges": [list(edge) for edge in SITUATION_EDGES],
            "display_nodes": nodes, "display_edges": list(edges.values())}


def _pattern_text(templates: tuple[CommandTemplate, ...]) -> str:
    rows = []
    for template in templates:
        if template.pattern is None:
            text = "`null`"
        else:
            text = f"`{template.pattern}`"
        if template.when_text:
            text = f"{template.when_text}：{text}"
        rows.append(text)
    return "；".join(rows) or "—"


def render_spec_table() -> str:
    lines = ["| # | 局面 | 判定条件 | next 模板 | alternatives 模板 | 可能的出边 | 图列 |",
             "|---:|---|---|---|---|---|---|"]
    for row in STATE_TABLE:
        outgoing = "；".join(
            f"`{row.name} → {edge.target}` {edge.label}（{edge.channel}）" for edge in row.edges
        ) or "—"
        lines.append(f"| {row.row} | `{row.name}`（{row.label}） | `{row.condition.__name__}`：{row.condition_text} "
                     f"| {_pattern_text(row.next_template)} | {_pattern_text(row.alternatives_template)} "
                     f"| {outgoing} | {row.column} |")
    return "\n".join(lines)


def sync_spec_markdown(path: str | Path, check_only: bool = False) -> bool:
    target = Path(path)
    content = target.read_text(encoding="utf-8")
    start, end = content.find(STATE_TABLE_BEGIN), content.find(STATE_TABLE_END)
    if start == -1 or end < start:
        raise ValueError(f"{target} 缺少状态表标记 {STATE_TABLE_BEGIN} ... {STATE_TABLE_END}")
    block = f"{STATE_TABLE_BEGIN}\n{render_spec_table()}\n{STATE_TABLE_END}"
    updated = content[:start] + block + content[end + len(STATE_TABLE_END):]
    if check_only:
        return updated == content
    if updated != content:
        target.write_text(updated, encoding="utf-8")
    return True


def _derive_next(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict, done: list[dict]) -> dict:
    """Evaluate the ordered declarative table; the first matching condition wins."""
    ctx = _decision_context(ledger, rounds, findings, facts, done)
    for row in STATE_TABLE:
        if row.condition(ctx):
            return _render_row(row, ctx)
    raise AssertionError("review state table has no matching row")


def derive_next(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict, done: list[dict]) -> dict:
    """The state table, plus leftover report candidates that do not gate the next step."""
    decision = _derive_next(ledger, rounds, findings, facts, done)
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
        if not pending or not any(finding_round_key(f) == key for f in findings):
            continue
        if not decision.get("candidates"):
            decision["candidates"] = [{"index": index, **candidate} for index, candidate in pending]
        alternatives = decision.setdefault("alternatives", [])
        for index, _candidate in pending:
            add = command(ledger, "triage", "add", "--group", tail, "--round", str(round_["round"]),
                          "--candidate", str(index), "--severity", "<P0|P1|P2>")
            if add not in alternatives:
                alternatives.append(add)
        break
    return decision


def group_status_data(rounds: list[dict], findings: list[dict], group: str) -> dict:
    """In-memory twin of group_status for the pure table function."""
    class _View:
        def __init__(self) -> None:
            self.rounds, self.findings = rounds, findings

        def _status(self, current: str, chain: bool = True, cache: dict | None = None) -> dict:
            cache = cache or {}
            if chain and current in cache:
                return cache[current]
            rows = _ordered([r for r in self.rounds if r["group"] == current])
            if not rows:
                raise ValueError(f"group {current} has no rounds")
            owned = [f for f in self.findings if f.get("group") == current]
            closed = [r for r in rows if r["closed"]]
            open_round = next((r for r in rows if not r["closed"]), None)
            code_rounds = sum(1 for r in rows if r["phase"] != "plan")
            plan_passed = any(r["phase"] == "plan" and overall(r["tracks"]) == "PASS" for r in closed)
            unresolved = [f["id"] for f in owned if blocking(f)]
            gaps = [f["id"] for f in owned if f["source"] == "plan-gap" and blocking(f)]
            reasons: list[str] = []
            if open_round:
                reasons.append("a round is still open")
            if not code_rounds:
                reasons.append("no code round yet")
            if unresolved:
                reasons.append(f"findings not verified or downgraded: {', '.join(unresolved)}")
            if closed:
                last = max(closed, key=lambda r: r.get("closeSeq", 0))
                fresh = [f["id"] for f in owned
                         if f["class"] == "design" and f["status"] != "downgraded"
                         and (f.get("ledger"), f.get("round")) == (last.get("ledger"), last["round"])]
                if fresh:
                    reasons.append(f"the last round raised new design findings: {', '.join(fresh)}")
            complete = not reasons
            predecessors = sorted({r["succeeds"] for r in rows if r.get("succeeds")})
            raised = [f["id"] for f in owned
                      if f["class"] == "design" and f["status"] != "downgraded" and "from" not in f]
            converged = bool(chain and complete and predecessors and not raised
                             and all(self._status(p, False, cache)["complete"] for p in predecessors))
            if open_round:
                value = "plan-open" if open_round["phase"] == "plan" else "code-open"
            elif gaps:
                value = "plan-open"
            elif not code_rounds:
                value = "plan-pass" if plan_passed else "plan-open"
            elif converged:
                value = "converged"
            else:
                value = "code-closed"
            capped = value == "code-closed" and not complete and code_rounds >= CODE_ROUND_CAP
            result = {
                "group": current, "state": value, "complete": complete, "converged": converged,
                "capReached": capped, "reasons": reasons, "planRounds": len(rows) - code_rounds,
                "codeRounds": code_rounds,
                "findings": {s: sum(1 for f in owned if f["status"] == s) for s in FINDING_STATES},
                "succeeds": predecessors, "raisedDesignFindings": raised,
                "nextAction": _action_for(value, complete, capped, unresolved, predecessors, raised, current),
                "_rounds": rows, "_findings": owned,
            }
            if chain:
                cache[current] = result
            return result

    view = _View()
    return view._status(group)


def _fresh_group(rounds: list[dict], current: str) -> str:
    numbers = [int(match.group(1)) for r in rounds if (match := re.fullmatch(r"g(\d+)", r["group"]))]
    return f"g{max(numbers, default=0) + 1}" if numbers else f"{current}-next"


def export_blockers(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict,
                    done: list[dict], tail: str) -> dict | None:
    """Row 12 gate: every closed non-PASS code round on the chain has a triage record."""
    for group in reversed(chain_groups(rounds, tail)):
        rows = _ordered([r for r in rounds if r["group"] == group])
        for round_ in rows:
            if not round_.get("closed") or round_["phase"] not in FULL_SCOPE_PHASES:
                continue
            if round_["phase"] == "plan" or overall(round_["tracks"]) == "PASS":
                continue
            if _handled_round(round_, rows, findings, done):
                continue
            candidates = facts.get(round_key(round_), {}).get("candidates") or []
            registered = {(f.get("ledger"), f.get("round"), f.get("candidate")) for f in findings}
            pending = [(i, c) for i, c in enumerate(candidates, start=1)
                       if (round_.get("ledger"), round_["round"], i) not in registered]
            next_step = (
                command(ledger, "triage", "add", "--group", group, "--round", str(round_["round"]),
                        "--candidate", str(pending[0][0]), "--severity", "<P0|P1|P2>")
                if pending else command(ledger, "triage", "add", "--group", group, "--round",
                                       str(round_["round"]), "--summary", "<summary>", "--severity", "<P?>")
            )
            return {
                "state": "needs-triage", "groupState": group_status_data(rounds, findings, tail)["state"],
                "group": tail, "next": next_step,
                "alternatives": [command(ledger, "triage", "done", "--group", group, "--round",
                                         str(round_["round"]), "--reason", "<原因>")],
                "reason": f"round {round_['round']} of {group} failed without a triage record",
                "candidates": [{"index": i, **c} for i, c in pending],
            }
    return None


def latest_code_round(rounds: list[dict], group: str) -> dict:
    code = [r for r in rounds if r["group"] == group and r["phase"] != "plan" and r.get("closed")]
    if not code:
        raise ValueError(f"group {group} has no closed code round")
    return max(code, key=lambda r: r.get("openSeq", 0))


def round_reviewed_head(round_: dict) -> str:
    heads = {track["reviewedHead"] for track in round_["tracks"].values()
             if isinstance(track.get("reviewedHead"), str)}
    if len(heads) == 1:
        return heads.pop()
    raise ValueError("cannot derive one reviewed head from the latest code round; each track must report a reviewed-head header")


def artifact_reference(ledger: Path) -> str:
    return review_home_ref(ledger.resolve())


def evidence_records(ledger: Path, group: str, round_: dict) -> list[dict]:
    tickets = ledger_tickets(ledger)
    if not tickets:
        raise ValueError("ledger has no registered tickets; recreate it with --ticket <Ticket>")
    revision = round_reviewed_head(round_)
    artifact = artifact_reference(ledger)
    return [
        {"kind": "review", "ticket": ticket, "environment": "local", "revision": revision,
         "artifact": artifact, "conclusion": "supporting",
         "reviewGroup": group, "reviewRound": round_["round"]}
        for ticket in tickets
    ]


def _package_records(ledger: Path) -> dict:
    package = ledger_package(ledger)
    if package is None:
        raise ValueError("ledger has no Package header; review evidence needs the package")
    state_file = package / ".impl-package" / "state.json"
    if not state_file.is_file():
        return {}
    try:
        state = json.loads(state_file.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return state.get("evidenceIndex") if isinstance(state, dict) else {}


def exported(ledger: Path, group: str, rounds: list[dict]) -> bool:
    try:
        latest = latest_code_round(rounds, group)
        records = evidence_records(ledger, group, latest)
    except ValueError:
        return False
    index = _package_records(ledger)
    by_ticket = {record["ticket"]: record for record in records}
    for ticket, wanted in by_ticket.items():
        existing = index.get(f"review:{ticket}") if isinstance(index, dict) else None
        if not isinstance(existing, list) or not any(
            isinstance(row, dict)
            and row.get("kind") == "review"
            and row.get("artifact") == wanted["artifact"]
            and row.get("reviewGroup") == wanted["reviewGroup"]
            and row.get("reviewRound") == wanted["reviewRound"]
            and row.get("revision") == wanted["revision"]
            for row in existing
        ):
            return False
    return True


def find_impl_package_state() -> Path | None:
    for parent in SCRIPT.parents:
        for candidate in (
            parent / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "impl_package_state.py",
            parent / "scripts" / "impl_package_state.py",
        ):
            if candidate.is_file():
                return candidate
    return None


def apply_evidence(ledger: Path, records: list[dict]) -> dict:
    package = ledger_package(ledger)
    state_cli = find_impl_package_state()
    if package is None or state_cli is None:
        raise ValueError("cannot locate impl_package_state.py for --apply")
    result = subprocess.run(
        [sys.executable, str(state_cli), "--package", str(package), "evidence", "add"],
        input=json.dumps(records, ensure_ascii=False), capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"evidence add failed: {result.stderr.strip() or result.stdout.strip()}")
    try:
        return json.JSONDecoder().raw_decode(result.stdout.lstrip())[0]
    except json.JSONDecodeError:
        return {"raw": result.stdout.strip()}


# --- payload --------------------------------------------------------------------

def payload(ledger_path: Path, **extra) -> dict:
    rounds, findings = all_rounds(ledger_path), [f for _, _, f in all_findings(ledger_path)]
    decision = derive_next(ledger_path, rounds, findings,
                           build_report_facts(ledger_path, rounds), triage_done_rows(ledger_path))
    return {**decision, **{k: v for k, v in extra.items() if not k.startswith("_")}}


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


# --- commands -------------------------------------------------------------------

def current_open(state: dict, group: str | None = None) -> dict:
    rounds = state["rounds"]
    if not rounds or rounds[-1]["closed"]:
        raise ValueError("no open round; run `open` first")
    if group is not None and rounds[-1]["group"] != group:
        raise ValueError(f"the open round belongs to group {rounds[-1]['group']}, not {group}")
    return rounds[-1]


def check_predecessor(ledger: Path, group: str, predecessor: str) -> None:
    if predecessor == group:
        raise ValueError("a group cannot succeed itself")
    if group_rounds(ledger, group):
        raise ValueError("--succeeds belongs on the first round of a fresh group")
    previous = group_status(ledger, predecessor)
    if not (previous["complete"] or previous["capReached"]):
        raise ValueError(
            f"predecessor group {predecessor} is {previous['state']}; a fresh group follows a complete group or one at the code-round cap"
        )
    rounds = all_rounds(ledger)
    leftovers = unhandled_fail_rounds(predecessor, rounds, [f for _, _, f in all_findings(ledger)],
                                      triage_done_rows(ledger), build_report_facts(ledger, rounds))
    if leftovers:
        round_ = max(leftovers, key=lambda r: r.get("closeSeq", 0))
        raise ValueError(
            f"group {predecessor} still has an untriaged FAIL round ({round_['round']}); "
            "triage it with `triage add` or `triage done` before starting a fresh group"
        )


def take_over(ledger: Path, predecessor: str, group: str) -> list[str]:
    moved: list[str] = []
    for path, state in sibling_states(ledger):
        changed = False
        for finding in state["findings"]:
            if finding["group"] == predecessor and blocking(finding):
                finding["group"], finding["from"] = group, predecessor
                moved.append(finding["id"])
                changed = True
        if changed:
            save(path, state)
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
            f"或换新组 `review_rounds.py open --ledger \"{ledger}\" --group <new-group> --phase <phase> "
            f'--track "<track>" --succeeds {group}`'
        )


def default_phase(ledger: Path, group: str) -> str:
    try:
        status = group_status(ledger, group)
    except ValueError:
        return "initial"
    if any(f["source"] == "plan-gap" and f["status"] == "fixed" for _, _, f in group_findings(ledger, group)):
        return "plan"
    if status["state"] == "plan-open" and status["codeRounds"] == 0:
        return "plan"
    if any(f["status"] == "fixed" for _, _, f in group_findings(ledger, group)):
        return "finding-closure"
    return "initial"


def open_round(args: argparse.Namespace) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    path = state_path(ledger)
    state = load(path)
    if state["rounds"] and not state["rounds"][-1]["closed"]:
        raise ValueError(f"round {state['rounds'][-1]['round']} is still open; record every track first")
    tail = latest_group(ledger)
    group = args.group
    if group is None:
        if tail is None:
            group = "g1"
        else:
            status = group_status(ledger, tail)
            group = _fresh_group(all_rounds(ledger), tail) if (status["complete"] or status["capReached"]) else tail
    check_group_owner(ledger, group)
    succeeds = args.succeeds
    if succeeds is None and not group_rounds(ledger, group) and tail and group != tail:
        previous = group_status(ledger, tail)
        if previous["complete"] or previous["capReached"]:
            succeeds = tail
    phase = args.phase or default_phase(ledger, group)
    tracks: dict = {}
    labels = args.track or default_tracks(phase, all_rounds(ledger))[0]
    for spec in labels:
        label, _, leaf = spec.partition("=")
        label = label.strip()
        if not label or label in tracks:
            raise ValueError(f"empty or duplicate track: {spec!r}")
        tracks[label] = {"leaf": leaf.strip() or None, "verdict": None, "report": None}
    is_plan = phase == "plan"
    used = rounds_used(ledger, group, is_plan)
    warnings: list[str] = []
    if is_plan:
        streak = plan_streak(ledger, group)
        if streak + 1 >= PLAN_WARN_ROUND:
            warnings.append(
                f"plan round {streak + 1} of group {group} since its last passed plan round: check whether the review is stuck in local detail and whether the requirement can be narrowed at its root"
            )
    else:
        if used >= CODE_ROUND_CAP:
            raise ValueError(f"group {group} has used {used} code rounds (cap {CODE_ROUND_CAP}); open the next round with a fresh group id (--succeeds)")
        existing = group_rounds(ledger, group)
        gaps = [f["id"] for _, _, f in group_findings(ledger, group) if f["source"] == "plan-gap" and blocking(f)]
        if gaps:
            raise ValueError(f"plan gaps are still open ({', '.join(gaps)}); revise the plan and verify it in a plan round first")
        if any(r["phase"] == "plan" for r in existing) and not any(
            r["phase"] == "plan" and r["closed"] and overall(r["tracks"]) == "PASS" for r in existing
        ):
            raise ValueError(f"group {group} has no plan round closed with PASS; the plan must pass before code is reviewed")
    taken: list[str] = []
    if succeeds:
        check_predecessor(ledger, group, succeeds)
        depth = chain_depth(ledger, succeeds) + 1
        if depth >= GROUP_CHAIN_WARN:
            warnings.append(
                f"{depth} fresh groups in a row have not converged: stop and decide whether the requirement can be cut near its root, or ask the Owner"
            )
        taken = take_over(ledger, succeeds, group)
        state = load(path)
    round_ = {
        "round": len(state["rounds"]) + 1,
        "ledger": ledger.name,
        "group": group,
        "groupRound": used + 1,
        "phase": phase,
        "tracks": tracks,
        "closed": False,
        "openSeq": next_seq(ledger),
    }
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


def record(args: argparse.Namespace) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    path = state_path(ledger)
    state = load(path)
    round_ = current_open(state, args.group)
    report = resolve_report_path(ledger, args.report)
    header = read_report_header(report)
    report_track = header["review-track"]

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
    parsed = parse_findings_section(report.read_text(encoding="utf-8-sig"), label)
    track.update(verdict=header["verdict"], report=artifact_reference_for(ledger, report),
                 reviewedHead=header["reviewed-head"], reviewRun=header["review-run"],
                 candidates=parsed["candidates"], conclusions=parsed["conclusions"])
    save(path, state)
    extra = {"round": round_["round"], "group": round_["group"], "track": report_track,
             "verdict": header["verdict"],
             "pending": [name for name, value in round_["tracks"].items() if value["verdict"] is None]}
    if not extra["pending"]:
        extra["closed"] = close_round(ledger, state, round_)
    return emit(payload(ledger, **extra))


def artifact_reference_for(ledger: Path, path: Path) -> str:
    resolved = path.resolve()
    if resolved.is_relative_to(review_home()):
        return review_home_ref(resolved)
    package = ledger_package(ledger)
    if package is not None and resolved.is_relative_to(package):
        return resolved.relative_to(package).as_posix()
    return str(resolved)


def verify_plan_gaps(ledger: Path, round_: dict) -> list[str]:
    verified: list[str] = []
    for path, state in sibling_states(ledger):
        changed = False
        for finding in state["findings"]:
            if (finding["group"] == round_["group"] and finding["source"] == "plan-gap"
                    and finding["status"] == "fixed"
                    and finding.get("fixedSeq", 0) < round_.get("openSeq", 0)):
                finding["status"] = "verified"
                verified.append(finding["id"])
                changed = True
        if changed:
            save(path, state)
    return verified


def close_round(ledger: Path, state: dict, round_: dict) -> dict:
    round_["closed"] = True
    round_["closeSeq"] = next_seq(ledger)
    save(state_path(ledger), state)
    verified = verify_plan_gaps(ledger, round_) if round_["phase"] == "plan" and overall(round_["tracks"]) == "PASS" else []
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


def close(args: argparse.Namespace) -> int:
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
    return emit(payload(ledger, **close_round(ledger, state, round_)))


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


def triage(args: argparse.Namespace) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    group = require_latest_group(ledger, args.group)
    action = args.action
    if action == "done":
        if not (args.reason and args.reason.strip()):
            raise ValueError("triage done needs --reason")
        round_ = (target_round_for_add(ledger, group) if args.round is None else
                  next((r for r in group_rounds(ledger, group) if r["round"] == args.round and r["closed"]), None))
        if round_ is None:
            raise ValueError(f"round {args.round} of group {group} is not a closed round")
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
            if args.round is not None:
                round_ = next((r for r in group_rounds(ledger, group)
                               if r["round"] == args.round and r["closed"]), None)
                if round_ is None:
                    raise ValueError(f"round {args.round} of group {group} is not a closed round")
            else:
                round_ = target_round_for_add(ledger, group)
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
            round_ = target_round_for_add(ledger, group) if args.round is None else next(
                (r for r in group_rounds(ledger, group) if r["round"] == args.round and r["closed"]), None)
            if round_ is None:
                raise ValueError(f"round {args.round} of group {group} is not a closed round")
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
    if action == "fixed":
        if finding["status"] != "open":
            raise ValueError(f"{finding['id']} is {finding['status']}; only an open finding can be marked fixed")
        if not (args.commit and args.commit.strip()):
            raise ValueError("fixed needs --commit")
        finding["fixCommit"] = args.commit.strip()
        if args.self_verified:
            if finding["class"] != "control":
                raise ValueError("--self-verified is only for control-type findings; design-type fixes are verified by the group")
            finding["status"], finding["selfVerified"] = "verified", True
        else:
            finding["status"] = "fixed"
        finding["fixedSeq"] = next_seq(ledger)
    elif action == "verify":
        if finding["status"] != "fixed":
            raise ValueError(f"{finding['id']} is {finding['status']}; verify only a fixed finding")
        if args.round is not None:
            round_ = next((r for r in group_rounds(ledger, group)
                           if r["round"] == args.round and r["closed"]), None)
            if round_ is None:
                raise ValueError(f"round {args.round} of group {group} is not a closed round")
        else:
            round_ = latest_closed_round(ledger, group)
            if round_.get("closeSeq", 0) <= finding.get("fixedSeq", 0):
                round_ = round_after_fix(ledger, group, finding)
        if round_.get("closeSeq", 0) <= finding["fixedSeq"]:
            raise ValueError(f"round {round_['round']} closed before {finding['id']} was fixed; verify in a later round")
        finding["status"] = "verified"
    elif action == "reopen":
        if finding["status"] not in ("fixed", "verified"):
            raise ValueError(f"{finding['id']} is {finding['status']}; only a fixed finding can be reopened")
        reopens = finding["reopens"] + 1
        if reopens >= REOPEN_ROOT_CUT and not (args.root_cut and args.root_cut.strip()):
            raise ValueError(
                f"{finding['id']} would be reopened {reopens} times; state first whether the requirement can be cut at its root (--root-cut '<one sentence>')"
            )
        finding["reopens"], finding["status"] = reopens, "open"
        if args.root_cut and args.root_cut.strip():
            finding["rootCut"] = args.root_cut.strip()
    elif action == "reclassify":
        changes = {k: v for k, v in (("source", args.source), ("class", args.klass),
                                     ("severity", args.severity), ("track", args.track)) if v}
        if args.ticket is not None:
            changes["tickets"] = args.ticket
        if not changes:
            raise ValueError("reclassify needs at least one of --source, --class, --severity, --track, --ticket")
        if finding["status"] == "verified" and finding.get("selfVerified") and changes.get("class") == "design":
            raise ValueError(f"{finding['id']} was self-verified as control; reopen it before reclassifying to design")
        finding.setdefault("reclassified", []).append({k: finding.get(k) for k in changes})
        finding.update(changes)
    elif action == "downgrade":
        if finding["status"] == "downgraded":
            raise ValueError(f"{finding['id']} is already downgraded")
        if not (args.reason and args.reason.strip()):
            raise ValueError("downgrade needs --reason")
        finding["status"], finding["downgradeReason"] = "downgraded", args.reason.strip()
    save(path, state)
    return emit(payload(ledger, **finding))


def export(args: argparse.Namespace) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    rounds, findings = all_rounds(ledger), [f for _, _, f in all_findings(ledger)]
    tail = require_latest_group(ledger, None)
    status = group_status_data(rounds, findings, tail)
    if not status["converged"]:
        reason = "; ".join(status["reasons"]) or "group is not converged"
        raise ValueError(f"group {tail} is not converged: {reason}")
    blocked = export_blockers(ledger, rounds, findings, build_report_facts(ledger, rounds),
                              triage_done_rows(ledger), tail)
    if blocked:
        raise ValueError(blocked["reason"])
    latest = latest_code_round(rounds, tail)
    records = evidence_records(ledger, tail, latest)
    extra = {"group": tail, "round": latest["round"], "records": records}
    if args.apply:
        extra["applied"] = apply_evidence(ledger, records)
    return emit(payload(ledger, **extra))


def status(args: argparse.Namespace) -> int:
    ledger = validate_ledger_path(args.ledger, args.package)
    if not all_rounds(ledger):
        return emit(payload(ledger))
    group = require_latest_group(ledger, args.group)
    summary = group_status(ledger, group)
    summary["groupState"] = summary.pop("state")
    return emit(payload(ledger, **summary))


def sync_spec(args: argparse.Namespace) -> int:
    if not sync_spec_markdown(args.sync_md, args.check):
        print(f"review_rounds: {args.sync_md} 中的状态表已过时", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--package", type=Path, help="validate a package-local ledger path")
        p.add_argument("--ledger", required=True)
        return p

    p = common(sub.add_parser("open", help="open a round; group/phase/succeeds/track default from state"))
    p.add_argument("--group", help="default: current group, or a fresh group when it is complete")
    p.add_argument("--phase", choices=PHASES, help="default: plan, finding-closure or initial from state")
    p.add_argument("--succeeds", help="first round of a fresh group: the group it re-reviews")
    p.add_argument("--track", action="append", help="`Track A` or `Track A=<subagent_type>`; repeat per track")
    p.set_defaults(handler=open_round)

    p = common(sub.add_parser("record", help="record one track's return in the open round"))
    p.add_argument("--group", help="optional: must be the open round's group")
    p.add_argument("--track", help="optional: read from the report header and, if passed, must agree")
    p.add_argument("--verdict", choices=VERDICTS, help="optional: read from the report header and, if passed, must agree")
    p.add_argument("--report", required=True, help="the track's report artifact path")
    p.set_defaults(handler=record)

    p = common(sub.add_parser("close", help="idempotent alias: the last record already closes the round"))
    p.add_argument("--group", help="optional: must be the open round's group")
    p.set_defaults(handler=close)

    p = common(sub.add_parser("triage", help="record and track the group's accepted findings"))
    p.add_argument("action", choices=("add", "fixed", "verify", "reopen", "reclassify", "downgrade", "done"))
    p.add_argument("--group", help="default: the current review group")
    p.add_argument("--id", help="add: optional explicit id (default F<n>); others: the finding to change")
    p.add_argument("--round", type=int, help="closed round of this ledger; default: the unhandled or latest closed round")
    p.add_argument("--source", choices=SOURCES)
    p.add_argument("--class", dest="klass", choices=CLASSES)
    p.add_argument("--severity", choices=SEVERITIES)
    p.add_argument("--summary")
    p.add_argument("--ticket", action="append", help="owning ticket; repeat for multiple tickets")
    p.add_argument("--commit")
    p.add_argument("--self-verified", action="store_true")
    p.add_argument("--root-cut")
    p.add_argument("--reason")
    p.add_argument("--track", help="finding's track; a report header supplies it for --candidate")
    p.add_argument("--candidate", type=int, help="1-based candidate index from the round's ## Findings index")
    p.set_defaults(handler=triage)

    p = common(sub.add_parser("status", help="print the group's state and the next command"))
    p.add_argument("--group", help="default: the current review group")
    p.set_defaults(handler=status)

    p = common(sub.add_parser("export", help="preview or apply review evidence for the converged group"))
    p.add_argument("--apply", action="store_true", help="write the records through evidence add")
    p.set_defaults(handler=export)

    p = sub.add_parser("spec", help="generate or check the review workflow table in Markdown")
    p.add_argument("--sync-md", required=True, help="Markdown file with the marked state table")
    p.add_argument("--check", action="store_true", help="fail when the marked table is stale")
    p.set_defaults(handler=sync_spec)
    return parser


FIX_HINTS = {
    "open": "核对 --group/--phase/--track；组名已被同目录 ledger 使用时回原 ledger 续审",
    "record": "先 open，再用 --report 指向以 verdict/reviewed-head/review-run/review-track 四行开头的报告",
    "close": "最后一轨 record 时已自动关轮；先 record 收齐本轮登记的全部轨",
    "triage": "先 close 一个轮次，再核对 --group/--id 与 finding 参数",
    "export": "收敛且分诊记录齐全后重试",
    "status": "先 open 一个轮次",
}


def _error_state(ledger_value: str | None, package: Path | None) -> tuple[str, str | None]:
    if not ledger_value:
        return "error", None
    try:
        ledger = validate_ledger_path(ledger_value, package)
        decision = payload(ledger)
        return str(decision.get("state")), decision.get("next")
    except (OSError, ValueError):
        return "error", None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        state, next_step = _error_state(getattr(args, "ledger", None), getattr(args, "package", None))
        print(f"{state}: {error}", file=sys.stderr)
        print(f"改正：{next_step or FIX_HINTS.get(args.command, '按 status 的 next 字段重试')}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
