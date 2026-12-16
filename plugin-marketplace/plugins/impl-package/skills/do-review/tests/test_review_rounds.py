from __future__ import annotations

import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import review_export  # noqa: E402
import review_ledger  # noqa: E402
import review_spec  # noqa: E402


def load_module():
    spec = importlib.util.spec_from_file_location("review_rounds", SCRIPTS / "review_rounds.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReviewRoundsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = load_module()
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.review_home = self.root / "review-home"
        patcher = mock.patch.dict(os.environ, {"IMPL_PACKAGE_REVIEW_HOME": str(self.review_home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.root / "repo"
        self.package = self.repo / "package"
        (self.package / ".impl-package").mkdir(parents=True)
        (self.package / ".impl-package" / "state.json").write_text(json.dumps({"attempt": {"id": "initial"}}), encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        self.ledger = self.make_ledger()

    def make_ledger(self, name: str = "2611211200-t01-abc1234.md", tickets: str = "T01", head: str = "d" * 40) -> Path:
        directory = review_ledger.package_review_directory(self.package)[2]
        directory.mkdir(parents=True, exist_ok=True)
        ledger = directory / name
        ledger.write_text(
            f"# ledger\n\n- Package: `{self.package}`\n- Tickets: `{tickets}`\n- Resolved head SHA: `{head}`\n",
            encoding="utf-8",
        )
        return ledger

    def run_cli(self, *argv: str) -> tuple[int, dict | None, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([argv[0], "--ledger", str(self.ledger), *argv[1:]])
        return code, (json.loads(out.getvalue()) if out.getvalue() else None), err.getvalue()

    def open(self, group: str | None = "g1", *tracks: str, phase: str = "initial", succeeds: str | None = None):
        args = ["open"]
        if group:
            args += ["--group", group]
        args += ["--phase", phase]
        for track in tracks or ("Track A",):
            args += ["--track", track]
        if succeeds:
            args += ["--succeeds", succeeds]
        return self.run_cli(*args)

    def write_report(self, track: str, verdict: str = "PASS", head: str = "d" * 40,
                     findings: str | None = None, run: str | None = None) -> Path:
        path = self.ledger.parent / "reports" / f"{track.replace(' ', '-')}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        body = (f"verdict: {verdict}\nreviewed-head: {head}\nreview-run: {run or self.ledger.stem}\n"
                f"review-track: {track}\n")
        if findings is not None:
            body += f"\n## Findings\n\n{findings}\n"
        path.write_text(body, encoding="utf-8")
        return path

    def record(self, track: str = "Track A", verdict: str = "PASS", head: str = "d" * 40,
               findings: str | None = None):
        return self.run_cli("record", "--report", str(self.write_report(track, verdict, head, findings)))

    def run_round(self, group: str = "g1", phase: str = "initial", verdict: str = "PASS",
                  succeeds: str | None = None, track: str = "Track A"):
        code, opened, err = self.open(group, track, phase=phase, succeeds=succeeds)
        if code != 0:
            return code, opened, err
        return self.record(track, verdict)

    def add(self, group: str, source: str = "impl-drift", klass: str = "design", severity: str = "P1",
            round_number: int | None = None):
        args = ["triage", "add", "--group", group, "--source", source, "--class", klass,
                "--severity", severity, "--summary", "x"]
        if round_number is not None:
            args += ["--round", str(round_number)]
        return self.run_cli(*args)

    def state_of(self, group: str = "g1") -> str:
        return self.run_cli("status", "--group", group)[1]["groupState"]

    # --- decision trail ----------------------------------------------------------

    def decisions(self) -> list[dict]:
        path = self.ledger.with_suffix(".rounds.json")
        return json.loads(path.read_text(encoding="utf-8")).get("decisions", []) if path.exists() else []

    def failed_round(self, count: int) -> None:
        findings = "\n".join(f"- s{n} | a.py:{n} | P1 | breaks {n}" for n in range(1, count + 1))
        self.assertEqual(self.run_cli("open", "--track", "Track A")[0], 0)
        self.assertEqual(self.record("Track A", "FAIL", findings=findings)[0], 0)

    def test_deviating_open_hints_at_reason_and_records_it_when_given(self) -> None:
        code, _, err = self.run_cli("open", "--track", "Track A")
        self.assertEqual(code, 0, err)
        self.assertIn("本步偏离建议", err)
        row = self.decisions()[-1]
        self.assertEqual((row["choice"], row["state"], row["group"]), ("deviation", "no-group", None))
        self.assertEqual(row["action"], {"command": "open", "group": "g1", "phase": "initial", "tracks": ["Track A"]})
        self.assertEqual(row["offeredNext"]["tracks"], ["Track A", "Track C"])
        self.assertNotIn("reason", row)
        self.ledger.with_suffix(".rounds.json").unlink()
        code, _, err = self.run_cli("open", "--track", "Track A=reviewer", "--reason", "small change")
        self.assertEqual((code, err), (0, ""))
        row = self.decisions()[-1]
        self.assertEqual((row["choice"], row["reason"], row["action"]["tracks"]),
                         ("deviation", "small change", ["Track A"]))

    def test_any_pending_candidate_is_an_alternative(self) -> None:
        self.failed_round(3)
        # Candidate 1 is `next`; the others are offered from the first triage on.
        self.assertEqual(self.run_cli("triage", "add", "--candidate", "2", "--severity", "P1")[0], 0)
        row = self.decisions()[-1]
        self.assertEqual((row["action"]["candidate"], row["offeredNext"]["candidate"], row["choice"]),
                         (2, 1, "alternative"))
        # The leftover candidates stay offered after a finding is registered.
        self.assertEqual(self.run_cli("triage", "add", "--candidate", "3", "--severity", "P1")[0], 0)
        row = self.decisions()[-1]
        self.assertEqual((row["action"]["candidate"], row["choice"]), (3, "alternative"))

    def test_triage_done_is_an_alternative_with_its_reason(self) -> None:
        self.failed_round(1)
        code, _, err = self.run_cli("triage", "done", "--reason", "X")
        self.assertEqual((code, err), (0, ""))
        row = self.decisions()[-1]
        self.assertEqual((row["choice"], row["reason"], row["action"]),
                         ("alternative", "X", {"command": "triage done", "group": "g1", "round": 1}))

    def test_defaults_match_next_and_record_close_leave_no_rows(self) -> None:
        self.assertEqual(self.run_cli("open")[0], 0)
        self.assertEqual([row["choice"] for row in self.decisions()], ["next"])
        self.record("Track A", "FAIL", findings="- s | a.py:1 | P1 | breaks")
        self.record("Track C")
        self.assertEqual(self.run_cli("close")[0], 0)
        self.assertEqual(len(self.decisions()), 1)
        self.run_cli("triage", "add", "--candidate", "1", "--severity", "P1")
        code, _, err = self.run_cli("triage", "fixed", "--id", "F1", "--commit", "abc")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([row["choice"] for row in self.decisions()], ["next", "next", "next"])

    def test_adding_safety_is_an_alternative_after_plan_pass_cap_and_completion(self) -> None:
        def open_with_safety(state: str) -> None:
            self.assertEqual(self.run_cli("status")[1]["state"], state)
            code, _, err = self.run_cli("open", "--track", "Track A", "--track", "Track C", "--track", "Safety")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual((self.decisions()[-1]["state"], self.decisions()[-1]["choice"]), (state, "alternative"))
            self.ledger.with_suffix(".rounds.json").unlink()

        self.run_round("g1", "plan", track="Track C")
        open_with_safety("plan-pass")
        self.run_round("g1")
        open_with_safety("complete")
        for number in range(1, 6):
            self.run_round("g1", verdict="FAIL")
            self.add("g1", round_number=number)
        open_with_safety("capped")

    def test_track_b_is_an_alternative_and_its_report_feeds_triage(self) -> None:
        self.assertEqual(self.run_cli("open", "--phase", "terminal-final")[0], 0)
        self.record("Track A", "FAIL")
        self.record("Track C")
        for extra in (["Track B"], ["Safety", "Track B"]):
            with self.subTest(extra=extra):
                path = self.ledger.with_suffix(".rounds.json")
                before = path.read_text(encoding="utf-8")
                args = [part for track in ["Track A", "Track C", *extra] for part in ("--track", track)]
                code, _, err = self.run_cli("open", "--group", "g1", "--phase", "terminal-final", *args)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(self.decisions()[-1]["choice"], "alternative")
                path.write_text(before, encoding="utf-8")
        self.run_cli("open", "--group", "g1", "--phase", "terminal-final",
                     "--track", "Track A", "--track", "Track C", "--track", "Track B")
        self.record("Track A")
        self.record("Track C")
        code, recorded, err = self.record(
            "Track B", "FAIL", findings="- second-endpoint | api.py:10 | P1 | admin gets a second endpoint")
        self.assertEqual((code, recorded["closed"]["overall"], recorded["state"]), (0, "FAIL", "needs-triage"), err)
        code, finding, err = self.run_cli("triage", "add", "--candidate", "1", "--severity", "P1")
        self.assertEqual((code, finding["track"], finding["summary"]),
                         (0, "Track B", "admin gets a second endpoint"), err)

    def test_terminal_ledger_defaults_and_alternatives(self) -> None:
        text = self.ledger.read_text(encoding="utf-8")
        self.ledger.write_text(text + "- Terminal: `true`\n", encoding="utf-8")
        status = self.run_cli("status")[1]
        self.assertIn("--phase terminal-final", status["next"])
        code, _, err = self.run_cli("open", "--track", "Track A", "--track", "Track C", "--track", "Track B")
        self.assertEqual((code, err), (0, ""))
        row = self.decisions()[-1]
        self.assertEqual((row["choice"], row["action"]["phase"]), ("alternative", "terminal-final"))
        with self.assertRaisesRegex(ValueError, "Terminal"):
            self._rewrite_without_header()

    def _rewrite_without_header(self) -> None:
        args = review_ledger.build_parser().parse_args(["write", "--ledger", str(self.ledger)])
        header = "\n".join(line for line in self.ledger.read_text(encoding="utf-8").splitlines()
                           if not line.startswith("- Terminal:"))
        with mock.patch("sys.stdin", io.StringIO(header)):
            args.handler(args)

    def test_succeeding_another_ledgers_group_is_refused(self) -> None:
        first = self.ledger
        self.run_round("g1")
        self.ledger = self.make_ledger("2611211300-t02-abc1234.md")
        code, _, err = self.run_cli("open", "--succeeds", "g1")
        self.assertEqual(code, 2)
        self.assertIn(f"no-group: 组 g1 属于 {first.name}，只能接替本 ledger 的组", err)
        self.assertRegex(err, r"改正：.* open --phase initial ")
        self.assertFalse(self.ledger.with_suffix(".rounds.json").exists())

    def test_triage_on_another_ledgers_group_is_refused(self) -> None:
        first = self.ledger
        self.run_round("g1", verdict="FAIL")
        self.add("g1")
        before = first.with_suffix(".rounds.json").read_text(encoding="utf-8")
        self.ledger = self.make_ledger("2611211300-t02-abc1234.md")
        actions = (["add", "--summary", "x", "--severity", "P1"], ["done", "--reason", "no"],
                   ["fixed", "--id", "F1", "--commit", "abc"], ["verify", "--id", "F1"], ["reopen", "--id", "F1"],
                   ["reclassify", "--id", "F1", "--severity", "P2"], ["downgrade", "--id", "F1", "--reason", "no"])
        for action in actions:
            with self.subTest(action=action[0]):
                code, _, err = self.run_cli("triage", *action, "--group", "g1")
                self.assertEqual(code, 2)
                self.assertIn(f"no-group: 组 g1 属于 {first.name}，只能操作本 ledger 的组", err)
                self.assertRegex(err, r"改正：.* open --phase initial ")
        self.assertEqual(first.with_suffix(".rounds.json").read_text(encoding="utf-8"), before)
        self.assertFalse(self.ledger.with_suffix(".rounds.json").exists())

    def test_rejected_command_adds_no_row(self) -> None:
        self.assertEqual(self.run_cli("open")[0], 0)
        self.assertEqual(self.run_cli("open")[0], 2)
        self.assertEqual(self.run_cli("export", "--apply")[0], 2)
        self.assertEqual(len(self.decisions()), 1)

    def test_decision_write_failure_keeps_the_state_change_and_exit_code(self) -> None:
        with mock.patch("review_decisions.save", side_effect=OSError("disk full")):
            code, opened, err = self.run_cli("open")
        self.assertEqual((code, opened["state"]), (0, "round-open"))
        self.assertIn("warning: 状态已更新，判断记录写入失败：disk full", err)
        self.assertEqual(self.decisions(), [])

    def test_snapshot_failure_runs_the_command_without_a_row(self) -> None:
        with mock.patch("review_decisions.derive_next", side_effect=RuntimeError("boom")):
            code, opened, err = self.run_cli("open")
        self.assertEqual((code, opened["state"]), (0, "round-open"))
        self.assertIn("warning: 判断快照失败", err)
        self.assertEqual(self.decisions(), [])

    # --- lifecycle ---------------------------------------------------------------

    def test_record_auto_closes_and_close_is_idempotent(self) -> None:
        self.assertEqual(self.open("g1", "Track A", "Track C")[0], 0)
        code, recorded, err = self.record("Track A")
        self.assertEqual(code, 0, err)
        self.assertEqual(recorded["pending"], ["Track C"])
        self.assertNotIn("closed", recorded)
        code, recorded, err = self.record("Track C")
        self.assertEqual((code, recorded["closed"]["overall"]), (0, "PASS"))
        self.assertEqual(self.run_cli("close")[0], 0)

    def test_record_reads_the_report_header_and_rejects_disagreement(self) -> None:
        self.open("g1", "Track A")
        code, recorded, err = self.run_cli("record", "--report", str(self.write_report("Track A", "FAIL")))
        self.assertEqual(code, 0, err)
        self.assertEqual((recorded["track"], recorded["verdict"]), ("Track A", "FAIL"))
        self.assertEqual(self.state_of(), "code-closed")
        self.open("g1", "Track C")
        mismatch = self.write_report("Track C")
        code, _, err = self.run_cli("record", "--track", "Track A", "--report", str(mismatch))
        self.assertEqual(code, 2)
        self.assertIn("disagrees with the report header", err)
        code, _, err = self.run_cli("record", "--verdict", "FAIL", "--report", str(mismatch))
        self.assertEqual(code, 2)
        self.assertIn("disagrees with the report header", err)

    def test_code_round_cap_requires_a_fresh_group(self) -> None:
        for number in range(1, 6):
            self.run_round("g1", "initial", "FAIL")
            if number < 5:
                self.run_cli("triage", "done", "--group", "g1", "--round", str(number),
                             "--reason", "insufficient evidence")
        self.add("g1")
        status = self.run_cli("status", "--group", "g1")[1]
        self.assertEqual((status["groupState"], status["capReached"]), ("code-closed", True))
        code, _, err = self.open("g1", "Track A")
        self.assertEqual(code, 2)
        self.assertIn("fresh group", err)
        code, opened, err = self.open("g2", "Track A", succeeds="g1")
        self.assertEqual((code, opened["takenOver"]), (0, ["F1"]))
        self.assertEqual(opened["groupRound"], 1)

    def test_group_name_is_owned_by_one_ledger(self) -> None:
        second = self.make_ledger("2611211300-t01-def5678.md")
        self.run_round("g1")
        self.ledger = second
        code, _, err = self.open("g1")
        self.assertEqual(code, 2)
        self.assertIn("回原 ledger 续审", err)
        code, opened, _ = self.open("g2")
        self.assertEqual((code, opened["groupRound"]), (0, 1))

    def test_open_defaults_group_phase_and_tracks(self) -> None:
        code, opened, err = self.run_cli("open")
        self.assertEqual(code, 0, err)
        self.assertEqual((opened["group"], opened["round"]), ("g1", 1))
        self.assertEqual(opened["tracks"], ["Track A", "Track C"])
        self.record("Track A")
        self.record("Track C")
        code, opened, err = self.run_cli("open", "--phase", "plan")
        self.assertEqual((code, opened["tracks"]), (0, ["Track C"]))
        self.record("Track C", "PASS")
        code, opened, err = self.run_cli("open")
        self.assertEqual((code, opened["phase"], opened["tracks"]), (0, "initial", ["Track A", "Track C"]))

    def test_plan_rounds_warn_from_the_third_round_but_never_block(self) -> None:
        for number in (1, 2, 3, 4):
            code, opened, _ = self.run_cli("open", "--group", "g1", "--phase", "plan", "--track", "Track C")
            self.assertEqual(code, 0)
            self.assertEqual("warnings" in opened, number >= 3)
            self.record("Track C", "FAIL")

    def test_code_is_refused_until_the_group_plan_passed(self) -> None:
        self.run_round("g1", "plan", "FAIL", track="Track C")
        code, _, err = self.open("g1", "Track A")
        self.assertEqual(code, 2)
        self.assertIn("plan must pass", err)
        self.run_round("g1", "plan", "PASS", track="Track C")
        self.assertEqual(self.open("g1", "Track A")[0], 0)

    def test_plan_gap_is_verified_by_the_next_passing_plan_round(self) -> None:
        self.run_round("g1", "plan", track="Track C")
        self.run_round("g1", "initial")
        self.assertEqual(self.add("g1", source="plan-gap")[1]["id"], "F1")
        code, _, err = self.open("g1", "Track A")
        self.assertEqual(code, 2)
        self.assertIn("plan gaps are still open", err)
        self.run_cli("triage", "fixed", "--group", "g1", "--id", "F1", "--commit", "abc")
        self.run_round("g1", "plan", track="Track C")
        self.assertEqual(self.run_cli("status", "--group", "g1")[1]["findings"]["verified"], 1)
        self.assertEqual(self.open("g1", "Track A")[0], 0)

    def test_verify_needs_a_round_after_the_fix(self) -> None:
        self.run_round("g1", "initial", "FAIL")
        self.add("g1", round_number=1)
        code, _, err = self.run_cli("triage", "verify", "--group", "g1", "--id", "F1", "--round", "1")
        self.assertEqual(code, 2)
        self.assertIn("only a fixed finding", err)
        self.run_cli("triage", "fixed", "--group", "g1", "--id", "F1", "--commit", "a")
        code, _, err = self.run_cli("triage", "verify", "--group", "g1", "--id", "F1", "--round", "1")
        self.assertEqual(code, 2)
        self.assertIn("later round", err)
        self.run_round("g1", "finding-closure", track="Closure")
        self.assertEqual(self.run_cli("triage", "verify", "--group", "g1", "--id", "F1")[1]["status"], "verified")

    def test_second_reopen_needs_a_root_cut_decision(self) -> None:
        self.run_round("g1", "initial", "FAIL")
        self.add("g1")
        self.run_cli("triage", "fixed", "--group", "g1", "--id", "F1", "--commit", "a")
        reopened = self.run_cli("triage", "reopen", "--group", "g1", "--id", "F1")[1]
        self.assertEqual((reopened["reopens"], reopened["status"]), (1, "open"))
        self.run_cli("triage", "fixed", "--group", "g1", "--id", "F1", "--commit", "b")
        code, _, err = self.run_cli("triage", "reopen", "--group", "g1", "--id", "F1")
        self.assertEqual(code, 2)
        self.assertIn("root", err)
        self.assertEqual(self.run_cli("triage", "reopen", "--id", "F1", "--root-cut", "keep")[0], 2)
        result = self.run_cli("triage", "reopen", "--group", "g1", "--id", "F1", "--root-cut", "keep",
                              "--root-cut-reason", "contract requires it")[1]
        self.assertEqual((result["reopens"], result["rootCut"]),
                         (2, {"decision": "keep", "reason": "contract requires it"}))

    def test_root_cut_requires_review_of_the_committed_plan_before_fix_dispatch(self) -> None:
        import plan_guard

        def git(*args: str) -> str:
            return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                                  capture_output=True, text=True).stdout.strip()

        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.invalid")
        plan = self.package / "plan.md"
        plan.write_text("original\n", encoding="utf-8")
        state = self.package / ".impl-package" / "state.json"
        state.write_text(json.dumps({"attempt": {"id": "initial", "plan": "package/plan.md"},
                                     "tickets": {"T01": {}, "T02": {}}}), encoding="utf-8")
        git("add", "package/plan.md")
        git("commit", "-qm", "original plan")
        self.run_round("g1", "initial", "FAIL")
        self.add("g1")
        self.run_cli("triage", "fixed", "--id", "F1", "--commit", "a")
        self.run_cli("triage", "reopen", "--id", "F1")
        self.run_cli("triage", "fixed", "--id", "F1", "--commit", "b")
        code, result, err = self.run_cli("triage", "reopen", "--id", "F1", "--root-cut", "shrink")
        self.assertEqual(code, 0, err)
        self.assertEqual((result["source"], result["status"]), ("plan-gap", "open"))
        event = {"mode": "fix", "subject": "ticket:T01"}
        with self.assertRaisesRegex(ValueError, "requires a matching plan"):
            plan_guard.validate_dispatch(self.package, event)
        runtime_scripts = SCRIPTS.parents[2] / "scripts"
        with mock.patch.object(sys, "path", [str(runtime_scripts), *sys.path]):
            from impl_package_runtime import cmd_trail
            with mock.patch.object(cmd_trail, "dispatch_admission", return_value=[]):
                summary = {
                    "_lifecycle": SimpleNamespace(frozen=False),
                    "_documents": [
                        {"id": "T01", "publicationStatus": "approved"},
                        {"id": "T02", "publicationStatus": "approved"},
                    ],
                }
                with self.assertRaisesRegex(cmd_trail.StateError, "requires a matching plan"):
                    cmd_trail._validate_actual_dispatch(self.package, event, [], summary)
        plan_guard.validate_dispatch(self.package, {"mode": "fix", "subject": "ticket:T02"})
        ledger_text = self.ledger.read_text(encoding="utf-8")
        self.ledger.write_text(ledger_text.replace("`T01`", "`TYPO`"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "requires a matching plan"):
            plan_guard.validate_dispatch(self.package, {"mode": "fix", "subject": "ticket:T02"})
        self.ledger.write_text(ledger_text, encoding="utf-8")
        self.assertEqual(self.run_cli("triage", "fixed", "--id", "F1", "--commit", "HEAD")[0], 2)
        self.assertEqual(self.run_cli("triage", "reclassify", "--id", "F1", "--source", "impl-drift")[0], 2)
        self.assertEqual(self.run_cli("triage", "downgrade", "--id", "F1", "--reason", "x")[0], 2)
        plan.write_text("narrowed\n", encoding="utf-8")
        git("add", "package/plan.md")
        git("commit", "-qm", "narrow plan")
        revision = git("rev-parse", "HEAD")
        self.assertEqual(self.run_cli("triage", "fixed", "--id", "F1", "--commit", revision)[0], 0)
        self.assertEqual(self.run_cli("triage", "verify", "--id", "F1")[0], 2)
        self.open("g1", "Track C", phase="plan")
        self.record("Track C", "PASS", head="a" * 40)
        with self.assertRaisesRegex(ValueError, "requires a matching plan"):
            plan_guard.validate_dispatch(self.package, event)
        self.open("g1", "Track C", "Track S", phase="plan")
        self.record("Track C", "PASS", head=revision)
        self.record("Track S", "FAIL", head=revision)
        with self.assertRaisesRegex(ValueError, "requires a matching plan"):
            plan_guard.validate_dispatch(self.package, event)
        self.open("g1", "Track C", phase="plan")
        plan.write_text("unreviewed\n", encoding="utf-8")
        self.record("Track C", "PASS", head=revision)
        with self.assertRaisesRegex(ValueError, "requires a matching plan"):
            plan_guard.validate_dispatch(self.package, event)
        plan.write_text("narrowed\n", encoding="utf-8")
        early_fix = self.repo / "early-fix.txt"
        early_fix.write_text("already committed", encoding="utf-8")
        git("add", "early-fix.txt")
        git("commit", "-qm", "premature code fix")
        self.open("g1", "Track C", phase="plan")
        self.record("Track C", "PASS", head=revision)
        plan_guard.validate_dispatch(self.package, event)
        self.assertEqual(self.run_cli("triage", "fixed", "--id", "F1", "--commit", "HEAD")[0], 2)
        self.assertEqual(self.run_cli("triage", "fixed", "--id", "F1", "--commit", revision)[0], 2)
        plan.write_text("drifted\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "triage reopen"):
            plan_guard.validate_dispatch(self.package, event)
        plan_guard.validate_dispatch(self.package, {"mode": "fix", "subject": "ticket:T02"})
        git("add", "package/plan.md")
        plan.write_text("narrowed\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "triage reopen"):
            plan_guard.validate_dispatch(self.package, event)
        plan.write_text("drifted\n", encoding="utf-8")
        git("commit", "-qm", "revise plan again")
        with self.assertRaisesRegex(ValueError, "triage reopen"):
            plan_guard.validate_dispatch(self.package, event)
        self.assertEqual(self.run_cli("triage", "reopen", "--id", "F1", "--root-cut", "shrink")[0], 0)
        new_revision = git("rev-parse", "HEAD")
        self.assertEqual(self.run_cli("triage", "fixed", "--id", "F1", "--commit", new_revision)[0], 0)
        self.open("g1", "Track C", phase="plan")
        self.record("Track C", "PASS", head=new_revision)
        plan_guard.validate_dispatch(self.package, event)
        code_file = self.repo / "fix.txt"
        code_file.write_text("fix", encoding="utf-8")
        git("add", "fix.txt")
        git("commit", "-qm", "fix")
        self.assertEqual(self.run_cli("triage", "fixed", "--id", "F1", "--commit", "HEAD")[0], 0)

    def test_dispatch_rejects_malformed_ledger(self) -> None:
        import plan_guard
        self.ledger.with_suffix(".rounds.json").write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid or blocking review ledger"):
            plan_guard.validate_dispatch(self.package, {"mode": "fix", "subject": "ticket:T01"})

    def test_downgrade_needs_a_reason_and_control_can_self_verify(self) -> None:
        self.run_round("g1", "initial", "FAIL")
        self.add("g1")
        self.add("g1", klass="control")
        self.assertEqual(self.run_cli("triage", "downgrade", "--group", "g1", "--id", "F1")[0], 2)
        self.assertEqual(self.run_cli("triage", "downgrade", "--group", "g1", "--id", "F1", "--reason", "rare")[1]["status"], "downgraded")
        self.assertEqual(self.run_cli("triage", "fixed", "--group", "g1", "--id", "F2",
                                      "--commit", "c", "--self-verified")[1]["status"], "verified")
        design = self.add("g1")[1]["id"]
        self.assertEqual(self.run_cli("triage", "fixed", "--group", "g1", "--id", design,
                                      "--commit", "c", "--self-verified")[0], 2)

    def test_complete_group_needs_a_fresh_group_to_converge(self) -> None:
        self.run_round("g1")
        self.assertTrue(self.run_cli("status", "--group", "g1")[1]["complete"])
        self.assertFalse(self.run_cli("status", "--group", "g1")[1]["converged"])
        self.run_round("g2", succeeds="g1")
        status = self.run_cli("status", "--group", "g2")[1]
        self.assertEqual((status["complete"], status["converged"]), (True, True))

    def test_fresh_group_that_raised_design_findings_needs_another_group(self) -> None:
        self.run_round("g1")
        self.run_round("g2", "initial", "FAIL", succeeds="g1")
        self.add("g2")
        self.run_cli("triage", "fixed", "--group", "g2", "--id", "F1", "--commit", "a")
        self.run_round("g2", "finding-closure", track="Closure")
        self.run_cli("triage", "verify", "--group", "g2", "--id", "F1")
        status = self.run_cli("status", "--group", "g2")[1]
        self.assertEqual((status["complete"], status["converged"]), (True, False))
        self.run_round("g3", succeeds="g2")
        self.assertTrue(self.run_cli("status", "--group", "g3")[1]["converged"])

    def test_triage_defaults_to_the_unhandled_round(self) -> None:
        self.run_round("g1", "initial", "FAIL")
        code, finding, _ = self.run_cli("triage", "add", "--group", "g1", "--severity", "P1", "--summary", "x")
        self.assertEqual((code, finding["round"], finding["source"], finding["class"]),
                         (0, 1, "impl-drift", "design"))

    def test_triage_payload_renders_a_finding_id_with_a_quote(self) -> None:
        self.run_round("g1", "initial", "FAIL")
        code, finding, err = self.run_cli("triage", "add", "--id", "F'custom",
                                         "--severity", "P1", "--summary", "quoted id")
        self.assertEqual(code, 0, err)
        parts = shlex.split(finding["next"])
        self.assertEqual(parts[parts.index("--id") + 1], "F'custom")

    def test_candidate_index_supplies_track_and_source(self) -> None:
        self.open("g1", "Track C", phase="plan")
        report = self.write_report(
            "Track C", "FAIL",
            findings="- plan slips | plan.md:3 | P1 | the plan misses a rule\n"
                     "- plan drifts | plan.md:9 | P2 | the plan widens scope")
        self.run_cli("record", "--report", str(report))
        code, finding, err = self.run_cli("triage", "add", "--group", "g1", "--candidate", "1", "--severity", "P0")
        self.assertEqual(code, 0, err)
        self.assertEqual((finding["source"], finding["class"], finding["track"], finding["summary"]),
                         ("plan-gap", "design", "Track C", "the plan misses a rule"))
        self.assertEqual(self.run_cli("triage", "add", "--group", "g1", "--candidate", "1", "--severity", "P0")[0], 2)

    def test_open_while_a_round_is_open_is_refused_with_a_next(self) -> None:
        self.open("g1", "Track A", "Track C")
        code, _, err = self.open("g1", "Track A")
        self.assertEqual(code, 2)
        self.assertIn("still open", err)
        self.assertIn("改正：", err)
        self.assertIn(" record ", err)

    def test_triage_before_a_closed_round_is_refused_with_a_next(self) -> None:
        self.open("g1", "Track A", "Track C")
        code, _, err = self.run_cli("triage", "add", "--severity", "P1", "--summary", "x")
        self.assertEqual(code, 2)
        self.assertIn("改正：", err)
        self.assertIn(" record ", err)

    def test_candidate_add_honors_an_explicit_round(self) -> None:
        self.open("g1", "Track C", phase="plan")
        first = self.write_report("Track C", "FAIL", findings="- one | plan.md:1 | P1 | first gap")
        self.run_cli("record", "--report", str(first))
        self.open("g1", "Track C", phase="plan")
        second = self.write_report("Track C", "FAIL", findings="- two | plan.md:2 | P1 | second gap")
        self.run_cli("record", "--report", str(second))
        code, finding, err = self.run_cli("triage", "add", "--group", "g1", "--round", "1",
                                          "--candidate", "1", "--severity", "P1")
        self.assertEqual(code, 0, err)
        self.assertEqual((finding["round"], finding["summary"]), (1, "first gap"))

    def test_exported_identity_includes_the_ledger_artifact(self) -> None:
        other = self.make_ledger("2611211300-t01-def5678.md")
        rounds = [{"round": 1, "ledger": self.ledger.name, "group": "g1", "groupRound": 1,
                   "phase": "initial", "closed": True, "openSeq": 1, "closeSeq": 2,
                   "tracks": {"Track A": {"leaf": None, "verdict": "PASS", "report": "a.md",
                                          "reviewedHead": "d" * 40, "reviewRun": "r"}}}]
        artifact = review_ledger.review_home_ref(other)
        (self.package / ".impl-package" / "state.json").write_text(json.dumps({
            "attempt": {"id": "initial"}, "tickets": {"T01": {"state": "PENDING"}},
            "evidenceIndex": {"review:T01": [{
                "kind": "review", "ticket": "T01", "environment": "local", "revision": "d" * 40,
                "artifact": artifact, "conclusion": "supporting",
                "reviewGroup": "g1", "reviewRound": 1}]},
        }), encoding="utf-8")
        self.assertFalse(review_export.exported(self.ledger, "g1", rounds))
        self.assertTrue(review_export.exported(other, "g1", rounds))

    def test_apply_evidence_writes_to_explicit_package_over_ledger_header(self) -> None:
        current = self.root / "current" / "package"
        (current / ".impl-package").mkdir(parents=True)
        (current / ".impl-package" / "state.json").write_text("{}", encoding="utf-8")
        done = subprocess.CompletedProcess([], 0, stdout="{}", stderr="")
        with mock.patch.object(review_export.subprocess, "run", return_value=done) as run:
            review_export.apply_evidence(self.ledger, [], current)
            self.assertEqual(run.call_args.args[0][3], str(current.resolve()))
            review_export.apply_evidence(self.ledger, [])
            self.assertEqual(run.call_args.args[0][3], str(self.package))
        with self.assertRaisesRegex(ValueError, "pass --package"):
            review_export.apply_evidence(self.ledger, [], self.root / "missing")

    def test_open_succeeds_refuses_an_untriaged_fail_round(self) -> None:
        self.run_round("g1", "initial", "FAIL")
        code, _, err = self.open("g2", "Track A", succeeds="g1")
        self.assertEqual(code, 2)
        self.assertIn("untriaged FAIL round", err)
        self.assertIn("triage", err)

    def test_status_of_an_empty_ledger_reports_no_group_and_a_next(self) -> None:
        code, payload, err = self.run_cli("status", "--group", "nobody")
        self.assertEqual((code, payload["state"]), (0, "no-group"))
        self.assertIn(" open ", payload["next"])

    def test_export_waits_for_convergence_and_reports_records(self) -> None:
        self.run_round("g1")
        code, _, err = self.run_cli("export")
        self.assertEqual(code, 2)
        self.assertIn("not converged", err)
        self.run_round("g2", succeeds="g1")
        code, payload, err = self.run_cli("export")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["group"], "g2")
        self.assertEqual([record["ticket"] for record in payload["records"]], ["T01"])
        self.assertEqual({record["reviewGroup"] for record in payload["records"]}, {"g2"})
        self.assertEqual({record["reviewRound"] for record in payload["records"]}, {2})
        self.assertEqual({record["conclusion"] for record in payload["records"]}, {"supporting"})

    def test_export_refuses_an_untriaged_fail_round_on_the_chain(self) -> None:
        def closed(group: str, number: int, verdict: str, succeeds: str | None = None) -> dict:
            row = {"round": number, "ledger": self.ledger.name, "group": group, "groupRound": 1,
                   "phase": "initial", "closed": True, "openSeq": number * 2 - 1, "closeSeq": number * 2,
                   "tracks": {"Track A": {"leaf": None, "verdict": verdict, "report": "a.md",
                                          "reviewedHead": "d" * 40, "reviewRun": "r"}}}
            if succeeds:
                row["succeeds"] = succeeds
            return row

        self.ledger.with_suffix(".rounds.json").write_text(json.dumps({
            "schemaVersion": 2, "findings": [], "triageDone": [],
            "rounds": [closed("g1", 1, "FAIL"), closed("g2", 2, "PASS", "g1")],
        }), encoding="utf-8")
        self.assertTrue(self.run_cli("status", "--group", "g2")[1]["converged"])
        code, _, err = self.run_cli("export")
        self.assertEqual(code, 2)
        self.assertIn("failed without a triage record", err)
        _, payload, _ = self.run_cli("status", "--group", "g2")
        self.assertIn("triage add", payload["next"])
        self.assertIn("--group g1", payload["next"])
        self.assertIn("triage done", payload["alternatives"][0])
        self.assertIn("--group g1", payload["alternatives"][0])
        generated_table = review_spec.render_spec_table()
        self.assertIn("导出链阻塞且有候选：`triage add --group {blocked_group}", generated_table)
        self.assertIn("非导出链阻塞时，本组候选不成立：`triage done --group {tail}", generated_table)
        self.assertEqual((payload["state"], payload["groupState"]), ("needs-triage", "converged"))

    def test_override_skips_code_round_cap_and_records_decision(self) -> None:
        for number in range(1, 6):
            self.run_round("g1", "initial", "FAIL")
            if number < 5:
                self.run_cli("triage", "done", "--group", "g1", "--round", str(number),
                             "--reason", "insufficient evidence")
        code, _, err = self.run_cli("open", "--group", "g1", "--phase", "initial", "--track", "Track A")
        self.assertEqual(code, 2)
        self.assertIn("--override", err)
        code, opened, err = self.run_cli(
            "open", "--group", "g1", "--phase", "initial", "--track", "Track A",
            "--override", "customer asked to keep reviewing",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(opened["groupRound"], 6)
        row = self.decisions()[-1]
        self.assertEqual(row.get("override"), "customer asked to keep reviewing")
        self.assertEqual(row.get("reason"), "customer asked to keep reviewing")

    def test_override_skips_plan_pass_gate_and_records_decision(self) -> None:
        self.run_round("g1", "plan", "FAIL", track="Track C")
        code, _, err = self.open("g1", "Track A")
        self.assertEqual(code, 2)
        self.assertIn("--override", err)
        code, opened, err = self.run_cli(
            "open", "--group", "g1", "--phase", "initial", "--track", "Track A",
            "--override", "plan fix lands later",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(opened["group"], "g1")
        self.assertEqual(self.decisions()[-1].get("override"), "plan fix lands later")

    def test_export_override_skips_non_convergence_and_records_decision(self) -> None:
        self.run_round("g1")
        code, _, err = self.run_cli("export")
        self.assertEqual(code, 2)
        self.assertIn("--override", err)
        code, payload, err = self.run_cli("export", "--override", "release needs partial evidence")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["group"], "g1")
        row = self.decisions()[-1]
        self.assertEqual(row.get("override"), "release needs partial evidence")


    def test_record_binds_review_run_and_comparison_head_with_override(self) -> None:
        self.open("g1", "Track A")
        state = json.loads(self.ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))
        round_ = state["rounds"][-1]
        self.assertEqual((round_["reviewRun"], round_["comparisonHead"]), (self.ledger.stem, "d" * 40))
        bad_run = self.write_report("Track A", run="other-run")
        code, _, err = self.run_cli("record", "--report", str(bad_run))
        self.assertEqual(code, 2)
        self.assertIn(self.ledger.stem, err)
        self.assertIn("review-run", err)
        bad_head = self.write_report("Track A", head="a" * 40)
        code, _, err = self.run_cli("record", "--report", str(bad_head))
        self.assertEqual(code, 2)
        self.assertIn("d" * 40, err)
        self.assertIn("reviewed-head", err)
        code, _, err = self.run_cli("record", "--report", str(bad_head), "--override", "wrong head accepted")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.decisions()[-1].get("override"), "wrong head accepted")

    def test_terminal_final_open_warns_when_package_surfaces_or_risk_signals_need_tracks(self) -> None:
        fixture = (Path(__file__).resolve().parents[6]
                   / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign")
        pkg = self.repo / fixture.name
        shutil.copytree(fixture, pkg)
        (pkg / ".impl-package").mkdir()
        (pkg / ".impl-package" / "state.json").write_text(
            json.dumps({"attempt": {"id": "initial"}}), encoding="utf-8")
        self.package = pkg
        self.ledger = self.make_ledger()
        code, opened, err = self.run_cli("open", "--phase", "terminal-final")
        self.assertEqual(code, 0, err)
        warnings = opened.get("warnings", [])
        self.assertTrue(any("Track B" in warning for warning in warnings), warnings)
        self.assertTrue(any("Safety" in warning for warning in warnings), warnings)

    def test_export_apply_rejects_cwd_package_that_differs_from_ledger_header(self) -> None:
        current = self.root / "current" / "package"
        (current / ".impl-package").mkdir(parents=True)
        (current / ".impl-package" / "state.json").write_text("{}", encoding="utf-8")
        cwd = os.getcwd()
        os.chdir(current)
        try:
            with self.assertRaises(ValueError) as raised:
                review_export.apply_evidence(self.ledger, [])
        finally:
            os.chdir(cwd)
        message = str(raised.exception)
        self.assertIn("--package", message)
        self.assertIn(str(current.resolve()), message)
        self.assertIn("--ledger", message)

    def test_spec_sync_preserves_prose_and_check_detects_stale_table(self) -> None:
        document = self.root / "review-spec.md"
        document.write_text(
            "前置说明。\n<!-- BEGIN:REVIEW_WORKFLOW_STATE_TABLE -->\n旧表\n"
            "<!-- END:REVIEW_WORKFLOW_STATE_TABLE -->\n后续说明。\n",
            encoding="utf-8",
        )
        args = ["spec", "--sync-md", str(document)]
        self.assertEqual(self.module.main(args), 0)
        generated = document.read_text(encoding="utf-8")
        self.assertIn("前置说明。", generated)
        self.assertIn("后续说明。", generated)
        self.assertIn("| 13 | `exported`", generated)
        self.assertIn("仅 control finding", generated)
        self.assertEqual(self.module.main([*args, "--check"]), 0)

        document.write_text(generated.replace("| 1 | `no-group`", "| 1 | `stale`", 1), encoding="utf-8")
        error = io.StringIO()
        with redirect_stderr(error):
            self.assertEqual(self.module.main([*args, "--check"]), 1)
        self.assertIn("状态表已过时", error.getvalue())


if __name__ == "__main__":
    unittest.main()
