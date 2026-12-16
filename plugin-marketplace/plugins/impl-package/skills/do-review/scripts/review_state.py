"""Ledger IO and pure review group state derivation."""

from __future__ import annotations

import json
import os
import re
from itertools import combinations
from pathlib import Path

from review_ledger import is_terminal_ledger, ledger_header_value, resolve_review_home_ref
from review_rules import (
    CODE_ROUND_CAP,
    FINDING_STATES,
    FULL_SCOPE_PHASES,
    REOPEN_ROOT_CUT,
    TRACK_DEFAULTS,
    TRACK_OPTIONAL,
    VERDICTS,
)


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
    return group_status_data(rounds, findings, group, triage_done_rows(ledger))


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
    """The newest group this ledger opened."""
    groups = [(r.get("openSeq", 0), r["group"]) for r in load(state_path(ledger))["rounds"]]
    return max(groups)[1] if groups else None


def chain_view(ledger: Path) -> tuple[list[dict], list[dict], list[dict]]:
    """Rounds, findings and triage-done rows of this ledger: everything its group chains hold."""
    state = load(state_path(ledger))
    return state["rounds"], state["findings"], state["triageDone"]


def chain_groups(rounds: list[dict], tail: str) -> list[str]:
    """Tail group and every group it succeeds, deepest first."""
    result, current, seen = [], tail, set()
    while current and current not in seen:
        seen.add(current)
        result.append(current)
        owner = next((r["succeeds"] for r in rounds if r["group"] == current and r.get("succeeds")), None)
        current = owner
    return result


def default_tracks(phase: str, rounds: list[dict]) -> tuple[list[str], list[list[str]], str]:
    """(next tracks, alternatives, note) for a phase per the declared track defaults."""
    if phase in ("plan", "finding-closure"):
        return list(TRACK_DEFAULTS[phase]), [], ""
    if phase in TRACK_OPTIONAL:
        base, optional = list(TRACK_DEFAULTS[phase]), TRACK_OPTIONAL[phase]
        variants = [base + list(extra) for size in range(1, len(optional) + 1)
                    for extra in combinations(optional, size)]
        return base, variants, "附加轨按本次 diff 判断"
    prior = [r for r in rounds if r["phase"] == "initial"]
    prior.sort(key=lambda r: r.get("openSeq", 0))
    safety = bool(prior and any("Safety" in label for label in prior[-1]["tracks"]))
    base = list(TRACK_DEFAULTS["initial"])
    if safety:
        return base + ["Safety"], [base], ""
    return base, [base + ["Safety"]], ""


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
    return parse_report_header(report.read_text(encoding="utf-8-sig"), report)


def ledger_review_head(ledger: Path) -> str | None:
    """The ledger header's fixed comparison head; None when the ledger does not record one."""
    return ledger_header_value(ledger, "Resolved head SHA") if ledger.is_file() else None


def expected_round_identity(ledger: Path, round_: dict) -> tuple[str, str | None]:
    """(expected ReviewRun ID, expected comparison head) fixed for one round."""
    return round_.get("reviewRun") or ledger.stem, round_.get("comparisonHead") or ledger_review_head(ledger)


def parse_report_header(text: str, report: Path) -> dict[str, str]:
    lines = text.lstrip("﻿").splitlines()[:4]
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
    """Read the `## Findings` index after the four-line header."""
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


def handled_round(round_: dict, group_rounds_: list[dict], findings: list[dict], done: list[dict]) -> bool:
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
    return [
        r for r in rows
        if r.get("closed") and r["phase"] in FULL_SCOPE_PHASES and overall(r["tracks"]) != "PASS"
        and not handled_round(r, rows, findings, done)
    ]


def later_closed_round(rounds: list[dict], group: str, finding: dict) -> dict | None:
    after = [
        r for r in rounds
        if r["group"] == group and r.get("closed") and r.get("closeSeq", 0) > finding.get("fixedSeq", 0)
    ]
    return max(after, key=lambda r: r.get("closeSeq", 0)) if after else None


def finding_conclusion(finding: dict, round_: dict, facts: dict) -> str | None:
    return (facts.get(round_key(round_), {}).get("conclusions") or {}).get(finding["id"])


def full_scope_phase(ledger: Path) -> str:
    """The phase of a full-scope round on this ledger (first round, fresh group, cap successor)."""
    if ledger.is_file() and ledger_header_value(ledger, "Topic") is not None:
        return "topic"
    return "terminal-final" if is_terminal_ledger(ledger) else "initial"


