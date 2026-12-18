"""Focused tests for the dev-loop CLI and the plugin next-step engine."""

from __future__ import annotations

import importlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import yaml
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "dev_loop.py"
PLUGIN_SCRIPTS = ROOT / "plugin-marketplace/plugins/impl-package/scripts"
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"

sys.path.insert(0, str(PLUGIN_SCRIPTS))
from impl_package_runtime import engine as runtime_engine  # noqa: E402
from impl_package_runtime.next_engine import (  # noqa: E402
    agents as ne_agents,
    batches as ne_batches,
    closeout as ne_closeout,
    engine as ne_engine,
    facts as ne_facts,
)

_SPEC = importlib.util.spec_from_file_location("dev_loop_test_entry", SCRIPT)
dev_loop = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = dev_loop
_SPEC.loader.exec_module(dev_loop)
_PREFIX = dev_loop._PACKAGE_NAME
engine = importlib.import_module(f"{_PREFIX}.engine")
facts = importlib.import_module(f"{_PREFIX}.facts")
render = importlib.import_module(f"{_PREFIX}.render")

STAGES = ["intake", "tickets", "final-review", "final-verify", "gate", "closeout"]


def test_head_coverage_timeout_warns_and_does_not_cover():
    warnings = []
    with mock.patch.object(ne_batches.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 15)):
        assert not ne_batches._head_covered(Path("."), "a", "b", warnings)
    assert warnings and "超时" in warnings[0]


def _state(tickets: dict[str, str], attempt: str = "initial") -> dict:
    rows = {}
    for ticket, state in tickets.items():
        row = {"state": state}
        if state == "BLOCKED":
            row["evidence"] = "spec.md"
        if state == "SATISFIED":
            row["acceptance"] = {"revision": "a" * 40}
        rows[ticket] = row
    return {
        "formatVersion": "3.7",
        "attempt": {"id": attempt, "plan": f"{FIXTURE.name}/plan.yaml"},
        "attemptHistory": [{
            "id": attempt, "plan": f"{FIXTURE.name}/plan.yaml", "gate": None,
            "executionRecord": f"execution/{attempt}/execution-record.jsonl",
        }],
        "tickets": rows,
        "evidenceIndex": {},
        "activeCheckpoints": {},
        "acceptance": {"contractBaseline": {"head": "a" * 40, "files": {}}, "amendments": []},
    }


def _return_events(ticket: str, number: int) -> list[dict]:
    return [
        {
            "subject": f"ticket:{ticket}",
            "kind": "dispatch",
            "seq": number * 2 - 1,
            "dispatch_id": f"dispatch-{number}",
            "candidate_id": f"candidate-{number}",
            "mode": "implement",
            "chosen": f"impl-{number}",
            "resource_keys": [],
            "receipt": f"impl-{number}",
            "outcome": "RUNNING",
            "worker": f"impl-{number}",
            "returned": False,
        },
        {
            "subject": f"ticket:{ticket}",
            "kind": "worker-return",
            "seq": number * 2,
            "of": f"dispatch-{number}",
            "return_id": f"return-{number:02d}",
            "outcome": "DONE",
            "code_delta": {"head": f"head-{number}"},
            "consumption_id": f"consume-{number}",
            "worker_mode": "implement",
            "envelope_valid": True,
        },
    ]


def _rounds(rounds: list[dict], findings: list[dict] | None = None) -> dict:
    return {"schemaVersion": 2, "rounds": rounds, "findings": list(findings or [])}


def _closed_round(group: str, verdicts: dict, *, phase: str = "terminal-final",
                  number: int = 1, open_seq: int = 1, succeeds: str | None = None) -> dict:
    row = {
        "group": group,
        "round": number,
        "phase": phase,
        "openSeq": open_seq,
        "closeSeq": open_seq + 1,
        "closed": True,
        "tracks": {name: {"verdict": verdict} for name, verdict in verdicts.items()},
    }
    if succeeds is not None:
        row["succeeds"] = succeeds
    return row


def _finding(**overrides) -> dict:
    row = {"id": "F1", "group": "g", "status": "open", "source": "impl-drift",
           "class": "design", "severity": "P1", "ledger": "r1", "round": 1}
    row.update(overrides)
    return row


