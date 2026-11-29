#!/usr/bin/env python3
"""Track do-review rounds beside the canonical, package-external ledger.

`open` registers the tracks a round runs; `record` stores each track's return and
closes the round when the last track returns. `triage` records accepted findings and
their lifecycle; `export` writes review evidence for the converged group.

Every command prints `state`, `next` (one complete executable command) and
`alternatives`. `next` comes from the ordered state table in
docs/skill-design/review-workflow-state-table-261129.md; the pure function
`derive_next` takes group chain, rounds, findings and report candidates and returns
that decision. Errors print `<state>: <reason>` and `改正：<command>` on stderr.

The only ledger is the package-external review directory; round counts are shared by
every ledger in that directory. A group stops at CODE_ROUND_CAP code rounds and a
fresh group takes over through `open --succeeds`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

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

# Situation names (state-table rows), their Chinese labels and row numbers, and the
# transition edges. `derive_next`, the board and the dev-loop diagram read these.
SITUATIONS = {
    "no-group": ("无组", 1),
    "round-open": ("轮次进行中", 2),
    "needs-triage": ("待分诊", 3),
    "needs-verify": ("待核实", 4),
    "plan-fixing": ("方案修订中", 5),
    "plan-recheck": ("待方案复审", 6),
    "capped": ("封顶", 7),
    "fixing": ("修复中", 8),
    "needs-closure": ("待复审", 9),
    "plan-pass": ("方案通过", 10),
    "complete": ("组完成", 11),
    "converged": ("已收敛", 12),
    "exported": ("已导出", 13),
}
SITUATION_EDGES = (
    ("no-group", "round-open", "open（A/C，可加 Safety；或 plan）"),
    ("round-open", "round-open", "record（还有轨未回）"),
    ("round-open", "needs-triage", "最后一轨 record，非 PASS"),
    ("round-open", "needs-verify", "closure 轮关闭"),
    ("round-open", "complete", "全范围轮 PASS，无未决 finding"),
    ("round-open", "fixing", "record（接替组仍有未决 finding）"),
    ("round-open", "converged", "最后一轨 record（本组接替完成组且未提出 design finding）"),
    ("round-open", "plan-pass", "plan 轮 PASS"),
    ("needs-triage", "fixing", "triage add（impl-drift）"),
    ("needs-triage", "plan-fixing", "triage add（plan-gap）"),
    ("needs-triage", "complete", "triage done（候选不成立）"),
    ("needs-triage", "round-open", "证据不足，同 phase 重跑"),
    ("fixing", "needs-closure", "triage fixed --commit"),
    ("fixing", "complete", "fixed --self-verified / downgrade（最后一条）"),
    ("needs-closure", "round-open", "open --phase finding-closure"),
    ("needs-verify", "complete", "verify（该条 PASS，且无其他未决）"),
    ("needs-verify", "converged", "verify（接替组最后一条，且无其他未决）"),
    ("needs-verify", "fixing", "reopen（该条 FAIL/UNCERTAIN）"),
    ("needs-verify", "capped", "reopen / verify 后已达 5 个代码轮"),
    ("plan-fixing", "plan-recheck", "triage fixed --commit"),
    ("plan-recheck", "round-open", "open --phase plan"),
    ("plan-pass", "round-open", "open（initial）"),
    ("capped", "round-open", "open --succeeds（新组，未决 finding 迁入）"),
    ("complete", "round-open", "open --succeeds（新组全范围确认）"),
    ("converged", "exported", "export --apply（链上 FAIL 轮都有分诊记录）"),
)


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
        return f'"{value}"' if (" " in value or "\t" in value) else value

    return " ".join([quote(Path(sys.executable).as_posix()), quote(SCRIPT.as_posix()),
                     *parts, "--ledger", f'"{ledger.as_posix()}"'])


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


def _derive_next(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict, done: list[dict]) -> dict:
    """The ordered state table: first matching row wins. No filesystem access."""
    if not rounds:
        tracks, alternatives, _ = default_tracks("initial", rounds)
        return {
            "state": "no-group",
            "groupState": None,
            "group": None,
            "next": _open_command(ledger, "initial", tracks),
            "alternatives": [
                _open_command(ledger, "initial", tracks + ["Safety"]),
                _open_command(ledger, "plan", ["Track C"]),
            ],
            "reason": "no review group yet",
            "candidates": [],
        }
    tail = max(((r.get("openSeq", 0), r["group"]) for r in rounds))[1]
    status = group_status_data(rounds, findings, tail)
    group_state = status["state"]
    group_rounds_ = status["_rounds"]

    # 2. an open round
    open_round = next((r for r in rounds if not r.get("closed")), None)
    if open_round:
        missing = [label for label, t in open_round["tracks"].items() if t.get("verdict") is None]
        return {"state": "round-open", "groupState": group_state, "group": tail,
                "next": command(ledger, "record", "--report", "<报告>"),
                "alternatives": [], "missing": missing,
                "reason": "round still open; record every track", "candidates": []}

    # 3. an unhandled non-PASS full-scope round in the tail group
    unhandled = unhandled_fail_rounds(tail, rounds, findings, done, facts)
    if unhandled:
        offending = max(unhandled, key=lambda r: r.get("closeSeq", 0))
        candidates = facts.get(round_key(offending), {}).get("candidates") or []
        registered = {(f.get("ledger"), f.get("round"), f.get("candidate")) for f in findings}
        pending = [(index, candidate) for index, candidate in enumerate(candidates, start=1)
                   if (offending.get("ledger"), offending["round"], index) not in registered]
        if pending:
            index, candidate = pending[0]
            next_step = command(ledger, "triage", "add", "--group", tail, "--round", str(offending["round"]),
                                "--candidate", str(index), "--severity", "<P0|P1|P2>")
        else:
            next_step = command(ledger, "triage", "add", "--group", tail, "--round", str(offending["round"]),
                                "--summary", "<summary>", "--severity", "<P?>")
        rerun = _open_command(ledger, offending["phase"],
                              default_tracks(offending["phase"], rounds)[0], group=tail)
        return {
            "state": "needs-triage", "groupState": group_state, "group": tail, "next": next_step,
            "alternatives": [command(ledger, "triage", "done", "--group", tail, "--round",
                                     str(offending["round"]), "--reason", "<原因>"), rerun],
            "reason": f"round {offending['round']} did not pass and has no triage record",
            "candidates": [{"index": index, **candidate} for index, candidate in pending],
        }

    # 4. a fixed impl-drift finding already covered by a later closed round
    fixed = [f for f in findings if f.get("group") == tail and f["status"] == "fixed"]
    impl = sorted(
        [f for f in fixed if f["source"] == "impl-drift" and later_closed_round(rounds, tail, f) is not None],
        key=lambda f: f.get("fixedSeq", 0),
    )
    covered = [f for f in impl if _finding_conclusion(f, later_closed_round(rounds, tail, f), facts)]
    if covered:
        finding = covered[0]
        verdict = _finding_conclusion(finding, later_closed_round(rounds, tail, finding), facts)
        if verdict == "PASS":
            return {"state": "needs-verify", "groupState": group_state, "group": tail,
                    "next": command(ledger, "triage", "verify", "--id", finding["id"]),
                    "alternatives": [], "reason": "closure concluded PASS", "candidates": []}
        parts = ["triage", "reopen", "--id", finding["id"]]
        if finding.get("reopens", 0) + 1 >= REOPEN_ROOT_CUT:
            parts += ["--root-cut", "<一句话>"]
        return {"state": "needs-verify", "groupState": group_state, "group": tail, "next": command(ledger, *parts),
                "alternatives": [], "reason": f"closure concluded {verdict}", "candidates": []}
    if impl:
        finding = impl[0]
        return {
            "state": "needs-verify", "groupState": group_state, "group": tail, "next": None,
            "alternatives": [
                command(ledger, "triage", "verify", "--id", finding["id"]),
                command(ledger, "triage", "reopen", "--id", finding["id"]),
                _open_command(ledger, "finding-closure", ["Closure"]),
            ],
            "reason": f"round after {finding['id']} has no per-finding conclusion",
            "candidates": [],
        }

    # 5. an open plan-gap
    open_gaps = [f for f in findings
                 if f.get("group") == tail and f["status"] == "open" and f["source"] == "plan-gap"]
    if open_gaps:
        finding = open_gaps[0]
        return {
            "state": "plan-fixing", "groupState": group_state, "group": tail, "next": _fixed_command(ledger, finding),
            "alternatives": [command(ledger, "triage", "downgrade", "--id", finding["id"], "--reason", "<原因>")],
            "reason": "a plan gap is still open", "candidates": [],
        }

    # 6. a fixed plan-gap, or plan-open with no code round
    fixed_gaps = [f for f in findings
                  if f.get("group") == tail and f["status"] == "fixed" and f["source"] == "plan-gap"]
    if fixed_gaps or (group_state == "plan-open" and status["codeRounds"] == 0):
        tracks = default_tracks("plan", rounds)[0]
        return {"state": "plan-recheck", "groupState": group_state, "group": tail,
                "next": _open_command(ledger, "plan", tracks),
                "alternatives": [], "reason": "the plan must pass before code", "candidates": []}

    # 7. code round cap reached
    if status["capReached"]:
        tracks = default_tracks("initial", rounds)[0]
        return {"state": "capped", "groupState": group_state, "group": tail,
                "next": _open_command(ledger, "initial", tracks, group=_fresh_group(rounds, tail), succeeds=tail),
                "alternatives": [], "reason": "code round cap reached", "candidates": []}

    # 8. an open finding
    open_findings = [f for f in findings if f.get("group") == tail and f["status"] == "open"]
    if open_findings:
        finding = open_findings[0]
        alternatives = []
        if finding.get("class") == "control":
            alternatives.append(command(ledger, "triage", "fixed", "--id", finding["id"],
                                        "--commit", "<修复提交>", "--self-verified"))
        alternatives += [
            command(ledger, "triage", "downgrade", "--id", finding["id"], "--reason", "<原因>"),
            command(ledger, "triage", "add", "--summary", "<summary>", "--severity", "<P?>"),
        ]
        return {"state": "fixing", "groupState": group_state, "group": tail, "next": _fixed_command(ledger, finding),
                "alternatives": alternatives, "reason": "an accepted finding is open", "candidates": []}

    # 9. a fixed finding without a later closed round
    if fixed:
        return {"state": "needs-closure", "groupState": group_state, "group": tail,
                "next": _open_command(ledger, "finding-closure", ["Closure"]),
                "alternatives": [], "reason": "verify the fixed finding in a closure round", "candidates": []}

    # 10. plan passed, no code round yet
    if group_state == "plan-pass":
        return {"state": "plan-pass", "groupState": group_state, "group": tail,
                "next": _open_command(ledger, "initial", default_tracks("initial", rounds)[0]),
                "alternatives": [], "reason": "the plan passed; review the code", "candidates": []}

    # 11. complete but not converged
    if status["complete"] and not status["converged"]:
        return {"state": "complete", "groupState": group_state, "group": tail,
                "next": _open_command(ledger, "initial", default_tracks("initial", rounds)[0],
                                      group=_fresh_group(rounds, tail), succeeds=tail),
                "alternatives": [], "reason": "a fresh group must confirm convergence", "candidates": []}

    # 12/13. converged: export gate and idempotent export
    if status["converged"]:
        blocked = export_blockers(ledger, rounds, findings, facts, done, tail)
        if blocked:
            return blocked
        if exported(ledger, tail, rounds):
            return {"state": "exported", "groupState": group_state, "group": tail, "next": None, "alternatives": [],
                    "reason": "review evidence already exported", "candidates": []}
        return {"state": "converged", "groupState": group_state, "group": tail,
                "next": command(ledger, "export", "--apply"),
                "alternatives": [command(ledger, "export")],
                "reason": "converged; export review evidence", "candidates": []}

    # The group raised design findings; another fresh group confirms.
    return {"state": "complete", "groupState": group_state, "group": tail,
            "next": _open_command(ledger, "initial", default_tracks("initial", rounds)[0],
                                  group=_fresh_group(rounds, tail), succeeds=tail),
            "alternatives": [], "reason": "the group has not converged", "candidates": []}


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
