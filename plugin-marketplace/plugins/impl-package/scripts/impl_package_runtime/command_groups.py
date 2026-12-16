"""The single grouped CLI registry for the Ticket-first runtime (format 3.7)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import cmd_freeze, cmd_gate, engine, impact, usage_log, walkthrough
from .admission import REVIEW_PHASE_VALUES, REVIEW_TRACK_VALUES

def _situation_footer(package: Path) -> str | None:
    try:
        from .next_engine.engine import status_view

        rendered = status_view(package)
    except Exception:
        return None
    lines = ["[处境]"]
    for partition, key in (("blocking", "blocking"), ("next", "next"),
                           ("alternatives", "alternatives"), ("reminders", "reminders")):
        value = rendered.get(key)
        items = value if isinstance(value, list) else ([value] if isinstance(value, dict) else [])
        lines.append(f"{partition}:")
        lines.extend("  " + json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in items)
        if not items:
            lines.append("  none")
    stages = rendered.get("stages") or []
    if isinstance(stages, list):
        lines.append("stages: " + " ".join(f"{stage.get('id')}={stage.get('status')}" for stage in stages if isinstance(stage, dict)))
    return "\n".join(lines)


def _emit(
    action: Callable[[], dict[str, Any]],
    *,
    package: Path,
    append_situation: bool = False,
    append_situation_on_error: bool = False,
) -> int:
    should_append_situation = False
    try:
        result = action()
    except (engine.StateError, OSError) as exc:
        usage_log.note_error(type(exc).__name__, str(exc))
        print(str(exc), file=sys.stderr)
        should_append_situation = append_situation_on_error
        code = 1
    else:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        should_append_situation = append_situation
        code = 0
    if should_append_situation:
        footer = _situation_footer(package)
        if footer:
            print(footer)
    return code


def _emit_report(package: Path, group: str, args: argparse.Namespace) -> int:
    """Read-only reports with a text/JSON choice and (for preflight) a meaningful exit code."""
    try:
        _resolve_commit_arguments(package, args)
        engine.require_current_format(package)
        if group == "evidence":
            result = impact.evidence_impact(package, args.to, args.judged_by)
            text, code = impact.render_impact(result), 0
        else:
            result = cmd_gate.gate_preflight(package, args.comparison_commit, args.durable_delta, args.no_durable_delta_reason)
            code = 0 if result["ok"] else 1
            text = cmd_gate.render_preflight(result, summary_only=args.summary)
            if args.quiet and not args.summary:
                return code
    except (engine.StateError, OSError) as exc:
        usage_log.note_error(type(exc).__name__, str(exc))
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True) if args.json else text)
    return code


def _expect(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--expect", help="current Ticket state for CAS; default: read the current state")


def retro_parser() -> argparse.ArgumentParser:
    parser = usage_log.UsageArgumentParser(
        prog="impl_package_state.py retro",
        description="Read-only retrospective metrics for the current Attempt: overrides, delta-review size, evidence overrides, CLI rework and closeout duration. --archive writes them to retro-home.",
        epilog="Example:\n  python impl_package_state.py --package docs/implementations/<package> retro --json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--json", action="store_true", help="print the full JSON payload")
    parser.add_argument("--archive", action="store_true", help="write or overwrite the retro-home archive")
    return parser


def run_retro(package: Path, as_json: bool = False, archive: bool = False) -> int:
    from . import retro

    try:
        payload = retro.write_archive(package) if archive else retro.collect(package)
    except (engine.StateError, OSError, ValueError) as exc:
        usage_log.note_error(type(exc).__name__, str(exc))
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else retro.render_text(payload))
    return 0


def _ticket_transition(package: Path, args: argparse.Namespace, target: str) -> dict[str, Any]:
    return engine.command_set_state(
        package, args.id, target, args.expect,
        getattr(args, "revision", None), getattr(args, "environment", None),
        getattr(args, "disposition", None), getattr(args, "successor", None),
        getattr(args, "evidence", None), getattr(args, "revalidation_plan", None),
        getattr(args, "invalidated_by", None), getattr(args, "override", None),
    )


EVIDENCE_ADD_EPILOG = """Every record needs kind, artifact, revision, environment, conclusion; minimum JSON per kind:
  journey-step: {"kind":"journey-step","runId":"r1","journeyId":"J1","stepId":"J1-S1","actor":"<Spec step role name, not 'agent'>","entry":"<Spec step entry>","surface":"page","artifact":"<package-relative file>","revision":"<commit>","environment":"local","conclusion":"supporting"}
  run-setup:    {"kind":"run-setup","runId":"r1","artifact":"<package-relative file>","revision":"<commit>","environment":"local","conclusion":"supporting"}
  suite:        {"kind":"suite","suiteId":"<id>","artifact":"<package-relative file>","revision":"<commit>","environment":"<Spec environment>","conclusion":"supporting"}
  review:       do not hand-write; run `review_rounds.py export --ledger L --apply` after the group converges
  release:      {"kind":"release","artifact":"<package-relative file>","revision":"<commit>","environment":"local","conclusion":"supporting"}