def _stage(view: dict, name: str) -> dict:
    return next(stage for stage in view["stages"] if stage["id"] == name)


def _write_ledger(root: Path, name: str, tickets: list[str], payload: dict) -> Path:
    reviews = root / "execution" / "initial" / "reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    (reviews / f"{name}.md").write_text(
        f"# ledger\n\n- Tickets: `{', '.join(tickets)}`\n", encoding="utf-8")
    path = reviews / f"{name}.rounds.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _pipeline_facts(*, verdict: str | None = None, state_status: str = "confirmed",
                    rounds: list[dict] | None = None,
                    acceptance_gaps: object = None,
                    terminal_coverage: object = True,
                    gate_present: bool | None = None) -> dict:
    gate = {"verdict": verdict, "error": None}
    if gate_present is not None:
        gate["present"] = gate_present
    facts_ = {"state": _state({"aci-01": "SATISFIED", "aci-02": "SATISFIED"}),
              "state_status": state_status,
              "gate": gate, "rounds": list(rounds or []), "uncovered_returns": [],
              "warnings": [], "terminal_coverage": terminal_coverage}
    if acceptance_gaps is not None:
        facts_["acceptance_gaps"] = acceptance_gaps
    return facts_


def _terminal_summary(path: str, *, converged: bool = True, open_seq: int = 1,
                      closed: bool = True, tracks: list[dict] | None = None,
                      open_findings_count: int = 0) -> dict:
    return {"path": path, "phase": "terminal-final", "open_seq": open_seq,
            "converged": converged, "closed": closed,
            "tracks": tracks if tracks is not None else [{"track": "code", "verdict": "PASS"}],
            "open_findings_count": open_findings_count, "reasons": []}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=False)
    assert result.returncode == 0, result.stderr or result.stdout
    return result.stdout.strip()


class _PackageMixin:
    def build(self, tickets: dict[str, str] | None = None, *, trail: list[dict] | None = None,
              rounds: dict[str, object] | None = None, gate: dict | None = None) -> Path:
        temp = tempfile.mkdtemp(prefix="dev-loop-pkg-")
        self.addCleanup(shutil.rmtree, temp, ignore_errors=True)
        repo = Path(temp) / "repo"
        repo.mkdir()
        package = repo / "docs" / "implementations" / FIXTURE.name
        package.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(FIXTURE, package)
        plan_path = package / "plan.yaml"
        plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
        plan["bundleReview"]["ownerApproval"] = {"status": "approved", "statement": "Owner approved"}
        plan_path.write_text(yaml.safe_dump(plan, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _git(repo, "init")
        _git(repo, "config", "user.email", "dev-loop@example.test")
        _git(repo, "config", "user.name", "dev-loop tests")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "fixture")
        head = _git(repo, "rev-parse", "HEAD")
        runtime_engine.command_init(package, "initial", f"docs/implementations/{FIXTURE.name}/plan.yaml")
        if tickets is not None:
            state_path = package / ".impl-package" / "state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            rows = {}
            for ticket, value in tickets.items():
                row = {"state": value}
                if value == "BLOCKED":
                    row["evidence"] = "spec.md"
                if value == "SATISFIED":
                    row["acceptance"] = {"revision": head}
                rows[ticket] = row
            state["tickets"] = rows
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        if gate is not None:
            state_path = package / ".impl-package" / "state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["attemptHistory"][0]["gate"] = {
                "verdict": gate, "comparisonCommit": head, "reason": "fixture",
                "evidence": [], "durableDeltas": [], "noDurableDeltaReason": "fixture",
            }
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        if trail:
            execution = package / "execution" / "initial"
            execution.mkdir(parents=True, exist_ok=True)
            (execution / "trail.jsonl").write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in trail), encoding="utf-8")
        for name, content in (rounds or {}).items():
            path = package / name
            path.parent.mkdir(parents=True, exist_ok=True)
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2)
            path.write_text(text, encoding="utf-8")
        return package

    def view(self, package: Path) -> dict:
        return engine.status_view(package)


