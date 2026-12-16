"""Export gates and review evidence generation."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from review_ledger import ledger_package, ledger_tickets, review_home_ref, validate_ledger_path
from review_rules import FULL_SCOPE_PHASES
from review_state import (
    _ordered,
    build_report_facts,
    chain_groups,
    handled_round,
    group_status_data,
    latest_code_round,
    overall,
    round_reviewed_head,
    round_key,
)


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
    script = Path(__file__).resolve().with_name("review_rounds.py")
    for parent in script.parents:
        for candidate in (
            parent / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "impl_package_state.py",
            parent / "scripts" / "impl_package_state.py",
        ):
            if candidate.is_file():
                return candidate
    return None


def current_package_dir() -> Path | None:
    """The package enclosing the current working directory, if any."""
    directory = Path.cwd().resolve()
    for candidate in (directory, *directory.parents):
        if (candidate / ".impl-package" / "state.json").is_file():
            return candidate
    return None


def apply_evidence(ledger: Path, records: list[dict], package: Path | None = None, freeze_reason: str | None = None) -> dict:
    # The ledger header keeps the package path seen at create time (often another worktree);
    # an explicit --package names the checkout whose state.json should receive the evidence.
    header_package = ledger_package(ledger)
    if package is None:
        cwd_package = current_package_dir()
        if header_package is not None and cwd_package is not None and cwd_package != header_package.resolve():
            from review_next import command
            flags = ["export", "--apply", "--package", str(cwd_package)]
            if freeze_reason:
                flags += ["--freeze-reason", freeze_reason]
            raise ValueError(
                f"当前目录推出的包 {cwd_package} 与 ledger 头 Package {header_package} 不一致；"
                f"不静默改写写入目标，请显式传 --package：{command(ledger, *flags)}"
            )
        package = header_package
    else:
        package = package.resolve()
    if package is not None and not (package / ".impl-package" / "state.json").is_file():
        raise ValueError(f"package state not found at {package}; pass --package <current package dir>")
    state_cli = find_impl_package_state()
    if package is None or state_cli is None:
        raise ValueError("cannot locate impl_package_state.py for --apply")
    result = subprocess.run(
        [sys.executable, str(state_cli), "--package", str(package), "evidence", "add",
         *(["--freeze-reason", freeze_reason] if freeze_reason else [])],
        input=json.dumps(records, ensure_ascii=False), capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"evidence add failed: {result.stderr.strip() or result.stdout.strip()}")
    try:
        return json.JSONDecoder().raw_decode(result.stdout.lstrip())[0]
    except json.JSONDecodeError:
        return {"raw": result.stdout.strip()}


def export_blockers(ledger: Path, rounds: list[dict], findings: list[dict], facts: dict,
                    done: list[dict], tail: str) -> dict | None:
    """Every closed non-PASS code round on the chain has a triage record."""
    for group in reversed(chain_groups(rounds, tail)):
        rows = _ordered([r for r in rounds if r["group"] == group])
        for round_ in rows:
            if not round_.get("closed") or round_["phase"] not in FULL_SCOPE_PHASES:
                continue
            if round_["phase"] == "plan" or overall(round_["tracks"]) == "PASS":
                continue
            if handled_round(round_, rows, findings, done):
                continue
            candidates = facts.get(round_key(round_), {}).get("candidates") or []
            registered = {(f.get("ledger"), f.get("round"), f.get("candidate")) for f in findings}
            pending = [(i, c) for i, c in enumerate(candidates, start=1)
                       if (round_.get("ledger"), round_["round"], i) not in registered]
            from review_next import command
            next_step = (
                command(ledger, "triage", "add", "--group", group, "--round", str(round_["round"]),
                        "--candidate", str(pending[0][0]), "--severity", "<P0|P1|P2>")
                if pending else
                command(ledger, "triage", "add", "--group", group, "--round", str(round_["round"]),
                        "--summary", "<summary>", "--severity", "<P?>")
            )
            return {
                "state": "needs-triage", "groupState": group_status_data(rounds, findings, tail, done)["state"],
                "group": tail, "next": next_step,
                "alternatives": [command(ledger, "triage", "done", "--group", group, "--round",
                                         str(round_["round"]), "--reason", "<原因>")],
                "reason": f"round {round_['round']} of {group} failed without a triage record",
                "candidates": [{"index": i, **c} for i, c in pending],
            }
    return None


def export_command(args) -> int:
    from review_commands import OVERRIDE_HINT, emit, override_reason, payload, require_latest_group
    from review_state import chain_view

    ledger = validate_ledger_path(args.ledger, args.package)
    override = override_reason(getattr(args, "override", None))
    rounds, findings, done = chain_view(ledger)
    tail = require_latest_group(ledger, None)
    status = group_status_data(rounds, findings, tail, done)
    if not status["converged"] and not override:
        reason = "; ".join(status["reasons"]) or "group is not converged"
        raise ValueError(f"group {tail} is not converged: {reason}" + OVERRIDE_HINT)
    blocked = export_blockers(ledger, rounds, findings, build_report_facts(ledger, rounds), done, tail)
    if blocked and not override:
        raise ValueError(blocked["reason"] + OVERRIDE_HINT)
    latest = latest_code_round(rounds, tail)
    records = evidence_records(ledger, tail, latest)
    extra = {"group": tail, "round": latest["round"], "records": records}
    from review_ledger import is_terminal_ledger
    if is_terminal_ledger(ledger):
        extra["notice"] = ("【重要】写 review.terminal_summary 时 Track A 必须是最终 HEAD 上的结果，不能标 reused；"
                           "收敛后若 HEAD 又变了，对修复 diff 做 delta review 并把结果追加到 review.terminal_summary.deltaReviews"
                           "（from/to/artifact/verdict=PASS/reason/judgedBy），或改动大时重启终审。")
    if args.apply:
        extra["applied"] = apply_evidence(ledger, records, args.package, getattr(args, "freeze_reason", None))
    return emit(payload(ledger, **extra))
