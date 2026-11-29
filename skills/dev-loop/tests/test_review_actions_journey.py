"""CLI journey for formal review routing across process restarts."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tests" / "fixtures" / "impl-package-state"
PACKAGE_CLI = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "impl_package_state.py"
SITUATION_CLI = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "situation.py"
REVIEW_LEDGER = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "do-review" / "scripts" / "review_ledger.py"
REVIEW_ROUNDS = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "do-review" / "scripts" / "review_rounds.py"
DEV_LOOP = ROOT / "skills" / "dev-loop" / "scripts" / "dev_loop.py"


def _run(script: Path, *args: str, cwd: Path, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, str(script), *args], cwd=cwd, input=input_text,
        capture_output=True, text=True, encoding="utf-8", env=env, check=False,
    )
    if result.returncode:
        raise AssertionError(f"{script.name} {args} failed ({result.returncode}):\n{result.stderr}\n{result.stdout}")
    return result


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
    if result.returncode:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()


class ReviewActionsJourneyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="dev-loop-review-journey-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "test@example.invalid")
        _git(self.repo, "config", "user.name", "dev-loop journey")
        self.package = self.repo / "docs" / "implementations" / "20261129-dual-review"
        (self.package / "tickets").mkdir(parents=True)
        shutil.copy2(FIXTURE / "spec.md", self.package / "spec.md")
        plan = (FIXTURE / "plan.md").read_text(encoding="utf-8")
        (self.package / "plan.md").write_text(plan.replace("TKT-01", "T03"), encoding="utf-8")
        source_ticket = (FIXTURE / "tickets" / "01-source.md").read_text(encoding="utf-8")
        self._write_ticket("T03", source_ticket.replace("TKT-01", "T03").replace(
            "Required review: none", "Required review: independent code review"))
        self._write_ticket("T02", source_ticket.replace("TKT-01", "T02"))
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "fixture package contracts")

        plan_path = self.package.relative_to(self.repo).as_posix() + "/plan.md"
        _run(PACKAGE_CLI, "--package", str(self.package), "package", "init",
             "--attempt", "initial", "--plan", plan_path, cwd=self.repo)
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "initialize package")
        self.base = _git(self.repo, "rev-parse", "HEAD")
        (self.repo / "implementation.py").write_text("result = 'reviewable'\n", encoding="utf-8")
        _git(self.repo, "add", "implementation.py")
        _git(self.repo, "commit", "-m", "implement both tickets")
        self.head = _git(self.repo, "rev-parse", "HEAD")
        self.review_home = Path(self.temp.name) / "review-home"
        previous_home = os.environ.get("IMPL_PACKAGE_REVIEW_HOME")
        os.environ["IMPL_PACKAGE_REVIEW_HOME"] = str(self.review_home)
        self.addCleanup(
            lambda: os.environ.__setitem__("IMPL_PACKAGE_REVIEW_HOME", previous_home)
            if previous_home is not None else os.environ.pop("IMPL_PACKAGE_REVIEW_HOME", None)
        )
        self._append_ticket_return("T03", "return-T03", "dispatch-T03")
        self._append_ticket_return("T02", "return-T02", "dispatch-T02")

    def _write_ticket(self, ticket: str, text: str) -> None:
        filename = "01-t03.md" if ticket == "T03" else "02-t02.md"
        (self.package / "tickets" / filename).write_text(text, encoding="utf-8")

    def _append_ticket_return(self, ticket: str, return_id: str, dispatch_id: str) -> None:
        event = {
            "kind": "dispatch", "subject": f"ticket:{ticket}", "worker": f"worker-{ticket}",
            "dispatch_id": dispatch_id, "candidate_id": f"fixture-implementation-{ticket}",
            "mode": "implement", "chosen": "continue-implementation", "resource_keys": [],
            "receipt": {"worker_id": f"worker-{ticket}"}, "outcome": "RUNNING", "returned": False,
        }
        _run(PACKAGE_CLI, "--package", str(self.package), "trail", "append", cwd=self.repo,
             input_text=json.dumps(event, ensure_ascii=False))
        returned = {
            "kind": "worker-return", "subject": f"ticket:{ticket}", "outcome": "DONE",
            "of": dispatch_id, "return_id": return_id,
            "code_delta": {"base": self.base, "head": self.head},
            "consumption_id": f"consume-{ticket}",
        }
        _run(PACKAGE_CLI, "--package", str(self.package), "trail", "append", cwd=self.repo,
             input_text=json.dumps(returned, ensure_ascii=False))

    def _append_reviewer_dispatch(self, return_id: str, dispatch_id: str, worker: str) -> None:
        trail = self.package / "execution" / "initial" / "trail.jsonl"
        rows = [json.loads(line) for line in trail.read_text(encoding="utf-8").splitlines() if line.strip()]
        code_return = next(row for row in rows if row.get("kind") == "worker-return"
                           and row.get("return_id") == return_id)
        event = {
            "kind": "dispatch", "subject": code_return["subject"], "worker": worker,
            "dispatch_id": dispatch_id, "candidate_id": f"review:{return_id}",
            "mode": "verify", "chosen": "dispatch-delta-review", "resource_keys": [],
            "receipt": {"reviewer_id": worker}, "outcome": "RUNNING", "returned": False,
            "reviews": return_id, "code_delta": code_return["code_delta"],
            "consumption_id": code_return["consumption_id"],
        }
        _run(PACKAGE_CLI, "--package", str(self.package), "trail", "append", cwd=self.repo,
             input_text=json.dumps(event, ensure_ascii=False))
        situation = json.loads(_run(SITUATION_CLI, "render", "--package", str(self.package), "--json",
                                    cwd=self.repo).stdout)
        self.assertFalse(any(row.get("return_id") == return_id for row in situation["runnable"]
                             if row.get("source") == "pending-review"))

    def _review_ledger(self, slug: str) -> tuple[str, str]:
        created = json.loads(_run(
            REVIEW_LEDGER, "create", "--repo-root", str(self.repo), "--package", str(self.package),
            "--base", self.base, "--head", self.head, "--source",
            self.package.relative_to(self.repo).as_posix() + "/plan.md", "--slug", slug,
            "--mode", "Loop", "--round-cap", "3", "--timestamp", "2611291200", cwd=self.repo,
        ).stdout)
        ledger = created["ledgerPath"]
        return ledger, str(Path(ledger).with_suffix(".rounds.json").as_posix())

    def _report(self, ledger: str, track: str, verdict: str = "PASS") -> str:
        path = Path(ledger).parent / "reports" / f"{track}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"verdict: {verdict}\nreviewed-head: {self.head}\nreview-run: {Path(ledger).stem}\nreview-track: Track {track}\n",
            encoding="utf-8",
        )
        return str(path)

    def _status(self) -> tuple[dict, str]:
        result = _run(DEV_LOOP, "status", "--package", str(self.package), "--json", cwd=self.repo)
        return json.loads(result.stdout), result.stdout

    def _actions_for_return(self, status: dict, return_id: str) -> list[dict]:
        return [action for action in status["actions"] if action.get("return_id") == return_id]

    def test_formal_review_actions_follow_real_cli_round_lifecycle(self) -> None:
        status, _ = self._status()
        t03_action = self._actions_for_return(status, "return-T03")[0]
        self.assertTrue(t03_action["important"])
        self.assertEqual(t03_action["skill"], "/impl-package:do-review")
        self.assertIn("T03 需要正式审阅。先用 do-review 固定审阅版本、登记本轮轨道，再派 reviewer。",
                      t03_action["reason"])

        text = _run(DEV_LOOP, "status", "--package", str(self.package), cwd=self.repo).stdout
        self.assertIn("【重要】T03", text, text)
        self.assertLess(text.index("【重要】T03"), text.index("Pipeline:"))
        self.assertEqual(status["next_step"]["command"], "/impl-package:do-review")

        _run(DEV_LOOP, "batch", "register", "--package", str(self.package), "--batch-id", "t03-review",
             "--ticket", "T03", "--return-id", "return-T03", "--json", cwd=self.repo)
        status, _ = self._status()
        t03_action = self._actions_for_return(status, "return-T03")[0]
        self.assertTrue(t03_action["important"])
        self.assertIn("先用 do-review 固定审阅版本", t03_action["reason"])

        missing_rounds = "execution/initial/reviews/missing.rounds.json"
        _run(DEV_LOOP, "batch", "update", "--package", str(self.package), "--batch-id", "t03-review",
             "--rounds-file", missing_rounds, "--json", cwd=self.repo)
        uncertain, _ = self._status()
        t03_action = self._actions_for_return(uncertain, "return-T03")[0]
        self.assertEqual(t03_action["command"], "核对已有审阅轮次")
        self.assertIn("不要重复开轮", t03_action["reason"])
        _run(DEV_LOOP, "batch", "update", "--package", str(self.package), "--batch-id", "t03-review",
             "--rounds-file", "", "--json", cwd=self.repo)

        ledger, rounds_file = self._review_ledger("t03-review")
        common = ("--package", str(self.package), "--ledger", ledger)
        _run(REVIEW_ROUNDS, "open", *common, "--group", "g1", "--phase", "initial",
             "--track", "A", "--track", "C", "--track", "D", cwd=self.repo)
        recovered, _ = self._status()
        unlinked_action = self._actions_for_return(recovered, "return-T03")[0]
        self.assertFalse(unlinked_action["important"])
        self.assertEqual(unlinked_action["command"], "核对已有审阅轮次")
        self.assertIn("batch update", unlinked_action["reason"])
        self.assertIn("不要重复开轮", unlinked_action["reason"])

        _run(DEV_LOOP, "batch", "update", "--package", str(self.package), "--batch-id", "t03-review",
             "--rounds-file", rounds_file, "--json", cwd=self.repo)
        self._append_reviewer_dispatch("return-T03", "review-dispatch-T03-A", "reviewer-A")
        for track in ("A", "C"):
            _run(REVIEW_ROUNDS, "record", *common, "--group", "g1", "--track", track,
                 "--verdict", "PASS", "--report", self._report(ledger, track), cwd=self.repo)

        partial, _ = self._status()
        t03_action = self._actions_for_return(partial, "return-T03")[0]
        self.assertTrue(t03_action["important"])
        self.assertIn("T03 还差 D 轨；收齐并关轮后再统一分诊。T02 现在可继续。", t03_action["reason"])
        self.assertIn("return-T02", {action.get("return_id") for action in partial["actions"]})

        rerun, _ = self._status()
        self.assertEqual(rerun["actions"], partial["actions"])
        self.assertEqual(rerun["next_step"], partial["next_step"])

        _run(REVIEW_ROUNDS, "record", *common, "--group", "g1", "--track", "D",
             "--verdict", "INCOMPLETE", "--report", self._report(ledger, "D", "INCOMPLETE"), cwd=self.repo)
        _run(REVIEW_ROUNDS, "close", *common, "--group", "g1", cwd=self.repo)
        closed, _ = self._status()
        triage = self._actions_for_return(closed, "return-T03")[0]
        self.assertFalse(triage["important"])
        self.assertIn("待统一分诊", triage["reason"])
        self.assertNotIn("【重要】T03", _run(DEV_LOOP, "status", "--package", str(self.package), cwd=self.repo).stdout)

        t02 = self._actions_for_return(closed, "return-T02")
        self.assertEqual(len(t02), 1)
        self.assertEqual(t02[0]["skill"], "Dispatcher")
        self.assertIn("delta review", t02[0]["reason"])
        self.assertIn("若实现中触及 material risk", t02[0]["reason"])
        self.assertIn("不可逆外部副作用", t02[0]["reason"])
        self.assertNotEqual(t02[0]["skill"], "/impl-package:do-review")

    def test_closed_pass_round_points_to_fresh_group_action_until_converged(self) -> None:
        _run(DEV_LOOP, "batch", "register", "--package", str(self.package), "--batch-id", "t03-pass",
             "--ticket", "T03", "--return-id", "return-T03", "--json", cwd=self.repo)
        ledger, rounds_file = self._review_ledger("t03-pass")
        common = ("--package", str(self.package), "--ledger", ledger)
        _run(REVIEW_ROUNDS, "open", *common, "--group", "g1", "--phase", "initial",
             "--track", "A", "--track", "C", cwd=self.repo)
        _run(DEV_LOOP, "batch", "update", "--package", str(self.package), "--batch-id", "t03-pass",
             "--rounds-file", rounds_file, "--json", cwd=self.repo)
        self._append_reviewer_dispatch("return-T03", "review-dispatch-T03-A", "reviewer-A")
        for track in ("A", "C"):
            _run(REVIEW_ROUNDS, "record", *common, "--group", "g1", "--track", track,
                 "--verdict", "PASS", "--report", self._report(ledger, track), cwd=self.repo)
        _run(REVIEW_ROUNDS, "close", *common, "--group", "g1", cwd=self.repo)

        status, _ = self._status()
        action = self._actions_for_return(status, "return-T03")[0]
        self.assertEqual(action["skill"], "/impl-package:do-review")
        self.assertEqual(action["command"], "/impl-package:do-review")
        self.assertFalse(action["important"])
        self.assertIn("group g1 未收敛", action["reason"])
        self.assertIn("open a fresh group (--succeeds g1)", action["reason"])


class AgentTrailJourneyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="dev-loop-agent-trail-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "test@example.invalid")
        _git(self.repo, "config", "user.name", "dev-loop journey")
        self.package = self.repo / "docs" / "implementations" / "20261129-agent-trail"
        self.package.mkdir(parents=True)
        shutil.copy2(FIXTURE / "plan.md", self.package / "plan.md")
        shutil.copy2(FIXTURE / "spec.md", self.package / "spec.md")
        shutil.copytree(FIXTURE / "tickets", self.package / "tickets")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "fixture package contracts")
        plan_path = self.package.relative_to(self.repo).as_posix() + "/plan.md"
        _run(PACKAGE_CLI, "--package", str(self.package), "package", "init",
             "--attempt", "initial", "--plan", plan_path, cwd=self.repo)
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "initialize package")

        self._append_dispatch("dispatch-01", "candidate-01", "TKT-01", "worker-A", "verify")
        self._append_return("dispatch-01", "return-01", "TKT-01")
        self._append_dispatch("dispatch-02", "candidate-02", "TKT-03", "worker-B", "verify")
        self._age_dispatch("dispatch-02", 61)

        _run(DEV_LOOP, "agent", "register", "--package", str(self.package), "--id", "dispatch-01",
             "--role", "implementer", "--scope", "TKT-04", "--host", "codex",
             "--agent-id", "host-A", "--model", "opus", "--effort", "high", "--json", cwd=self.repo)
        _run(DEV_LOOP, "agent", "replace", "--package", str(self.package), "--id", "dispatch-01",
             "--new-id", "successor-A", "--handoff-note", "replacement fixture", cwd=self.repo)
        _run(DEV_LOOP, "agent", "register", "--package", str(self.package), "--id", "manual-agent",
             "--role", "reviewer", "--scope", "TKT-03", "--host", "codex",
             "--agent-id", "manual-host", "--model", "sonnet", cwd=self.repo)

    def _append_dispatch(self, dispatch_id: str, candidate_id: str, ticket: str,
                         worker: str, mode: str) -> None:
        event = {"kind": "dispatch", "subject": f"ticket:{ticket}", "worker": worker,
                 "dispatch_id": dispatch_id, "candidate_id": candidate_id, "mode": mode,
                 "chosen": "review-ticket", "resource_keys": [],
                 "receipt": {"worker_id": worker}, "outcome": "RUNNING", "returned": False}
        _run(PACKAGE_CLI, "--package", str(self.package), "trail", "append", cwd=self.repo,
             input_text=json.dumps(event, ensure_ascii=False))

    def _append_return(self, dispatch_id: str, return_id: str, ticket: str) -> None:
        event = {"kind": "worker-return", "subject": f"ticket:{ticket}", "outcome": "DONE",
                 "of": dispatch_id, "return_id": return_id}
        _run(PACKAGE_CLI, "--package", str(self.package), "trail", "append", cwd=self.repo,
             input_text=json.dumps(event, ensure_ascii=False))

    def _age_dispatch(self, dispatch_id: str, minutes: int) -> None:
        trail = self.package / "execution" / "initial" / "trail.jsonl"
        rows = [json.loads(line) for line in trail.read_text(encoding="utf-8").splitlines() if line.strip()]
        old = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="seconds").replace("+00:00", "Z")
        for row in rows:
            if row.get("dispatch_id") == dispatch_id:
                row["ts"] = old
        trail.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                                  for row in rows), encoding="utf-8")

    def _status(self) -> tuple[dict, str]:
        result = _run(DEV_LOOP, "status", "--package", str(self.package), "--json", cwd=self.repo)
        return json.loads(result.stdout), result.stdout

    def test_trail_agents_timeout_config_and_manual_fallback(self) -> None:
        status, _ = self._status()
        items = status["agents"]["items"]
        dispatch_one = next(row for row in items if row.get("dispatch_id") == "dispatch-01")
        dispatch_two = next(row for row in items if row.get("dispatch_id") == "dispatch-02")
        manual = next(row for row in items if row.get("id") == "manual-agent")

        self.assertEqual(dispatch_one["source"], "trail")
        self.assertEqual(dispatch_one["subject"], "ticket:TKT-01")
        self.assertEqual(dispatch_one["scope"], "TKT-01")
        self.assertEqual(dispatch_one["role"], "reviewer")
        self.assertTrue(dispatch_one["returned"])
        self.assertEqual(dispatch_one["model"], "opus")
        self.assertEqual(dispatch_one["effort"], "high")
        self.assertEqual(dispatch_one["replaced_by"], "successor-A")

        self.assertFalse(dispatch_two["returned"])
        self.assertEqual(dispatch_two["worker"], "worker-B")
        self.assertEqual(dispatch_two["registration_status"], "unconfirmed")
        self.assertEqual(dispatch_two["agent_id"], "unconfirmed")
        self.assertEqual(manual["source"], "profile")
        self.assertNotIn("dispatch_id", manual)
        self.assertEqual(status["in_flight_timeout_minutes"], 60)
        self.assertEqual([row["dispatch_id"] for row in status["in_flight_dispatches"]], ["dispatch-02"])
        self.assertEqual(status["in_flight_dispatches"][0]["waiting_minutes"], 61)
        self.assertTrue(status["in_flight_dispatches"][0]["important"])
        self.assertIn("worker-B 派出 61 分钟未返回：核对代理是否仍在运行、消息是否送达，再决定续派或替换。",
                      status["in_flight_dispatches"][0]["alert"])
        self.assertIn("默认回退：实施代理连续 502 停滞时可换 terra high 接手同一 worktree，并用 agent replace 登记。",
                      status["routing_hint"])

        recommendation = next(row for row in status["agents"]["reuse_recommendations"]
                              if row["scope"] == "TKT-03" and row["role"] == "reviewer")
        self.assertIn("dispatch-02", [row["id"] for row in recommendation["agents"]])
        before = status["next_step"]
        text = _run(DEV_LOOP, "status", "--package", str(self.package), cwd=self.repo).stdout
        self.assertIn("【重要】worker-B 派出 61 分钟未返回：核对代理是否仍在运行、消息是否送达，再决定续派或替换。", text)
        self.assertIn("host agent_id 未确认 / 待补登记", text)
        agent_list = json.loads(_run(DEV_LOOP, "agent", "list", "--package", str(self.package),
                                     "--json", cwd=self.repo).stdout)
        self.assertIn("dispatch-02", [row.get("dispatch_id") for row in agent_list["items"]])

        _run(DEV_LOOP, "config", "set-inflight-timeout", "--package", str(self.package),
             "--minutes", "90", "--json", cwd=self.repo)
        configured = json.loads(_run(DEV_LOOP, "config", "show", "--package", str(self.package),
                                     "--json", cwd=self.repo).stdout)
        self.assertEqual(configured["profile"]["in_flight_timeout_minutes"], 90)
        after, _ = self._status()
        self.assertEqual(after["in_flight_dispatches"][0]["important"], False)
        self.assertEqual(after["next_step"], before)


if __name__ == "__main__":
    unittest.main()