class MainlineTest(_PackageMixin, unittest.TestCase):
    def test_open_topic_batch_remains_visible_after_terminal_converges(self) -> None:
        facts_ = _pipeline_facts(rounds=[_terminal_summary("terminal.rounds.json")])
        topic = {"status": "open", "rounds_summary": {"topic": "shared", "closed": True,
                 "tracks": [{"track": "Track A", "verdict": "FAIL"}], "open_findings_count": 1}}
        stage = _stage({"stages": ne_engine.derive_pipeline(facts_, [topic])}, "final-review")
        self.assertEqual(stage["status"], "attention")

    def test_unregistered_contract_change_is_the_first_important_action(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "PENDING"})
        with mock.patch.object(ne_facts, "read_unregistered_amendments", return_value=["spec.md"]):
            view = self.view(package)
        action = view["actions"][0]
        self.assertIn("【重要】", action["reason"])
        self.assertIn("amendment add", action["command"])
        self.assertEqual(action["object"], "spec.md")

    def test_status_is_fail_closed_when_state_is_missing(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "PENDING"})
        (package / ".impl-package" / "state.json").unlink()

        view = self.view(package)

        self.assertEqual([item["id"] for item in view["blocking"]], ["state-missing"])
        self.assertEqual(view["next"]["id"], "state-missing")
        self.assertEqual(view["alternatives"], [])
        self.assertEqual(_stage(view, "intake")["status"], "attention")
        self.assertEqual(view["state_status"], "undetermined")


