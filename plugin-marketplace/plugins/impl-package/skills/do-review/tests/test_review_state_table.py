"""The declared state table in review_rules.py drives the whole review.

Pure rows are unit-tested here; the driver executes only the printed `next` command
(with placeholders substituted) and asserts `ticket satisfy` succeeds and the step cap.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[6]
DO_REVIEW = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "do-review"
SCRIPTS = DO_REVIEW / "scripts"
ROUNDS = SCRIPTS / "review_rounds.py"
LEDGER = SCRIPTS / "review_ledger.py"
sys.path.insert(0, str(SCRIPTS))
import review_commands  # noqa: E402
import review_next  # noqa: E402
import review_state  # noqa: E402
STATE_CLI = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "impl_package_state.py"
FIXTURE = ROOT / "tests" / "fixtures" / "impl-package-state"
FAKE_LEDGER = Path("/review-home/demo/2601010900-t01-abc1234.md")


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def round_row(group: str, number: int, phase: str = "initial", verdict: str = "PASS",
              closed: bool = True, succeeds: str | None = None) -> dict:
    row = {
        "round": number, "ledger": "r1", "group": group, "groupRound": 1, "phase": phase,
        "closed": closed, "openSeq": number * 2 - 1, "closeSeq": number * 2,
        "tracks": {"Track A": {"leaf": None, "verdict": verdict, "report": "a.md",
                               "reviewedHead": "a" * 40, "reviewRun": "r"}},
    }
    if succeeds:
        row["succeeds"] = succeeds
    return row


def finding_row(finding_id: str, group: str, number: int, status: str = "open",
                source: str = "impl-drift", klass: str = "design", fixed_seq: int = 0) -> dict:
    return {"id": finding_id, "group": group, "ledger": "r1", "round": number, "source": source,
            "class": klass, "severity": "P1", "summary": "x", "status": status,
            "reopens": 0, "fixedSeq": fixed_seq}


class StateTableRowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = review_next

    def decide(self, rounds, findings=None, facts=None, done=None):
        return self.module.derive_next(FAKE_LEDGER, rounds, findings or [], facts or {}, done or [])

    def test_row_1_no_group_opens_two_tracks(self) -> None:
        decision = self.decide([])
        self.assertEqual(decision["state"], "no-group")
        self.assertIn(" open ", decision["next"])
        self.assertIn('--track "Track A"', decision["next"])
        self.assertIn('--track "Track C"', decision["next"])
        self.assertIn("Safety", decision["alternatives"][0])
        self.assertIn("--phase plan", decision["alternatives"][1])

    def test_row_2_open_round_records(self) -> None:
        row = round_row("g1", 1, closed=False)
        row["tracks"]["Track A"]["verdict"] = None
        decision = self.decide([row])
        self.assertEqual(decision["state"], "round-open")
        self.assertEqual(decision["groupState"], "code-open")
        self.assertIn(" record ", decision["next"])
        self.assertIn("--report <报告>", decision["next"])
        self.assertEqual(decision["missing"], ["Track A"])

    def test_row_3_failed_round_with_candidates(self) -> None:
        rows = [round_row("g1", 1, verdict="FAIL")]
        facts = {("r1", 1): {"candidates": [{"slug": "a", "summary": "first", "track": "Track A"}],
                             "conclusions": {}}}
        decision = self.decide(rows, facts=facts)
        self.assertEqual(decision["state"], "needs-triage")
        self.assertIn("--candidate 1", decision["next"])
        self.assertIn("--group g1", decision["next"])
        self.assertIn("--round 1", decision["next"])
        self.assertIn("triage done", decision["alternatives"][0])
        self.assertEqual(decision["candidates"][0]["summary"], "first")

    def test_row_3_offers_every_other_candidate_without_repeating_next(self) -> None:
        facts = {("r1", 1): {"candidates": [{"slug": s, "track": "Track A"} for s in "abc"], "conclusions": {}}}
        decision = self.decide([round_row("g1", 1, verdict="FAIL")], facts=facts)
        adds = [command for command in decision["alternatives"] if "triage add" in command]
        self.assertEqual([shlex.split(command)[shlex.split(command).index("--candidate") + 1] for command in adds],
                         ["2", "3"])
        self.assertIn("--candidate 1", decision["next"])

    def test_row_3_failed_round_without_candidates_falls_back_to_manual_add(self) -> None:
        decision = self.decide([round_row("g1", 1, verdict="FAIL")])
        self.assertIn("--summary <summary>", decision["next"])
        self.assertIn("--round 1", decision["next"])
        self.assertIn("triage done", decision["alternatives"][0])

    def test_registering_one_candidate_moves_on_and_leaves_the_rest_as_hints(self) -> None:
        rows = [round_row("g1", 1, verdict="FAIL")]
        findings = [dict(finding_row("F1", "g1", 1), candidate=1)]
        facts = {("r1", 1): {"candidates": [
            {"slug": "a", "summary": "first", "track": "Track A"},
            {"slug": "b", "summary": "second", "track": "Track A"}], "conclusions": {}}}
        decision = self.decide(rows, findings, facts)
        self.assertIn("triage fixed --id F1", decision["next"])
        self.assertEqual([row["index"] for row in decision["candidates"]], [2])
        self.assertTrue(any("--candidate 2" in command for command in decision["alternatives"]))

    def test_row_4_conclusion_pass_verifies_and_fail_reopens(self) -> None:
        rows = [round_row("g1", 1, verdict="FAIL"), round_row("g1", 2, verdict="PASS")]
        findings = [finding_row("F1", "g1", 1, status="fixed", fixed_seq=3)]
        pass_facts = {("r1", 2): {"candidates": [], "conclusions": {"F1": "PASS"}}}
        verify = self.decide(rows, findings, pass_facts)
        self.assertEqual(verify["state"], "needs-verify")
        self.assertIn("triage verify --id F1", verify["next"])
        fail_facts = {("r1", 2): {"candidates": [], "conclusions": {"F1": "FAIL"}}}
        self.assertIn("triage reopen --id F1", self.decide(rows, findings, fail_facts)["next"])
        missing = self.decide(rows, findings, {})
        self.assertIsNone(missing["next"])
        self.assertIn("no per-finding conclusion", missing["reason"])
        self.assertTrue(any("finding-closure" in command for command in missing["alternatives"]))

    def test_row_5_open_plan_gap_marks_fixed(self) -> None:
        rows = [round_row("g1", 1, verdict="FAIL")]
        findings = [finding_row("F1", "g1", 1, source="plan-gap")]
        decision = self.decide(rows, findings)
        self.assertEqual(decision["state"], "plan-fixing")
        self.assertIn("triage fixed --id F1", decision["next"])
        self.assertIn("triage downgrade", decision["alternatives"][0])

    def test_row_6_fixed_plan_gap_opens_the_plan(self) -> None:
        rows = [round_row("g1", 1, verdict="FAIL")]
        findings = [finding_row("F1", "g1", 1, status="fixed", source="plan-gap", fixed_seq=9)]
        self.assertEqual(self.decide(rows, findings)["state"], "plan-recheck")
        self.assertIn("--phase plan", self.decide(rows, findings)["next"])

    def test_row_7_cap_opens_a_fresh_group(self) -> None:
        rows = [round_row("g1", number, verdict="FAIL") for number in range(1, 6)]
        findings = [finding_row(f"F{number}", "g1", number) for number in range(1, 6)]
        decision = self.decide(rows, findings)
        self.assertEqual(decision["state"], "capped")
        self.assertIn("--succeeds g1", decision["next"])
        self.assertIn("--group g2", decision["next"])

    def test_row_8_open_finding_marks_fixed(self) -> None:
        rows = [round_row("g1", 1, verdict="FAIL")]
        findings = [finding_row("F1", "g1", 1)]
        decision = self.decide(rows, findings)
        self.assertEqual(decision["state"], "fixing")
        self.assertIn("triage fixed --id F1", decision["next"])
        self.assertIn("--commit <修复提交>", decision["next"])

    def test_row_9_fixed_finding_opens_closure(self) -> None:
        rows = [round_row("g1", 1, verdict="FAIL")]
        findings = [finding_row("F1", "g1", 1, status="fixed", fixed_seq=9)]
        self.assertEqual(self.decide(rows, findings)["state"], "needs-closure")
        self.assertIn("--phase finding-closure", self.decide(rows, findings)["next"])
        self.assertIn('--track "Closure"', self.decide(rows, findings)["next"])

    def test_row_10_plan_pass_opens_code(self) -> None:
        decision = self.decide([round_row("g1", 1, phase="plan", verdict="PASS")])
        self.assertEqual(decision["state"], "plan-pass")
        self.assertIn("--phase initial", decision["next"])

    def test_row_11_complete_group_opens_a_fresh_group(self) -> None:
        decision = self.decide([round_row("g1", 1)])
        self.assertIn("--succeeds g1", decision["next"])
        self.assertEqual((decision["state"], decision["groupState"]), ("complete", "code-closed"))

    def test_rows_7_10_11_offer_the_other_safety_choice(self) -> None:
        def tracks(command: str) -> list[str]:
            parts = shlex.split(command)
            return [parts[i + 1] for i, part in enumerate(parts) if part == "--track"]

        capped = ([round_row("g1", number, verdict="FAIL") for number in range(1, 6)],
                  [finding_row(f"F{number}", "g1", number) for number in range(1, 6)])
        cases = {"capped": capped, "plan-pass": ([round_row("g1", 1, phase="plan", verdict="PASS")], []),
                 "complete": ([round_row("g1", 1)], [])}
        base, safety = ["Track A", "Track C"], ["Track A", "Track C", "Safety"]
        for state, (rows, findings) in cases.items():
            with self.subTest(state=state):
                decision = self.decide(rows, findings)
                self.assertEqual((decision["state"], tracks(decision["next"])), (state, base))
                self.assertEqual([tracks(command) for command in decision["alternatives"]], [safety])
        # The previous initial round ran Safety: `next` keeps it and the alternative drops it.
        previous = round_row("g1", 1)
        previous["tracks"]["Safety"] = dict(previous["tracks"]["Track A"])
        decision = self.decide([previous])
        self.assertEqual(tracks(decision["next"]), safety)
        self.assertEqual([tracks(command) for command in decision["alternatives"]], [base])

    def test_terminal_final_rerun_offers_the_optional_tracks(self) -> None:
        def tracks(command: str) -> list[str]:
            parts = shlex.split(command)
            return [parts[i + 1] for i, part in enumerate(parts) if part == "--track"]

        decision = self.decide([round_row("g1", 1, phase="terminal-final", verdict="FAIL")])
        reruns = [tracks(command) for command in decision["alternatives"] if " open " in command]
        base = ["Track A", "Track C"]
        self.assertEqual(reruns, [base, base + ["Safety"], base + ["Track B"],
                                  base + ["Safety", "Track B"]])
        for phase in ("initial", "plan"):
            decision = self.decide([round_row("g1", 1, phase=phase, verdict="FAIL")])
            self.assertEqual(sum(" open " in command for command in decision["alternatives"]), 1, phase)
            self.assertNotIn("Track B", json.dumps(decision))

    def test_row_12_converged_exports_and_row_13_stops(self) -> None:
        rows = [round_row("g1", 1), round_row("g2", 2, succeeds="g1")]
        with mock.patch.object(self.module, "exported", return_value=False):
            decision = self.decide(rows)
        self.assertIn("export", decision["next"])
        self.assertIn("--apply", decision["next"])
        self.assertIn("export", decision["alternatives"][0])
        self.assertEqual(decision["state"], "converged")
        self.assertEqual(decision["groupState"], "converged")
        with mock.patch.object(self.module, "exported", return_value=True):
            self.assertIsNone(self.decide(rows)["next"])
            self.assertEqual(self.decide(rows)["state"], "exported")


if __name__ == "__main__":
    unittest.main()