def default_phase(ledger: Path, group: str) -> str:
    try:
        status = group_status(ledger, group)
    except ValueError:
        return full_scope_phase(ledger)
    if any(f["source"] == "plan-gap" and f["status"] == "fixed" for _, _, f in group_findings(ledger, group)):
        return "plan"
    if status["state"] == "plan-open" and status["codeRounds"] == 0:
        return "plan"
    if any(f["status"] == "fixed" for _, _, f in group_findings(ledger, group)):
        return "finding-closure"
    return full_scope_phase(ledger)


def plan_cleared(rows: list[dict], owned: list[dict]) -> bool:
    """A plan round passed, or every plan gap the group raised was downgraded."""
    gaps = [f for f in owned if f["source"] == "plan-gap"]
    return (any(r["phase"] == "plan" and r["closed"] and overall(r["tracks"]) == "PASS" for r in rows)
            or bool(gaps) and all(f["status"] == "downgraded" for f in gaps))


def group_status_data(rounds: list[dict], findings: list[dict], group: str, done: list[dict] | None = None) -> dict:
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
            needs_triage = bool(any(r["phase"] == "topic" for r in rows) and unhandled_fail_rounds(
                current, self.rounds, self.findings, done or []
            ))
            if needs_triage:
                reasons.append("a full-scope round has not been triaged")
            complete = not reasons
            predecessors = sorted({r["succeeds"] for r in rows if r.get("succeeds")})
            raised = [f["id"] for f in owned
                      if f["class"] == "design" and f["status"] != "downgraded" and "from" not in f]
            converged = bool(chain and complete and (
                any(r["phase"] == "topic" for r in rows)
                or (predecessors and not raised
                    and all(self._status(p, False, cache)["complete"] for p in predecessors))))
            if open_round:
                value = "plan-open" if open_round["phase"] == "plan" else "code-open"
            elif gaps:
                value = "plan-open"
            elif not code_rounds:
                value = "plan-pass" if plan_cleared(rows, owned) else "plan-open"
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
                "nextAction": ("triage the non-PASS full-scope round" if needs_triage and not open_round else
                               _action_for(value, complete, capped, unresolved, predecessors, raised, current)),
                "_rounds": rows, "_findings": owned,
            }
            if chain:
                cache[current] = result
            return result

    view = _View()
    return view._status(group)


def group_numbers(rounds: list[dict]) -> list[int]:
    return [int(match.group(1)) for r in rounds if (match := re.fullmatch(r"g(\d+)", r["group"]))]


def fresh_group(rounds: list[dict], current: str) -> str:
    numbers = group_numbers(rounds)
    return f"g{max(numbers, default=0) + 1}" if numbers else f"{current}-next"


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


def _always(_ctx: dict) -> bool:
    return True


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
    return finding_conclusion(finding, round_, ctx["facts"]) == "PASS"


def _covered_reopen_needs_cut(ctx: dict) -> bool:
    return ctx["covered"][0].get("reopens", 0) + 1 >= REOPEN_ROOT_CUT


def _has_uncovered_finding(ctx: dict) -> bool:
    return bool(ctx["impl"] and not ctx["covered"])


def _control_finding(ctx: dict) -> bool:
    return ctx["open_findings"][0].get("class") == "control"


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


def _plan_gap_can_downgrade(ctx: dict) -> bool:
    cut = ctx['open_gaps'][0].get('rootCut')
    return not isinstance(cut, dict) or cut.get('decision') != 'shrink'


CONDITIONS = {function.__name__: function for function in (
    _always, _no_group, _round_is_open, _needs_triage, _needs_verify, _has_open_plan_gap,
    _needs_plan_recheck, _is_capped, _has_open_finding, _has_fixed_finding,
    _plan_passed, _is_not_converged, _is_converged_unexported, _is_exported,
    _has_pending_triage_candidate, _has_covered_finding, _covered_verdict_is_pass,
    _covered_reopen_needs_cut, _has_uncovered_finding, _control_finding,
    _control, _export_gate_blocked, _export_gate_candidate, _export_gate_manual,
    _normal_triage, _pending, _manual, _covered, _uncovered, _covered_pass,
    _covered_nonpass, _no_cut, _with_cut, _plan_gap_can_downgrade,
)}