class TerminalReviewPriorityTest(unittest.TestCase):
    def test_first_terminal_review_can_start_before_all_tickets_close(self) -> None:
        scenarios = (
            _pipeline_facts(rounds=[_terminal_summary(
                "execution/attempt-1/reviews/open.rounds.json", closed=False, converged=False,
                tracks=[{"track": "Track A", "verdict": None}])]),
            _pipeline_facts(rounds=[_terminal_summary(
                "execution/attempt-1/reviews/first.rounds.json")]),
        )
        expected = "首轮终审进行中，可与已可执行的走查并行；问题按旅程成批与已采纳 finding 合批修；最终 HEAD 仍需收敛后才算完成"
        for facts_ in scenarios:
            with self.subTest(rounds=bool(facts_["rounds"])):
                facts_["state"] = _state({"aci-01": "PENDING", "aci-02": "PENDING"})
                stage = _stage({"stages": ne_engine.derive_pipeline(facts_)}, "final-review")
                self.assertEqual(stage["status"], "active")
                self.assertEqual(stage["reason"], expected)
                self.assertNotEqual(stage["status"], "done")

    def test_previous_attempt_terminal_round_does_not_start_current_review(self) -> None:
        facts_ = _pipeline_facts(rounds=[_terminal_summary(
            "execution/previous/reviews/final.rounds.json")])
        facts_["state"] = _state({"aci-01": "PENDING", "aci-02": "PENDING"}, attempt="current")
        package = Path(tempfile.gettempdir()) / "dev-loop-attempt-scope"

        stage = _stage({"stages": ne_engine.derive_pipeline(facts_, package=package)}, "final-review")

        self.assertEqual(stage["status"], "pending")
        self.assertEqual(stage["reason"], "Ticket 尚未全部收口")

    def test_terminal_coverage_incomplete_overrides_converged_round(self) -> None:
        summary = _terminal_summary("reviews/final.rounds.json")

        stage = _stage({"stages": ne_engine.derive_pipeline(_pipeline_facts(
            terminal_coverage=False, rounds=[summary]))}, "final-review")

        self.assertEqual(stage["status"], "active")
        self.assertIn("deltaReviews", stage["reason"])

    def test_multiple_terminal_final_files_require_unique_batch_source(self) -> None:
        rounds = [_terminal_summary("reviews/one.rounds.json", open_seq=2),
                  _terminal_summary("reviews/two.rounds.json", open_seq=99)]

        stage = _stage({"stages": ne_engine.derive_pipeline(_pipeline_facts(rounds=rounds))}, "final-review")

        self.assertEqual(stage["status"], "attention")
        self.assertIn("来源冲突或不明", stage["reason"])
        self.assertIn("对应终审文件", stage["reason"])

    def test_superseded_batch_round_is_removed_from_terminal_candidates(self) -> None:
        path = "reviews/superseded.rounds.json"
        summary = _terminal_summary(path)
        batch = {"status": "superseded", "rounds_file": path,
                 "rounds_summary": {"path": path}}

        stage = _stage({"stages": ne_engine.derive_pipeline(
            _pipeline_facts(rounds=[summary]), [batch])}, "final-review")

        self.assertEqual(stage["status"], "attention")
        self.assertIn("缺少已确认", stage["reason"])

    def test_gate_missing_alone_keeps_final_verify_active(self) -> None:
        facts_ = _pipeline_facts(rounds=[
            _terminal_summary("reviews/final.rounds.json")])

        stages = ne_engine.derive_pipeline(facts_)
        verify = next(row for row in stages if row["id"] == "final-verify")

        self.assertEqual(verify["status"], "active")
        self.assertIn("准备 Gate", verify["reason"])

    def test_unconfirmed_state_cannot_claim_gate_pass(self) -> None:
        facts_ = _pipeline_facts(verdict="pass", state_status="undetermined",
                                 rounds=[_terminal_summary("reviews/final.rounds.json")])

        stages = ne_engine.derive_pipeline(facts_)

        self.assertEqual(next(row for row in stages if row["id"] == "final-verify")["status"], "attention")
        self.assertEqual(next(row for row in stages if row["id"] == "gate")["status"], "attention")

    def test_gate_pass_conflicts_with_pending_acceptance(self) -> None:
        facts_ = _pipeline_facts(acceptance_gaps={"journey_incomplete": True}, verdict="pass",
                                 rounds=[_terminal_summary("reviews/final.rounds.json")])

        stages = ne_engine.derive_pipeline(facts_)

        self.assertEqual(next(row for row in stages if row["id"] == "final-verify")["status"], "attention")
        self.assertEqual(next(row for row in stages if row["id"] == "gate")["status"], "attention")

    def test_acceptance_read_failure_blocks_final_verify_and_gate(self) -> None:
        facts_ = _pipeline_facts(
            verdict="pass",
            acceptance_gaps={"known": False, "reason": "state 校验失败"},
            rounds=[_terminal_summary("reviews/final.rounds.json")],
        )

        stages = {row["id"]: row for row in ne_engine.derive_pipeline(facts_)}

        self.assertEqual(stages["final-verify"]["status"], "attention")
        self.assertIn("state 校验失败", stages["final-verify"]["reason"])
        self.assertEqual(stages["gate"]["status"], "attention")
        self.assertIn("state 校验失败", stages["gate"]["reason"])
        self.assertEqual(stages["closeout"]["status"], "pending")

    def test_unknown_terminal_coverage_blocks_done_and_gate_progress(self) -> None:
        for coverage, reason_hint in (
            ({"known": False, "reason": "trail 读取失败"}, "trail 读取失败"),
            (None, "未知"),
        ):
            with self.subTest(coverage=coverage):
                facts_ = _pipeline_facts(
                    verdict="pass",
                    rounds=[_terminal_summary("reviews/final.rounds.json")],
                    terminal_coverage=coverage,
                )
                stages = {row["id"]: row for row in ne_engine.derive_pipeline(facts_)}
                self.assertEqual(stages["final-review"]["status"], "attention")
                self.assertIn(reason_hint, stages["final-review"]["reason"])
                self.assertEqual(stages["final-verify"]["status"], "attention")
                self.assertIn(reason_hint, stages["final-verify"]["reason"])
                self.assertEqual(stages["gate"]["status"], "attention")
                self.assertIn(reason_hint, stages["gate"]["reason"])
                self.assertNotEqual(stages["final-verify"]["status"], "done")

    def test_walkthrough_and_terminal_final_can_run_in_parallel_on_the_same_head(self) -> None:
        verify = _stage({"stages": ne_engine.derive_pipeline(_pipeline_facts())}, "final-verify")
        self.assertIn("可并行或交替", verify["reason"])
        self.assertIn("同一代码 HEAD", verify["reason"])
        self.assertNotIn("Journey 走查 →", verify["reason"])
        row = _terminal_summary("reviews/final.rounds.json")
        row["final_track_verdicts"] = {"Track A": "PASS", "Track C": "FAIL"}
        actions = ne_closeout.final_pass_actions([row])
        self.assertIn("可并行或交替", actions[0]["reason"])
        self.assertIn("同一代码 HEAD", actions[0]["reason"])

    def test_terminal_review_plus_gate_decision_marks_final_verify_done(self) -> None:
        facts_ = _pipeline_facts(verdict="undecided",
                                 rounds=[_terminal_summary("reviews/final.rounds.json")])

        verify = next(row for row in ne_engine.derive_pipeline(facts_) if row["id"] == "final-verify")

        self.assertEqual(verify["status"], "done")


class DiskLedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="dev-loop-ledger-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def ledger(self, name: str, rounds: list[dict], findings: list[dict] = (), header: str = "") -> Path:
        (self.root / f"{name}.md").write_text(f"# ledger\n\n{header}", encoding="utf-8")
        path = self.root / f"{name}.rounds.json"
        path.write_text(json.dumps({"rounds": rounds, "findings": list(findings), "triageDone": []}),
                        encoding="utf-8")
        return path

    @staticmethod
    def round(name: str, number: int, group: str, phase: str, verdict: str = "PASS", **extra) -> dict:
        return {"round": number, "ledger": f"{name}.md", "group": group, "phase": phase, "closed": True,
                "openSeq": number * 2 - 1, "closeSeq": number * 2, "tracks": {"A": {"verdict": verdict}}, **extra}

    def test_terminal_ledger_ending_in_a_closure_round_is_still_the_final_review(self) -> None:
        finding = {"id": "F1", "group": "g2", "ledger": "final.md", "round": 2, "status": "verified",
                   "class": "control", "source": "impl-drift", "severity": "P1", "fixedSeq": 5}
        rounds = [self.round("final", 1, "g1", "terminal-final"),
                  self.round("final", 2, "g2", "terminal-final", "FAIL", succeeds="g1"),
                  self.round("final", 3, "g2", "finding-closure")]
        summary = ne_facts.read_rounds_summary(self.ledger("final", rounds, [finding], "- Terminal: `true`\n"))
        self.assertEqual((summary["phase"], summary["terminal"], summary["converged"]),
                         ("finding-closure", True, True), summary["reasons"])
        summary["path"] = "execution/attempt-1/reviews/final.rounds.json"
        stages = ne_engine.derive_pipeline(_pipeline_facts(rounds=[summary]))
        self.assertEqual(next(row for row in stages if row["id"] == "final-review")["status"], "done")


class BatchCoverageTest(_PackageMixin, unittest.TestCase):
    def test_ledger_batch_with_open_findings_prompts_triage(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "PENDING"})
        _write_ledger(package, "260101-t1-abcdef0", ["aci-01"], _rounds(
            [_closed_round("g", {"code": "PASS"}, phase="initial")], [_finding()]))

        view = self.view(package)

        summary = view["batches"][0]["rounds_summary"]
        self.assertEqual(summary["open_findings_count"], 1)
        self.assertFalse(summary["converged"])
        self.assertEqual(_stage(view, "final-review")["status"], "attention")
        self.assertEqual(_stage(view, "final-review")["reason"], "审阅批次仍有 open findings，待主控分诊")

    def test_open_batch_with_findings_waits_for_unreturned_track_before_triage(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "PENDING"})
        _write_ledger(package, "260101-t1-abcdef0", ["aci-01"], _rounds([{
            "group": "g", "round": 1, "phase": "initial", "openSeq": 1,
            "closed": False, "tracks": {"code": {"verdict": "PASS"}, "safety": {"verdict": None}},
        }], [_finding()]))

        view = self.view(package)

        self.assertGreater(view["batches"][0]["rounds_summary"]["open_findings_count"], 0)
        self.assertEqual(_stage(view, "final-review")["status"], "active")
        self.assertIn("等待审阅轨收齐并关闭轮次", _stage(view, "final-review")["reason"])
        self.assertNotIn("待主控分诊", _stage(view, "final-review")["reason"])

    def test_covered_pending_review_candidates_are_not_recommended_again(self) -> None:
        trail = _return_events("aci-01", 1) + _return_events("aci-02", 2)
        package = self.build({"aci-01": "PENDING", "aci-02": "PENDING"}, trail=trail)
        _write_ledger(package, "260101-both-abcdef0", ["aci-01", "aci-02"], _rounds([
            _closed_round("g", {"code": "PASS"}, phase="initial")]))

        view = self.view(package)

        self.assertFalse(any(row.get("source") == "pending-review" for row in view["uncovered_returns"]))
        self.assertNotIn("review:return-01", view["next"]["reason"])
        self.assertNotIn("review:return-02", view["next"]["reason"])

    def test_view_presents_all_returned_pending_review_actions(self) -> None:
        trail = _return_events("aci-01", 1)
        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"}, trail=trail)

        view = self.view(package)

        self.assertEqual([row["return_id"] for row in view["uncovered_returns"]], ["return-01"])
        self.assertIn("下一步:", render.status_text(view))