Optional (journey-step): inputRef, outputRef, manualBy, testFile+testCase (R1 only: artifact is component test output), route (R1 text/format | R2 state visibility | R3 causal chain; the re-verification route the controller chose).
A runId covers one Journey and one environment; register a valid run-setup in that environment first. Follow Spec step order. Required journey-step fields: runId, journeyId, stepId, actor (= the Spec step's role), entry, surface. A step that hands off to the next one must carry outputRef. For an inherited step, inputRef must equal the preceding step's outputRef; when starting at an inherited step, match an earlier run's preceding outputRef. Use a fresh business object for each run."""


EVIDENCE_ADD_RULES = """
Screenshots and other raw artifacts (traces, full logs, DB dumps) are never committed: keep them in the git-ignored output/qa/<runId>/ and point artifact at that local path; commit only the walkthrough record.
  journey-step surface=page: artifact is a Playwright trace .zip, or an image (.png/.jpg/.jpeg/.webp) together with manualBy; the file may be a package file or output/qa/<runId>/...
  journey-step surface=file: artifact is the produced file itself (not .md/.txt/.log); no manualBy
  journey-step surface=log: any package file; no manualBy
Artifact paths are relative to the package directory (or start with output/qa/, relative to the main worktree) and the file must already exist."""

TRAIL_APPEND_TERMINAL_SUMMARY = """

Terminal review coverage (written once the final terminal-final review has returned; comparisonHead must be the full current HEAD SHA):
  {"kind":"fact","subject":"attempt","key":"review.terminal_summary","value":{
     "reviewRunId":"<ReviewRun id>","comparisonHead":"<HEAD full SHA>","safetyApplicable":false,
     "architectureApplicable":false,
     "results":[
       {"track":"Track A","verdict":"PASS","reviewedHead":"<HEAD full SHA>","artifact":"review-home:<report>"},
       {"track":"Track C","verdict":"PASS","reviewedHead":"<SHA>","artifact":"review-home:<report>"}]}}
  External artifacts use `review-home:<path relative to the review root>` (state/trail never store absolute paths); legacy package-relative artifacts still validate.
  Gate syntax-checks `review-home:` (relative, no `..`) only and does not require the file; the first four lines below are validated by `record --report` when the round is recorded.
  Each report's first four lines: verdict: PASS / reviewed-head: <SHA> / review-run: <id> / review-track: Track A|B|C|D.
  safetyApplicable=true additionally needs a Track D result; architectureApplicable=true additionally needs a Track B result. Both flags are required booleans. A track reviewed at an older head needs "reused":true and "reuseEvidence":"review-home:<file>" (never Track A).
  After terminal review, runtime fixes can be covered by a chained deltaReviews array instead of a full re-review:
     "deltaReviews":[{"from":"<oldly reviewed HEAD H0>","to":"<fix commit>","artifact":"review-home:<delta report>","verdict":"PASS","reason":"<why this delta covers it>","judgedBy":"<who judged>"}]
  The chain must start at each track's reviewedHead (H0), connect head-to-tail, and end at the current HEAD (or leave only non-runtime drift); from must be an ancestor of to, to an ancestor of HEAD; reason/judgedBy non-empty; artifact uses the same review-home:/package-relative rules. Any gap fails closed."""


FREEZE_REASON_HELP = "required when runtime files changed after `gate freeze`; say why the frozen head is being moved past"


def _parser(group: str) -> argparse.ArgumentParser:
    parser = usage_log.UsageArgumentParser(prog=f"impl_package_state.py --package <package> {group}")
    commands = parser.add_subparsers(dest="command", required=True)
    if group == "package":
        check_spec = commands.add_parser("check-spec", help="validate the 3.7 contract bundle before package initialization")
        check_spec.add_argument("--spec", help="repository-relative Spec path (default: <package>/spec.md)")
        check_spec.add_argument("--acceptance", help="repository-relative acceptance.yaml path (default: same directory as spec.md)")
        commands.add_parser("sync-predecessors", help="re-read 前置包（Predecessors） from the current Plan into state")
        init = commands.add_parser("init", help="initialize a 3.7 package from plan.yaml")
        init.add_argument("--attempt", required=True)
        init.add_argument(
            "--plan", required=True,
            help="plan path relative to the repository root (not the package dir), e.g. docs/.../<package>/plan.yaml",
        )
        archive = commands.add_parser("archive-attempt", help="backfill a frozen Attempt Ticket snapshot")
        archive.add_argument("--attempt", required=True)
        archive.add_argument("--from-revision", required=True)
        status = commands.add_parser(
            "status",
            help="read-only snapshot of the current Attempt: lifecycle, Tickets, evidence coverage",
            description=(
                "Print the current Attempt's validated state as JSON without writing anything. "
                "Use it to see where a package stands. "
                "Unlike `validate`, it skips the contract, Plan and arrival-path findings."
            ),
            epilog="Example:\n  python impl_package_state.py --package docs/implementations/<package> package status",
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        status.add_argument("--commit", help="commit to resolve and report (default: none)")
        validate = commands.add_parser("validate", help="validate state and report contract / arrival-path findings")
        validate.add_argument("--commit")
        commands.add_parser("refresh-progress", help="retired: use `package render --view progress`")
        render = commands.add_parser("render", help="render progress/gate/execution-record Markdown to stdout (read-only)")
        render.add_argument("--view", required=True, choices=["progress", "gate", "execution-record"])
        render.add_argument("--attempt", help="Attempt ID (default: current Attempt)")
        amendment = commands.add_parser("amendment", help="register or confirm a contract amendment")
        amendment_commands = amendment.add_subparsers(dest="amendment_action", required=True)
        add = amendment_commands.add_parser("add", help="register a pending amendment")
        add.add_argument("--id", required=True)
        add.add_argument("--summary", required=True)
        add.add_argument(
            "--affected", action="append", required=True,
            help="changed contract file: decision.md, spec.md, package.yaml, acceptance.yaml or contract-design.yaml; repeat once per file",
        )
        add.add_argument("--artifact", help="package-relative artifact describing the change (default: first --affected)")
        add.add_argument("--tickets", action="append", default=[], help="impacted Ticket ID; repeat once per Ticket")
        add.add_argument(
            "--post-gate", action="store_true",
            help="after a terminal Gate pass: register a wording-only correction (Journey steps, Suites and Rule bindings must stay identical); needs Owner confirm, Gate stays pass",
        )
        supersede = amendment_commands.add_parser("supersede", help="mark a PENDING amendment as covered by a later one")
        supersede.add_argument("--id", required=True, help="PENDING amendment being superseded")
        supersede.add_argument("--by", required=True, help="later amendment that covers it (must list the same contract files)")
        withdraw = amendment_commands.add_parser("withdraw", help="withdraw a PENDING amendment that no longer applies")
        withdraw.add_argument("--id", required=True)
        withdraw.add_argument("--reason", required=True)
        confirm = amendment_commands.add_parser("confirm", help="confirm pending amendments")
        confirm.add_argument("--id", action="append", required=True, help="amendment id; repeat to confirm several")
        confirm.add_argument("--confirmed-by", required=True, help="Owner name, required, e.g. --confirmed-by Owner")
        confirm.add_argument("--confirmed-revision", help="commit the Owner confirmed (default: HEAD)")
    elif group == "ticket":
        for command, target, help_text in (
            ("satisfy", "SATISFIED", "mark a Ticket SATISFIED"),
            ("block", "BLOCKED", "mark a Ticket BLOCKED"),
            ("needs-revalidation", "NEEDS-REVALIDATION", "mark a Ticket NEEDS-REVALIDATION"),
            ("pending", "PENDING", "return a Ticket to PENDING"),
            ("retire", "RETIRED", "mark a Ticket RETIRED"),
        ):
            child = commands.add_parser(command, help=help_text)
            child.set_defaults(target=target)
            child.add_argument("id")
            _expect(child)
            if target == "SATISFIED":
                child.add_argument("--revision", help="commit the evidence is checked against (default: HEAD)")
                child.add_argument("--environment")
                child.add_argument("--override", help='reason to skip ordering-only gaps; recorded as a trail escape')
            elif target == "BLOCKED":
                child.add_argument("--evidence", required=True)
            elif target == "NEEDS-REVALIDATION":
                child.add_argument("--evidence")
                child.add_argument("--invalidated-by", required=True)
            elif target == "PENDING":
                child.add_argument("--revalidation-plan")
            else:
                child.add_argument("--disposition", choices=sorted(engine.DISPOSITIONS), required=True)
                child.add_argument("--evidence", required=True)
                child.add_argument("--successor")
    elif group == "evidence":
        add_evidence = commands.add_parser(
            "add",
            help="add JSON evidence record(s) from stdin",
            description="Add evidence from stdin: one JSON object, a JSON array, or JSON Lines (one record per line). A batch is all-or-nothing; errors name the failing line.",
            epilog=EVIDENCE_ADD_EPILOG + EVIDENCE_ADD_RULES,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        add_evidence.add_argument("--freeze-reason", help=FREEZE_REASON_HELP)
        add_evidence.add_argument("--override", help='reason to skip journey ordering/run-setup gaps for the whole batch; recorded as a trail escape')
        walk = commands.add_parser(
            "from-walkthrough",
            help="build journey-step records for one Journey from the Spec step table and a run's screenshots",
            description=(
                "Read the Spec Journey step table and output/qa/<run>/ screenshots (main worktree) and emit "
                "run-setup + journey-step records (inputRef/outputRef chain and runId prefix filled in). "
                "Prints one JSON object {records: [...]} by default (pipe it to `evidence add` with --no-situation); --apply registers them (same checks as `evidence add`). "
                "Screenshot match: file name starts with <step id> (e.g. J4-S3*.png) or <Sn>* inside the run."
            ),
        )
        walk.add_argument("--journey", required=True, help="Journey id, e.g. J4")
        walk.add_argument("--run", required=True, help="runId = directory name under output/qa/")
        walk.add_argument("--rev", required=True, help="commit the walkthrough ran against")
        walk.add_argument("--walker", default="walker", help="manualBy value (default: walker)")
        walk.add_argument("--environment", default="local")
        walk.add_argument("--skip", action="append", default=[], help="step id to leave out (e.g. a partial FAIL); repeatable")
        walk.add_argument("--setup-artifact", help="run-setup artifact file name inside output/qa/<run>/ (default: first *setup*/*precheck*/*walkthrough* non-image file)")
        walk.add_argument("--apply", action="store_true", help="register the records instead of printing them")
        walk.add_argument("--freeze-reason", help=FREEZE_REASON_HELP)
        check = commands.add_parser(
            "check",
            help="dry-run `evidence add` on a file; writes nothing",
            description=(
                "Run the same validation as `evidence add` against a JSON / JSON Lines file without recording anything. "
                "Use it before `evidence add` to catch a bad artifact path, revision or record shape; errors name the failing line."
            ),
            epilog="Example:\n  python impl_package_state.py --package docs/implementations/<package> evidence check --file evidence.jsonl",
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        check.add_argument("--file", required=True, help="JSON object, JSON array or JSON Lines file")
        collect = commands.add_parser(
            "collect-qa",
            help="move this worktree's output/qa/<runId>/ to the main worktree",
            description=(
                "`evidence add` resolves output/qa/ paths in the main worktree, but browser tools write into the current worktree. "
                "Run this before `evidence add`: it copies output/qa/<runId>/ to the main worktree, verifies sha256, then removes the source. "
                "Refuses to overwrite a different file already there."
            ),
        )
        collect.add_argument("--run", required=True, help="runId, the directory name under output/qa/")
        invalidate = commands.add_parser("invalidate", help="invalidate the records of one evidence key")
        invalidate.add_argument("--key", required=True)
        invalidate.add_argument("--invalidated-by", required=True)
        impact = commands.add_parser(
            "impact",
            help="read-only: which evidence needs a rerun vs can be carried forward up to --to",
            description=(
                "For every Required Suite and Journey run, intersect the runtime files changed since the evidence revision with the paths it covers. "
                "Suite coverage: acceptance.yaml suites[].covers[]. "
                "Journey coverage is read from steps[].covers[]. "
                "Prints rerun commands and one ready `evidence carry-forward` batch."
            ),
        )
        impact.add_argument("--to", required=True)
        impact.add_argument("--judged-by", help="name written into the generated carry-forward command")
        impact.add_argument("--json", action="store_true")
        carry = commands.add_parser(
            "carry-forward",
            help="record the agent judgment that evidence still holds up to a later commit (single --key or batched --select groups)",
            description=(
                "Carry supporting evidence forward to --to. Use --key K --reason R for one key, or repeat "
                "--select <selector> --reason <text> pairs (matched in order) for a whole batch: "
                "run:<runId> (run-setup + all journey steps), kind:suite, kind:review, ticket:<id> (its review key), key:<key>. "
                "The batch is atomic; --dry-run lists each group's keys and the runtime files changed since each record's revision."
            ),
        )
        carry.add_argument("--key")
        carry.add_argument("--select", action="append", default=[])
        carry.add_argument("--to", required=True)
        carry.add_argument("--reason", action="append", default=[])
        carry.add_argument("--judged-by", required=True)
        carry.add_argument("--dry-run", action="store_true", help="write nothing; report keys and runtime-changed files per group")
        carry.add_argument("--freeze-reason", help=FREEZE_REASON_HELP)
    elif group == "recovery":
        checkpoint = commands.add_parser("checkpoint", help="overwrite the active checkpoint")
        checkpoint.add_argument("--subject", default="attempt")
        checkpoint.add_argument("--next", required=True)
        checkpoint.add_argument("--blocker")
        checkpoint.add_argument("--evidence", action="append", default=[])
        checkpoint.add_argument("--handoff", action="store_true")
        commands.add_parser(
            "judgment", help="append a judgment JSON payload from stdin",
            epilog='Minimum valid stdin JSON:\n  {"purpose":"judgment","subject":"attempt","title":"Decision","content":"Keep the narrow path."}',
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        lease = commands.add_parser("lease", help="acquire or release exclusive resource leases")
        lease_commands = lease.add_subparsers(dest="lease_action", required=True)
        acquire = lease_commands.add_parser("acquire", help="atomically acquire one or more resource keys")
        acquire.add_argument("--key", action="append", required=True)
        acquire.add_argument("--owner", required=True)
        release = lease_commands.add_parser("release", help="release a lease after cleanup")
        release.add_argument("--lease-id", required=True)
        release.add_argument("--owner-token", required=True)
    elif group == "trail":
        append = commands.add_parser(
            "append",
            help="append a validated manual trail event from stdin",
            description="Append one validated manual trail event from stdin.",
            epilog=(
                "Minimum valid stdin JSON:\n"
                '  {"subject":"attempt","kind":"escape","deviation":"manual route","reason":"no matching situation"}'
                + TRAIL_APPEND_TERMINAL_SUMMARY
            ),
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        append.add_argument("--review-phase", choices=REVIEW_PHASE_VALUES)
        append.add_argument("--review-track", choices=REVIEW_TRACK_VALUES)
        append.add_argument("--review-recheck", action="store_true", default=None)
        append.add_argument("--override", help='reason to skip ordering-only dispatch gaps; recorded as a trail escape')
    elif group == "gate":
        for verdict in sorted(engine.VERDICTS):
            child = commands.add_parser(verdict, help=f"write a {verdict} Gate")
            child.set_defaults(verdict=verdict)
            child.add_argument("--comparison-commit", required=True)
            child.add_argument("--reason", required=True)
            child.add_argument("--evidence", action="append", default=[])
            child.add_argument(
                "--durable-delta",
                action="append",
                default=[],
                metavar='"<delta-id>: <事实增量及 truth pointer>"',
                help='one line per delta, e.g. --durable-delta "DD-1: fact and truth pointer"',
            )
            child.add_argument("--no-durable-delta-reason")
            child.add_argument("--environment")
            child.add_argument("--override", help='reason to skip ordering-only pass Gate gaps; recorded as a trail escape')
            child.add_argument("--commit", action="store_true", help="after the Gate is written, commit only the package directory (no attribution trailer)")
        freeze = commands.add_parser(
            "freeze",
            help="record the frozen HEAD after the terminal review closes; later runtime commits are flagged",
            description=(
                "Write <package>/.impl-package/gate-freeze.json (default: current HEAD). After that, `evidence add` and "
                "`evidence carry-forward` refuse to run when runtime files (tests, docs and package files excluded) changed "
                "after the frozen head unless --freeze-reason is given; `--check` is the read-only drift report dev-loop status uses."
            ),
        )
        freeze.add_argument("--head", help="commit to freeze (default: HEAD)")
        freeze.add_argument("--check", action="store_true", help="read-only: report drift since the frozen head")
        freeze.add_argument("--clear", action="store_true", help="remove the freeze record")
        pre = commands.add_parser("preflight", help="read-only: run every `gate pass` check and list gaps with fix commands")
        pre.add_argument("--comparison-commit", help="default: HEAD")
        pre.add_argument(
            "--durable-delta",
            action="append",
            default=[],
            metavar='"<delta-id>: <事实增量及 truth pointer>"',
            help='one line per delta, e.g. --durable-delta "DD-1: fact and truth pointer"',
        )
        pre.add_argument("--no-durable-delta-reason")
        pre.add_argument("--json", action="store_true")
        pre.add_argument("--quiet", action="store_true", help="print nothing; use the exit code")
        pre.add_argument("--summary", action="store_true", help="one-line result (with --quiet, only this line)")
    else:
        raise KeyError(group)
    return parser


def _normalize_gate_argv(argv: list[str]) -> list[str]:
    """Accept legacy option-before-verdict spelling and unique option prefixes."""
    verdicts = set(engine.VERDICTS)
    value_options = {
        "--comparison-commit", "--reason", "--evidence", "--durable-delta",
        "--no-durable-delta-reason", "--environment", "--override",
    }

    def value_option(token: str) -> tuple[str | None, bool]:
        name, separator, _value = token.partition("=")
        matches = [option for option in value_options if option.startswith(name)]
        return (matches[0], bool(separator)) if len(matches) == 1 else (None, False)

    cursor = 0
    while cursor < len(argv):
        value = argv[cursor]
        if value in verdicts:
            return argv if cursor == 0 else [value, *argv[:cursor], *argv[cursor + 1 :]]
        option, inline_value = value_option(value)
        cursor += 1 if option is not None and inline_value else 2 if option is not None else 1
    return argv


def _run(package: Path, group: str, args: argparse.Namespace) -> dict[str, Any]:
    _resolve_commit_arguments(package, args)
    if not (group == "package" and args.command == "check-spec"):
        engine.require_current_format(package)
    if group == "package":
        if args.command == "check-spec":
            return engine.command_check_spec(package, args.spec, args.acceptance)
        if args.command == "init":
            return engine.command_init(package, args.attempt, args.plan)
        if args.command == "sync-predecessors":
            return engine.command_sync_predecessors(package)
        if args.command == "archive-attempt":
            return engine.command_archive_attempt(package, args.attempt, args.from_revision)
        if args.command in {"status", "validate"}:
            return engine.command_validate(package, args.commit, check_arrival_paths=args.command == "validate")
        if args.command == "amendment":
            if args.amendment_action == "add":
                return engine.command_amendment_add(package, args.id, args.summary, args.affected, args.artifact, args.tickets, args.post_gate)
            if args.amendment_action == "supersede":
                return engine.command_amendment_supersede(package, args.id, args.by)
            if args.amendment_action == "withdraw":
                return engine.command_amendment_withdraw(package, args.id, args.reason)
            results = [
                engine.command_amendment_confirm(package, identifier, args.confirmed_by, args.confirmed_revision)
                for identifier in args.id
            ]
            return results[0] if len(results) == 1 else {"results": results}
        return engine.command_refresh_progress(package)
    if group == "ticket":
        return _ticket_transition(package, args, args.target)
    if group == "evidence":
        if args.command == "add":
            return engine.command_evidence_add(
                package, sys.stdin.read(), freeze_reason=args.freeze_reason, override=args.override,
            )
        if args.command == "from-walkthrough":
            return walkthrough.command_from_walkthrough(package, args)
        if args.command == "check":
            return engine.command_evidence_add(package, Path(args.file).read_text(encoding="utf-8"), dry_run=True)
        if args.command == "collect-qa":
            return engine.command_evidence_collect_qa(package, args.run)
        if args.command == "carry-forward":
            return engine.command_evidence_carry_forward(
                package, args.key, args.to, args.reason, args.judged_by, args.select, args.dry_run,
                freeze_reason=args.freeze_reason,
            )
        return engine.command_evidence_invalidate(package, args.key, args.invalidated_by)
    if group == "recovery":
        if args.command == "checkpoint":
            return engine.command_checkpoint(package, args.subject, args.next, args.blocker, args.evidence, args.handoff)
        if args.command == "judgment":
            return engine.command_er_add(package, sys.stdin.read())
        if args.lease_action == "acquire":
            return engine.command_lease_acquire(package, args.key, args.owner)
        return engine.command_lease_release(package, args.lease_id, args.owner_token)
    if group == "trail":
        return engine.command_trail_append(
            package,
            sys.stdin.read(),
            {
                "review_phase": args.review_phase,
                "review_track": args.review_track,
                "review_recheck": args.review_recheck,
            },
            override=args.override,
        )
    if args.command == "freeze":
        return cmd_freeze.command_gate_freeze(package, args.head, args.check, args.clear)
    return engine.command_gate(package, args.verdict, args.comparison_commit, args.reason, args.evidence,
                               args.durable_delta, args.no_durable_delta_reason, args.environment, args.commit,
                               getattr(args, "override", None))


COMMIT_ARGUMENTS = (
    "commit", "from_revision", "confirmed_revision", "revision", "rev", "to", "comparison_commit", "head",
)


def _resolve_commit_arguments(package: Path, args: argparse.Namespace) -> None:
    names = [name for name in COMMIT_ARGUMENTS if isinstance(getattr(args, name, None), str)]
    if not names:
        return
    repo = engine._repo_root(package)
    for name in names:
        setattr(args, name, engine._resolve_commit_argument(repo, getattr(args, name)))


def _main(package: Path, group: str, argv: list[str], *, no_situation: bool = False) -> int:
    no_situation = no_situation or "--no-situation" in argv or os.environ.get("IMPL_PACKAGE_NO_SITUATION") == "1"
    argv = [value for value in argv if value != "--no-situation"]
    args = _parser(group).parse_args(_normalize_gate_argv(argv) if group == "gate" else argv)
    trigger = group in {"ticket", "evidence", "recovery", "gate", "trail"}
    validate = group == "package" and args.command == "validate"
    if group == "package" and args.command == "render":
        try:
            engine.require_current_format(package.resolve())
            text = engine.command_render(package.resolve(), args.view, args.attempt)
        except (engine.StateError, OSError) as exc:
            usage_log.note_error(type(exc).__name__, str(exc))
            print(str(exc), file=sys.stderr)
            return 1
        print(text, end="")
        return 0
    if (group, args.command) in {("evidence", "impact"), ("gate", "preflight")}:
        return _emit_report(package.resolve(), group, args)
    return _emit(
        lambda: _run(package.resolve(), group, args),
        package=package.resolve(),
        append_situation=(trigger or validate) and not no_situation,
        append_situation_on_error=validate and not no_situation,
    )


def main(package: Path, group: str, argv: list[str], *, no_situation: bool = False) -> int:
    with engine.git_query_scope():
        return _main(package, group, argv, no_situation=no_situation)
