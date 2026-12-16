#!/usr/bin/env python3
"""Track do-review rounds beside the canonical, package-external ledger.

`open` registers the tracks a round runs; `record` stores each track's return and
closes the round when the last track returns. `triage` records accepted findings and
their lifecycle; `export` writes review evidence for the converged group.

Every command prints `state`, `next` (one complete executable command) and
`alternatives`. `derive_next` evaluates the ordered table declared in this module
against the group chain, rounds, findings and report candidates. Errors print
`<state>: <reason>` and `改正：<command>` on stderr.

Ledgers live in the package-external review directory. A group belongs to the ledger
that opened it, and each ledger follows only its own group chains; group names are
unique across the directory. A group stops at CODE_ROUND_CAP code rounds and a
fresh group takes over through `open --succeeds`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from review_commands import close, open_round, record, status, triage
from review_decisions import record_decision, snapshot_decision
from review_export import export_command
from review_next import payload
from review_rules import CLASSES, PHASES, SEVERITIES, SOURCES, VERDICTS
from review_spec import sync_spec_markdown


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
    p.add_argument("--track", action="append", help='`Track A` or `Track A=<subagent_type>`; repeat per track')
    p.add_argument("--reason", help="why this step departs from the suggested next")
    p.add_argument("--override", help='reason to skip ordering-only refusals; recorded in decisions')
    p.set_defaults(handler=open_round)

    p = common(sub.add_parser("record", help="record one track's return in the open round"))
    p.add_argument("--group", help="optional: must be the open round's group")
    p.add_argument("--track", help="optional: read from the report header and, if passed, must agree")
    p.add_argument("--verdict", choices=VERDICTS, help="optional: read from the report header and, if passed, must agree")
    p.add_argument("--report", required=True, help="the track's report artifact path")
    p.add_argument("--stdin", action="store_true", help="write the UTF-8 report from stdin to --report")
    p.add_argument("--override", help='reason to skip ordering-only refusals; recorded in decisions')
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
    p.add_argument("--root-cut", choices=("shrink", "keep"))
    p.add_argument("--root-cut-reason", help="contract basis for keep, or explanation for shrink")
    p.add_argument("--reason")
    p.add_argument("--track", help="finding's track; a report header supplies it for --candidate")
    p.add_argument("--candidate", type=int, help="1-based candidate index from the round's ## Findings index")
    p.set_defaults(handler=triage)

    p = common(sub.add_parser("status", help="print the group's state and the next command"))
    p.add_argument("--group", help="default: the current review group")
    p.set_defaults(handler=status)

    p = common(sub.add_parser("export", help="preview or apply review evidence for the converged group"))
    p.add_argument("--apply", action="store_true", help="write the records through evidence add")
    p.add_argument("--reason", help="with --apply: why this step departs from the suggested next")
    p.add_argument("--override", help='reason to skip convergence/order refusals; recorded in decisions')
    p.add_argument("--freeze-reason", help="with --apply: passed to evidence add when runtime files changed after `gate freeze`")
    p.set_defaults(handler=export_command)

    p = sub.add_parser("spec", help="generate or check the review workflow table in Markdown")
    p.add_argument("--sync-md", required=True, help="Markdown file with the marked state table")
    p.add_argument("--check", action="store_true", help="fail when the marked table is stale")
    p.set_defaults(handler=sync_spec)
    return parser


def sync_spec(args) -> int:
    if not sync_spec_markdown(args.sync_md, args.check):
        print(f"review_rounds: {args.sync_md} 中的状态表已过时", file=sys.stderr)
        return 1
    return 0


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
        from review_ledger import validate_ledger_path
        ledger = validate_ledger_path(ledger_value, package)
        decision = payload(ledger)
        return str(decision.get("state")), decision.get("next")
    except (OSError, ValueError):
        return "error", None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        snapshot = snapshot_decision(args)
        code = args.handler(args)
        if code == 0:
            record_decision(snapshot)
        return code
    except (OSError, ValueError) as error:
        state, next_step = _error_state(getattr(args, "ledger", None), getattr(args, "package", None))
        print(f"{state}: {error}", file=sys.stderr)
        print(f"改正：{next_step or FIX_HINTS.get(args.command, '按 status 的 next 字段重试')}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