class SnapshotAlertTest(_PackageMixin, unittest.TestCase):
    def test_reviewed_head_drift_alert(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"})
        _write_ledger(package, "260101-t1-abcdef0", ["aci-01"], _rounds([{
            "group": "g", "round": 1, "phase": "initial", "openSeq": 1, "closeSeq": 2,
            "closed": True, "tracks": {"code": {"verdict": "PASS", "reviewedHead": "a" * 40}},
        }]))

        with mock.patch.object(ne_batches, "_current_head", return_value="b" * 40):
            view = self.view(package)

        row = view["batches"][0]
        self.assertTrue(row["head_drift"])
        self.assertTrue(any("审阅 HEAD " + "a" * 40 in alert and "evidence carry-forward" in alert
                            for alert in row["alerts"]))
        self.assertTrue(view["next"]["important"])
        self.assertIn("evidence carry-forward", view["next"]["command"])


class TrailAgentStatusTest(_PackageMixin, unittest.TestCase):
    def _dispatch(self, **overrides) -> dict:
        row = {"subject": "ticket:aci-01", "kind": "dispatch", "seq": 1,
               "dispatch_id": "dispatch-1", "candidate_id": "candidate-1", "mode": "implement",
               "chosen": "impl-1", "resource_keys": [], "receipt": "host-1",
               "outcome": "RUNNING", "worker": "impl-1", "returned": False}
        row.update(overrides)
        return row

    def test_trail_dispatch_with_receipt_is_confirmed_and_reusable(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"}, trail=[self._dispatch()])

        view = self.view(package)

        item = view["agents"]["items"][0]
        self.assertEqual((item["id"], item["source"], item["scope"], item["role"]),
                         ("dispatch-1", "trail", "aci-01", "implementer"))
        self.assertEqual(item["agent_id"], "host-1")
        self.assertEqual(item["registration_status"], "confirmed")
        self.assertEqual(item["status"], "active")
        recommendation = view["agents"]["reuse_recommendations"][0]
        self.assertEqual((recommendation["scope"], recommendation["role"]), ("aci-01", "implementer"))
        self.assertEqual(recommendation["agents"][0]["agent_id"], "host-1")
        self.assertNotIn("待补登记", render.status_text(view))

    def test_trail_dispatch_without_receipt_prompts_to_fill_trail(self) -> None:
        row = self._dispatch()
        row.pop("receipt")
        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"}, trail=[row])

        view = self.view(package)

        item = view["agents"]["items"][0]
        self.assertEqual(item["agent_id"], "unconfirmed")
        self.assertEqual(item["registration_status"], "unconfirmed")
        text = render.status_text(view)
        self.assertIn("待补登记", text)
        self.assertIn("trail", text)

    def test_previous_reviewers_keep_independence_reminder(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"}, trail=[self._dispatch(
            mode="verify", worker="reviewer-1", receipt="rev-1")])

        view = self.view(package)

        reviewers = view["agents"]["previous_reviewers"]
        self.assertEqual([row["agent_id"] for row in reviewers], ["rev-1"])
        self.assertIn("前驱审阅者（组织新审阅组时提醒保持独立性）", render.status_text(view))


