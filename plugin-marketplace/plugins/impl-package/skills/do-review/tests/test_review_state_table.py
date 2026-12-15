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


class Driver:
    """Executes only the printed next command; placeholders come from the scenario."""

    def __init__(self, module, repo: Path, package: Path, ledger: Path, head: str,
                 verdicts: list[str], findings: list[str | None], path: str):
        self.module, self.repo, self.package, self.ledger, self.head = module, repo, package, ledger, head
        self.verdicts, self.findings = list(verdicts), list(findings)
        self.path = path
        self.steps: list[dict] = []
        self.transitions: list[dict] = []
        self.bare_open = False

    def recorded(self) -> list[dict]:
        """The decision rows the CLI appended to this ledger."""
        path = self.ledger.with_suffix(".rounds.json")
        return json.loads(path.read_text(encoding="utf-8")).get("decisions", [])

    def decision(self) -> dict:
        return review_commands.payload(self.ledger)

    def run_next(self, alternative: int | None = None) -> dict:
        decision = self.decision()
        command = decision["next"] if alternative is None else decision["alternatives"][alternative]
        if command is None:
            return decision
        if self.bare_open and " open " in command:
            command = review_next.command(self.ledger, "open")
        return self.run_command(command)

    def run_command(self, command: str, record: bool = True) -> dict:
        before = self.decision()["state"]
        out = io.StringIO()
        errors = io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(errors):
                code = self.module.main(self.args(command))
        except SystemExit as exit_:
            raise AssertionError(f"next failed: {command}\n{errors.getvalue()}") from exit_
        if code:
            raise AssertionError(f"next failed: {command}\n{errors.getvalue()}")
        self.assert_no_warning(command, errors.getvalue())
        payload = json.loads(out.getvalue())
        after = self.decision()["state"]
        self.steps.append({"command": command, "state": payload.get("state"), "next": payload.get("next")})
        if record:
            self.transitions.append({"path": self.path, "command": command, "src": before, "dst": after})
        return payload

    def assert_no_warning(self, command: str, errors: str) -> None:
        """A silently failed snapshot or append would leave the decision trail incomplete."""
        if "warning:" in errors:
            raise AssertionError(f"decision not recorded: {command}\n{errors}")

    def args(self, command: str) -> list[str]:
        parts = shlex.split(command)
        assert Path(parts[1]).name == "review_rounds.py", command
        return [self.substitute(part) for part in parts[2:]]

    def substitute(self, part: str) -> str:
        if part == "<报告>":
            return str(self.write_report())
        return {
            "<修复提交>": "b" * 40,
            "<P0|P1|P2>": "P1",
            "<P?>": "P1",
            "<design|control>": "design",
            "<summary>": "manual review finding",
            "<原因>": "candidate does not hold",
            "<shrink|keep>": "keep",
            "<说明或合同依据>": "contract requires the current behavior",
        }.get(part, part)

    def write_report(self) -> Path:
        state = json.loads(self.ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))
        current = next(row for row in state["rounds"] if not row["closed"])
        track = next(name for name, value in current["tracks"].items() if value["verdict"] is None)
        verdict = self.verdicts.pop(0) if self.verdicts else "PASS"
        findings = self.findings.pop(0) if self.findings else None
        body = (f"verdict: {verdict}\nreviewed-head: {self.head}\nreview-run: {self.ledger.stem}\n"
                f"review-track: {track}\n")
        if findings:
            body += f"\n## Findings\n\n{findings}\n"
        path = self.ledger.parent / "reports" / f"{self.ledger.stem}-{track.replace(' ', '-')}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def signature(self) -> tuple:
        path = self.ledger.with_suffix(".rounds.json")
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"rounds": [], "findings": []}
        verdicts = sum(1 for row in state["rounds"] for track in row["tracks"].values()
                       if track.get("verdict") is not None)
        findings = tuple(sorted((row["id"], row["status"], row.get("group")) for row in state["findings"]))
        return len(state["rounds"]), verdicts, findings, len(state.get("triageDone", []))

    def run_until_done(self, limit: int = 40, after=None, alternative=None) -> int:
        while len(self.steps) < limit:
            decision = self.decision()
            if decision["next"] is None:
                return len(self.steps)
            alt = alternative(decision) if alternative else None
            before = self.signature()
            payload = self.run_next(alt)
            if "export" not in json.dumps(payload):
                assert before != self.signature(), f"step made no progress: {self.steps[-1]['command']}"
            if after:
                after(self)
        raise AssertionError(f"driver exceeded {limit} steps: {self.steps[-3:]}")


class ReviewWorkflowDriverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="review-state-table-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.review_home = self.root / "review-home"
        patcher = mock.patch.dict(os.environ, {"IMPL_PACKAGE_REVIEW_HOME": str(self.review_home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.module = load_module(ROUNDS, "review_rounds_driver")
        self.ledger_module = load_module(LEDGER, "review_ledger_driver")

    def _git(self, *args: str) -> str:
        result = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True,
                                text=True, encoding="utf-8", check=False)
        if result.returncode:
            raise AssertionError(result.stderr or result.stdout)
        return result.stdout.strip()

    def package(self, *create_flags: str) -> tuple[Path, Path, str]:
        self.repo = self.root / "repo"
        self.package_dir = self.repo / "docs" / "20261129-review-demo"
        (self.package_dir / "tickets").mkdir(parents=True)
        spec = (FIXTURE / "spec.md").read_text(encoding="utf-8").replace(
            "| S-source | rule | ticket |", "| S-source | rule | package |")
        (self.package_dir / "spec.md").write_text(spec, encoding="utf-8")
        shutil.copy2(FIXTURE / "plan.md", self.package_dir / "plan.md")
        ticket = (FIXTURE / "tickets" / "01-source.md").read_text(encoding="utf-8")
        ticket = ticket.replace("- Suites: S-source", "- Suites: none").replace(
            "- Required review: none", "- Required review: integration review")
        (self.package_dir / "tickets" / "01-t01.md").write_text(ticket, encoding="utf-8")
        if "--topic" in create_flags:
            (self.package_dir / "tickets" / "02-t02.md").write_text(ticket.replace("TKT-01", "TKT-02"), encoding="utf-8")
        self._git("init", "-q")
        self._git("config", "user.email", "review@example.test")
        self._git("config", "user.name", "Review Driver")
        self._git("add", ".")
        self._git("commit", "-qm", "contracts")
        rel = self.package_dir.relative_to(self.repo).as_posix()
        subprocess.run([sys.executable, str(STATE_CLI), "--package", str(self.package_dir), "package",
                        "init", "--attempt", "initial", "--plan", rel + "/plan.md"],
                       cwd=self.repo, check=True, capture_output=True, text=True)
        self._git("add", ".")
        self._git("commit", "-qm", "initialize package")
        base = self._git("rev-parse", "HEAD")
        (self.repo / "implementation.py").write_text("result = 'reviewable'\n", encoding="utf-8")
        self._git("add", "implementation.py")
        self._git("commit", "-qm", "implement")
        head = self._git("rev-parse", "HEAD")
        self.create_args = ["--base", base, "--head", head, "--source", rel + "/spec.md"]
        return self.package_dir, self.create_ledger("2611291200", *create_flags), head

    def create_ledger(self, timestamp: str, *create_flags: str) -> Path:
        created = subprocess.run(
            [sys.executable, str(LEDGER), "create", "--package", str(self.package_dir), "--ticket", "TKT-01",
             *self.create_args, "--timestamp", timestamp, *create_flags],
            cwd=self.repo, capture_output=True, text=True, encoding="utf-8", check=False,
        )
        if created.returncode:
            raise AssertionError(created.stderr or created.stdout)
        return Path(json.loads(created.stdout)["ledgerPath"])

    PATHS: dict[str, list[dict]] = {}

    @classmethod
    def setUpClass(cls) -> None:
        cls.PATHS = {}

    def driver(self, verdicts: list[str], findings: list[str | None], path: str, *create_flags: str) -> Driver:
        _package, ledger, head = self.package(*create_flags)
        self.package_dir, self.ledger, self.head = _package, ledger, head
        return Driver(self.module, self.repo, self.package_dir, ledger, head, verdicts, findings, path)

    def record_path(self, driver: Driver) -> None:
        edges = {(source, target) for source, target, _label in review_next.SITUATION_EDGES}
        invalid = [row for row in driver.transitions if (row["src"], row["dst"]) not in edges]
        self.assertFalse(invalid, "transitions outside SITUATION_EDGES:" + chr(10) + json.dumps(invalid, ensure_ascii=False, indent=1))
        self.PATHS[driver.path] = driver.transitions

    def assert_satisfies(self) -> None:
        satisfied = subprocess.run(
            [sys.executable, str(STATE_CLI), "--package", str(self.package_dir), "ticket", "satisfy",
             "TKT-01", "--expect", "PENDING", "--revision", self.head],
            cwd=self.repo, capture_output=True, text=True, encoding="utf-8", check=False,
        )
        state_file = self.package_dir / ".impl-package" / "state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        evidence = json.dumps(state.get("evidenceIndex", {}).get("review:TKT-01", []), indent=1)
        self.assertEqual(satisfied.returncode, 0,
                         f"{satisfied.stderr or satisfied.stdout}\nreview evidence: {evidence}")

    def test_scenario_1_initial_pass_then_fresh_group_pass(self) -> None:
        driver = self.driver(["PASS", "PASS", "PASS", "PASS"], [None, None, None, None], "scenario-1")
        driver.bare_open = True
        steps = driver.run_until_done()
        self.record_path(driver)
        self.assertLessEqual(steps, 40)
        rows = driver.recorded()
        self.assertEqual({row["choice"] for row in rows}, {"next"}, rows)
        self.assertEqual([(row["action"]["command"], row["action"].get("group"), row["action"].get("succeeds"))
                          for row in rows],
                         [("open", "g1", None), ("open", "g2", "g1"), ("export", None, None)])
        self.assertTrue(driver.decision()["state"] == "exported")
        self.assert_satisfies()
        # Re-applying the same export is idempotent: no second review record appears.
        driver.run_command(review_next.command(driver.ledger, "export", "--apply"), record=False)
        state = json.loads((self.package_dir / ".impl-package" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["evidenceIndex"]["review:TKT-01"]), 1)

    def test_scenario_2_two_findings_closure_verify_reopen_then_new_group(self) -> None:
        two = "- alpha | a.py:1 | P1 | alpha breaks\n- beta | b.py:2 | P1 | beta breaks"
        driver = self.driver(
            ["FAIL", "PASS", "FAIL", "PASS", "PASS", "PASS"],
            [two, None, None, "- F1 | PASS | closed", None, None],
            "scenario-2",
        )
        driver.run_until_done()
        # The closure report has no per-finding line: there is no `next`, the parent picks reopen.
        self.assertEqual(driver.decision()["state"], "needs-verify")
        driver.run_next(1)
        row = driver.recorded()[-1]
        self.assertEqual((row["action"]["command"], row["action"]["id"], row["choice"], row["offeredNext"]),
                         ("triage reopen", "F1", "alternative", None))
        steps = driver.run_until_done()
        self.record_path(driver)
        state = json.loads(driver.ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))
        self.assertEqual([row["id"] for row in state["findings"]], ["F1"])
        self.assertLessEqual(steps, 40)
        self.assertTrue(any("triage reopen" in row["command"] for row in driver.steps),
                        json.dumps([row["command"].split(" review_rounds.py ")[-1] for row in driver.steps], indent=1))
        self.assert_satisfies()

    def test_scenario_3_zero_finding_fail_reruns_the_round(self) -> None:
        driver = self.driver(["FAIL", "PASS", "PASS", "PASS", "PASS", "PASS"],
                             [None, None, None, None, None, None], "scenario-3")
        rerun = lambda decision: 1 if decision["next"] and "--summary <summary>" in decision["next"] else None
        steps = driver.run_until_done(alternative=rerun)
        self.record_path(driver)
        reruns = [row for row in driver.recorded()
                  if row["state"] == "needs-triage" and row["action"]["command"] == "open"]
        self.assertEqual([(row["choice"], row["action"]["group"], row["action"]["phase"]) for row in reruns],
                         [("alternative", "g1", "initial")])
        self.assertLessEqual(steps, 40)
        self.assertTrue(any("--phase initial" in row["command"] and "triage" not in row["command"]
                            for row in driver.steps))
        self.assertTrue(any("export --apply" in row["command"] for row in driver.steps),
                        json.dumps([row["command"].split(" review_rounds.py ")[-1] for row in driver.steps], indent=1))
        self.assert_satisfies()

    def test_scenario_4_new_group_finding_needs_a_third_group(self) -> None:
        driver = self.driver(
            ["PASS", "PASS", "FAIL", "PASS", "PASS", "PASS", "PASS"],
            [None, None, "- gamma | c.py:3 | P2 | gamma drifts", None,
             "- F1 | PASS | closed", None, None],
            "scenario-4",
        )
        steps = driver.run_until_done()
        self.record_path(driver)
        self.assertLessEqual(steps, 40)
        self.assertIn("g3", driver.decision()["group"])
        self.assert_satisfies()

    def test_scenario_5_plan_fail_gap_plan_pass_then_code(self) -> None:
        driver = self.driver(
            ["FAIL", "PASS", "PASS", "PASS", "PASS", "PASS"],
            ["- gap | plan.md:1 | P1 | plan misses a rule", None, None, None, None, None],
            "scenario-5",
        )
        driver.run_command(review_next.command(driver.ledger, "open", "--phase", "plan",
                                                 "--track", '"Track C"'))
        steps = driver.run_until_done()
        self.record_path(driver)
        self.assertLessEqual(steps, 40)
        self.assertTrue(any("--phase plan" in row["command"] for row in driver.steps))
        self.assert_satisfies()

    def test_scenario_11_downgraded_plan_gaps_pass_the_plan(self) -> None:
        driver = self.driver(
            ["FAIL", "PASS", "PASS", "PASS", "PASS"],
            ["- gap | plan.md:1 | P1 | plan misses a rule", None, None, None, None],
            "scenario-11",
        )
        driver.run_command(review_next.command(driver.ledger, "open", "--phase", "plan",
                                                 "--track", '"Track C"'))
        waive = lambda decision: 0 if decision["state"] == "plan-fixing" else None
        steps = driver.run_until_done(alternative=waive)
        self.record_path(driver)
        self.assertLessEqual(steps, 40)
        self.assertIn(("plan-fixing", "plan-pass"), [(row["src"], row["dst"]) for row in driver.transitions])
        self.assertEqual(driver.decision()["state"], "exported")
        self.assert_satisfies()

    def test_scenario_6_cap_then_successor_converges(self) -> None:
        driver = self.driver(
            ["FAIL", "PASS", "FAIL", "FAIL", "FAIL", "FAIL", "PASS", "PASS", "PASS"],
            ["- delta | d.py:4 | P1 | delta breaks", None,
             "- F1 | FAIL | still broken", "- F1 | FAIL | still broken",
             "- F1 | FAIL | still broken", "- F1 | FAIL | still broken",
             None, None, "- F1 | PASS | closed"],
            "scenario-6",
        )
        steps = driver.run_until_done()
        self.record_path(driver)
        self.assertLessEqual(steps, 40)
        self.assertTrue(any("--succeeds g1" in row["command"] for row in driver.steps),
                        json.dumps([row["command"].split(" review_rounds.py ")[-1] for row in driver.steps], indent=1))
        self.assertTrue(any("export --apply" in row["command"] for row in driver.steps),
                        json.dumps([row["command"].split(" review_rounds.py ")[-1] for row in driver.steps], indent=1))
        self.assert_satisfies()

    def test_scenario_7_control_finding_self_verifies(self) -> None:
        driver = self.driver(["FAIL", "PASS", "PASS"], [None, None, None], "scenario-7")

        def reclassify(current: Driver) -> None:
            state = json.loads(current.ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))
            finding = next(row for row in state["findings"] if row["status"] == "open")
            current.module.main(["triage", "reclassify", "--ledger", str(current.ledger),
                                 "--id", finding["id"], "--class", "control"])

        alternative = lambda decision: 0 if decision["next"] and "triage fixed" in decision["next"] else None

        def after(current: Driver) -> None:
            state = json.loads(current.ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))
            if any(row["status"] == "open" and row["class"] != "control" for row in state["findings"]):
                reclassify(current)

        steps = driver.run_until_done(alternative=alternative, after=after)
        self.record_path(driver)
        self.assertLessEqual(steps, 40)
        self.assertTrue(any("--self-verified" in row["command"] for row in driver.steps))
        verified = [row for row in driver.recorded() if row["action"].get("self-verified")]
        self.assertTrue(verified)
        self.assertEqual({row["choice"] for row in verified}, {"alternative"})
        self.assert_satisfies()


    def test_scenario_8_triage_done_completes_the_group(self) -> None:
        driver = self.driver(["FAIL", "PASS", "PASS", "PASS"], [None, None, None, None], "scenario-8")
        done = lambda decision: 0 if decision["next"] and "--summary <summary>" in decision["next"] else None
        steps = driver.run_until_done(alternative=done)
        self.record_path(driver)
        self.assertLessEqual(steps, 40)
        self.assertTrue(any("triage done" in row["command"] for row in driver.steps))
        self.assert_satisfies()

    def test_topic_journey_executes_only_next_through_export(self) -> None:
        driver = self.driver(["FAIL", "PASS"], ["- issue | a.py:1 | P1 | broken", "- F1 | PASS | fixed"],
                             "topic-journey", "--topic", "shared", "--ticket", "TKT-02")
        driver.run_until_done()
        self.record_path(driver)
        self.assertEqual(driver.decision()["state"], "exported")
        state = json.loads((self.package_dir / ".impl-package" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["evidenceIndex"]["review:TKT-01"]), 1)
        self.assertEqual(len(state["evidenceIndex"]["review:TKT-02"]), 1)
        rounds = json.loads(driver.ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))["rounds"]
        self.assertEqual([r["phase"] for r in rounds], ["topic", "finding-closure"])

    def test_exported_topic_batch_reopens_on_new_work(self) -> None:
        driver = self.driver(["FAIL"], [None], "topic-batch", "--topic", "shared", "--ticket", "TKT-02")
        driver.run_next()
        driver.run_next()
        driver.run_next(0)
        driver.run_next()
        dev_loop = load_module(ROOT / "skills" / "dev-loop" / "scripts" / "dev_loop.py", "dev_loop_topic_test")
        batches = sys.modules[dev_loop._PACKAGE_NAME + ".batches"]
        profile = {"batches": []}

        def batch_status() -> str:
            rows = batches.status_view(profile, [], self.package_dir)["items"]
            return next(row["status"] for row in rows if row["rounds_file"] == str(driver.ledger.with_suffix(".rounds.json")))

        self.assertEqual(driver.decision()["state"], "exported")
        self.assertEqual(batch_status(), "closed")
        state_path = driver.ledger.with_suffix(".rounds.json")
        profile["batches"].append({"batch_id": "manual", "tickets": ["TKT-01", "TKT-02"],
                                   "returns": [], "status": "open", "rounds_file": str(state_path)})
        self.assertEqual(batch_status(), "closed")
        saved = state_path.read_bytes()
        driver.run_command(review_next.command(driver.ledger, "open", "--phase", "topic"))
        self.assertEqual(batch_status(), "open")
        driver.verdicts = ["FAIL"]
        driver.run_next()
        self.assertEqual(driver.decision()["state"], "needs-triage")
        profile["batches"][0]["status"] = "closed"
        self.assertEqual(batch_status(), "open")
        manual = profile["batches"].pop()
        self.assertEqual(batch_status(), "open")
        profile["batches"].append(manual)
        state_path.write_bytes(saved)
        driver.run_command(review_next.command(driver.ledger, "triage", "add", "--summary", "new issue", "--severity", "P1"))
        self.assertEqual(batch_status(), "open")

    def test_topic_phase_rejects_wrong_ledger(self) -> None:
        driver = self.driver([], [], "ordinary")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.module.main(["open", "--ledger", str(driver.ledger), "--phase", "topic"]), 2)
        topic = self.create_ledger("2611291210", "--topic", "shared", "--ticket", "TKT-02")
        for phase in ("initial", "terminal-final"):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(self.module.main(["open", "--ledger", str(topic), "--phase", phase]), 2)
        for flags in (("--topic", "shared"), ("--topic", "bad\nheader", "--ticket", "TKT-02"),
                      ("--topic", "bad`header", "--ticket", "TKT-02"),
                      ("--topic", "shared", "--terminal", "--ticket", "TKT-02")):
            with self.assertRaises(AssertionError):
                self.create_ledger("2611291220", *flags)

    def test_record_stdin_validates_before_writing(self) -> None:
        driver = self.driver([], [], "stdin")
        driver.run_next()
        report = driver.ledger.parent / "stdin-report.md"
        args = ["record", "--ledger", str(driver.ledger), "--report", str(report), "--stdin"]
        before = driver.ledger.with_suffix(".rounds.json").read_bytes()
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"invalid"), encoding="utf-8")), redirect_stderr(io.StringIO()):
            self.assertEqual(self.module.main(args), 2)
        self.assertFalse(report.exists())
        self.assertEqual(driver.ledger.with_suffix(".rounds.json").read_bytes(), before)
        text = f"verdict: PASS\nreviewed-head: {driver.head}\nreview-run: r\nreview-track: Track A\n正文\n"
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="utf-8")), redirect_stdout(io.StringIO()):
            self.assertEqual(self.module.main(args), 0)
        self.assertEqual(report.read_text(encoding="utf-8"), text)
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="utf-8")), redirect_stderr(io.StringIO()):
            self.assertEqual(self.module.main(args), 2)

    def test_topic_done_and_downgrade_converge(self) -> None:
        driver = self.driver(["FAIL"], [None], "topic-done", "--topic", "shared", "--ticket", "TKT-02")
        driver.run_next()
        driver.run_next()
        self.assertEqual(driver.decision()["state"], "needs-triage")
        status = review_state.group_status(driver.ledger, "g1")
        self.assertEqual(driver.decision()["groupState"], "code-closed")
        self.assertFalse(status["complete"])
        self.assertFalse(status["converged"])
        self.assertNotEqual(status["nextAction"], "review converged")
        driver.run_next(0)
        self.assertEqual(driver.decision()["state"], "converged")
        driver.run_next()
        self.assertEqual(driver.decision()["state"], "exported")
        self.record_path(driver)
        ledger = self.create_ledger("2611291210", "--topic", "shared", "--ticket", "TKT-02")
        other = Driver(self.module, self.repo, self.package_dir, ledger, self.head, ["FAIL"], [None], "topic-downgrade")
        other.run_next()
        other.run_next()
        other.run_next()
        self.assertEqual(other.decision()["state"], "fixing")
        other.run_next(0)
        self.assertEqual(other.decision()["state"], "converged")
        self.record_path(other)

    def test_scenario_9_terminal_ledger_stays_terminal_final(self) -> None:
        driver = self.driver(["PASS", "PASS", "PASS", "PASS"], [None, None, None, None], "scenario-9", "--terminal")
        offered = [shlex.split(command) for command in driver.decision()["alternatives"]]
        self.assertEqual(sum("Track B" in parts for parts in offered), 2)
        driver.run_until_done()
        self.record_path(driver)
        self.assertEqual(driver.decision()["state"], "exported")
        state = json.loads(driver.ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))
        self.assertEqual([(row["group"], row["phase"], row.get("succeeds"), list(row["tracks"]))
                          for row in state["rounds"]],
                         [("g1", "terminal-final", None, ["Track A", "Track C"]),
                          ("g2", "terminal-final", "g1", ["Track A", "Track C"])])
        self.assertEqual([row["choice"] for row in driver.recorded()], ["next"] * 3)
        self.assert_satisfies()

    def test_scenario_10_ledgers_in_one_directory_keep_their_own_chains(self) -> None:
        first = self.driver(["PASS"] * 4, [None] * 4, "scenario-10")
        first.run_until_done()
        ledgers = [first.ledger]
        transitions = list(first.transitions)
        for timestamp, flags in (("2611291210", ()), ("2611291220", ("--terminal",))):
            ledger = self.create_ledger(timestamp, *flags)
            ledgers.append(ledger)
            driver = Driver(self.module, self.repo, self.package_dir, ledger, self.head,
                            ["PASS"] * 4, [None] * 4, "scenario-10")
            self.assertEqual(driver.decision()["state"], "no-group")
            driver.run_until_done()
            transitions += driver.transitions
            self.assertEqual([row["choice"] for row in driver.recorded()], ["next"] * 3)
        first.transitions = transitions
        self.record_path(first)
        chains = []
        for ledger in ledgers:
            self.assertEqual(review_commands.payload(ledger)["state"], "exported")
            rows = json.loads(ledger.with_suffix(".rounds.json").read_text(encoding="utf-8"))["rounds"]
            chains.append([(row["group"], row["phase"], row.get("succeeds")) for row in rows])
        self.assertEqual(chains, [
            [("g1", "initial", None), ("g2", "initial", "g1")],
            [("g3", "initial", None), ("g4", "initial", "g3")],
            [("g5", "terminal-final", None), ("g6", "terminal-final", "g5")],
        ])
        self.assert_satisfies()

    def test_z_situation_edges_are_all_exercised(self) -> None:
        edges = [(source, target) for source, target, _label in review_next.SITUATION_EDGES]
        covered = {(row["src"], row["dst"]) for rows in self.PATHS.values() for row in rows}
        missing = [edge for edge in edges if edge not in covered]
        self.assertFalse(missing, "SITUATION_EDGES never exercised:" + chr(10) + json.dumps(missing, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    unittest.main()