class DegradedStateTest(_PackageMixin, unittest.TestCase):
    def test_symlink_paths_are_rejected(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "PENDING"})

        with mock.patch.object(Path, "is_symlink", lambda self: self.name == "state.json"):
            model, error = ne_facts.read_package_model(package)
            self.assertIsNone(model)
            self.assertIn("symlink state", error)

        rounds_path = package / "execution" / "initial" / "reviews" / "r1.rounds.json"
        with mock.patch.object(Path, "is_symlink",
                               lambda self: self.name.endswith(".rounds.json")):
            summary = ne_facts.read_rounds_summary(rounds_path)
            self.assertEqual(summary["status"], "undetermined")
            self.assertIn("symlink rounds", summary["reasons"][0])


class CliTest(_PackageMixin, unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
            encoding="utf-8", env=env, check=False)

    def test_status_json_and_text_output(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"})

        as_json = self._run("status", "--package", str(package), "--json")
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        payload = json.loads(as_json.stdout)
        self.assertEqual([stage["id"] for stage in payload["stages"]], STAGES)
        self.assertEqual([stage["id"] for stage in payload["pipeline"]], STAGES)
        self.assertEqual(payload["package"], f"docs/implementations/{FIXTURE.name}")
        self.assertEqual(payload["packagePath"], str(package.absolute()))
        for key in ("formatVersion", "attempt", "head", "blocking", "stages", "next",
                    "alternatives", "reminders", "tickets", "inFlight", "agents", "reviews", "warnings"):
            self.assertIn(key, payload)
        self.assertEqual(payload["formatVersion"], "3.7")

        as_text = self._run("status", "--package", str(package))
        self.assertEqual(as_text.returncode, 0, as_text.stderr)
        self.assertIn("Pipeline:", as_text.stdout)
        self.assertIn("下一步:", as_text.stdout)

    def test_main_reconfigures_console_streams_to_replace_unsupported_text(self) -> None:
        class ReconfigurableStream(io.StringIO):
            def __init__(self) -> None:
                super().__init__()
                self.error_mode = None

            def reconfigure(self, *, errors: str) -> None:
                self.error_mode = errors

        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"})
        stdout, stderr = ReconfigurableStream(), ReconfigurableStream()

        with mock.patch.object(sys, "stdout", stdout), mock.patch.object(sys, "stderr", stderr):
            result = dev_loop.main(["status", "--package", str(package)])

        self.assertEqual(result, 0)
        self.assertEqual(stdout.error_mode, "replace")
        self.assertEqual(stderr.error_mode, "replace")
        self.assertIn("下一步:", stdout.getvalue())

    def test_gate_pass_conflicts_with_gate_missing_or_incomplete_coverage(self) -> None:
        cases = (
            {"gate_present": False},
            {"terminal_coverage": False},
        )
        for extra in cases:
            with self.subTest(case=extra):
                facts_ = _pipeline_facts(verdict="pass", **extra)
                stages = {row["id"]: row for row in ne_engine.derive_pipeline(facts_)}
                self.assertEqual(stages["final-verify"]["status"], "attention")
                self.assertEqual(stages["gate"]["status"], "attention")
                self.assertEqual(stages["closeout"]["status"], "pending")


class DiagramTest(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(SCRIPT), "diagram", *args], capture_output=True,
                              text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, check=False)

    def test_transitions_reference_declared_stages_and_skill_is_in_sync(self) -> None:
        ids = set(engine.PIPELINE_STAGES)
        for edge in engine.PIPELINE["transitions"]:
            self.assertLessEqual({edge["src"], edge["dst"]}, ids)
        skill = SCRIPT.parents[1] / "references" / "pipeline.md"
        result = self._run("--sync-md", str(skill), "--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        stdout = self._run().stdout
        self.assertIn("flowchart TD", stdout)
        self.assertIn("正式审阅子流程", stdout)
        self.assertIn("tickets -.-> review", stdout)

    def test_review_subflow_matches_the_state_table(self) -> None:
        review = dev_loop.facts.review_workflow()
        self.assertEqual(len(review["situations"]), 13)
        self.assertEqual(dev_loop.diagram.review_conflicts(review), [])
        broken = {**review, "edges": review["edges"] + [["missing", "round-open", "x"]]}
        self.assertTrue(dev_loop.diagram.review_conflicts(broken))


class CloseoutChecksTest(_PackageMixin, unittest.TestCase):
    def _final(self, **overrides) -> dict:
        row = _terminal_summary("reviews/final.rounds.json", tracks=[{"track": "Track A", "verdict": "PASS"}])
        row["final_track_verdicts"] = {"Track A": "PASS", "Track C": "FAIL", "Track D": None}
        row.update(overrides)
        return row

    def test_final_pass_flags_tracks_whose_last_verdict_is_not_pass(self) -> None:
        actions = ne_closeout.final_pass_actions([self._final(review_next="review_rounds.py open --phase finding-closure")])
        self.assertEqual(len(actions), 1)
        self.assertTrue(actions[0]["important"])
        self.assertIn("Track C=FAIL", actions[0]["reason"])
        self.assertIn("Track D=未返回", actions[0]["reason"])
        self.assertEqual(actions[0]["command"], "review_rounds.py open --phase finding-closure")

    def test_final_pass_is_silent_when_all_pass_or_review_still_open(self) -> None:
        self.assertEqual(ne_closeout.final_pass_actions([self._final(final_track_verdicts={"Track A": "PASS"})]), [])
        self.assertEqual(ne_closeout.final_pass_actions([self._final(closed=False)]), [])
        self.assertEqual(ne_closeout.final_pass_actions([self._final(open_findings_count=2)]), [])
        self.assertEqual(ne_closeout.final_pass_actions([{**self._final(), "phase": "initial", "terminal": False}]), [])

    def test_rounds_summary_reports_each_tracks_last_verdict_across_closure_rounds(self) -> None:
        rounds = _rounds([
            _closed_round("g1", {"Track A": "PASS", "Track C": "FAIL"}),
            _closed_round("g1", {"Track C": "PASS"}, phase="finding-closure", number=2, open_seq=3),
        ])
        package = self.build({"aci-01": "SATISFIED", "aci-02": "PENDING"},
                             rounds={"reviews/final.rounds.json": rounds})
        summary = ne_facts.read_rounds_summary(package / "reviews" / "final.rounds.json")
        self.assertEqual(summary["final_track_verdicts"], {"Track A": "PASS", "Track C": "PASS"})

    def test_status_shows_preflight_from_the_terminal_stage(self) -> None:
        package = self.build({"aci-01": "SATISFIED", "aci-02": "PENDING"}, rounds={
            "execution/initial/reviews/final.rounds.json": _rounds([
                _closed_round("g1", {"Track A": "PASS", "Track C": "FAIL"})]),
        })
        report = {"ok": False, "line": "Gate preflight: 3 个缺口（journey 2，durable 1）",
                  "counts": {"journey": 2, "durable": 1}}
        with mock.patch.object(ne_closeout, "preflight_summary", return_value=report):
            view = engine.status_view(package)
            text = render.status_text(view)
        self.assertEqual(view["preflight"]["counts"], {"journey": 2, "durable": 1})
        self.assertIn("Gate preflight: 3 个缺口（journey 2，durable 1）", text)

    def test_status_alerts_on_runtime_drift_after_freeze(self) -> None:
        package = self.build({"aci-01": "PENDING", "aci-02": "BLOCKED"})
        (package / ".impl-package" / "gate-freeze.json").write_text("{}", encoding="utf-8")
        drift = {"object": "冻结头之后的运行时改动", "skill": "/impl-package:dev-with-track",
                 "command": "impl_package_state.py evidence add/carry-forward --freeze-reason <原因>",
                 "reason": "【重要】冻结头 abc 之后有 1 个运行时文件被改", "important": True, "kind": "freeze-drift"}
        with mock.patch.object(ne_closeout, "freeze_alert", return_value=drift):
            view = engine.status_view(package)
        self.assertEqual(view["actions"][0]["kind"], "freeze-drift")
        self.assertIn("【重要】", render.status_text(view))
        with mock.patch.object(ne_closeout, "freeze_alert", return_value=None):
            self.assertFalse(any(a.get("kind") == "freeze-drift" for a in engine.status_view(package)["actions"]))


if __name__ == "__main__":
    unittest.main()
