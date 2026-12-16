from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "backfill-stable-docs" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import collect_sources  # noqa: E402
import make_item_id  # noqa: E402
import stable_docs_config  # noqa: E402


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return result.stdout.strip()


class CollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name)
        self.linked_worktrees: list[Path] = []
        git(self.project, "init")
        git(self.project, "config", "user.email", "test@example.com")
        git(self.project, "config", "user.name", "Test")
        for value in ("docs/implementations/example", "docs/system-knowledge", "docs/module-knowledge"):
            (self.project / value).mkdir(parents=True, exist_ok=True)
        (self.project / "docs/system-knowledge/index.md").write_text("# System\n", encoding="utf-8")
        (self.project / "docs/module-knowledge/example.md").write_text("# Module\n", encoding="utf-8")
        self.config = {
            "targetBranch": "HEAD",
            "implementations": ["docs/implementations"],
            "stableDocs": {
                "systemKnowledge": ["docs/system-knowledge"],
                "contextKnowledge": [],
                "moduleKnowledge": ["docs/module-knowledge"],
            },
            "ignore": [],
            "records": {"pending": [], "done": "docs/done.json"},
        }
        (self.project / ".stable-docs-backfill.json").write_text(json.dumps(self.config), encoding="utf-8")
        git(self.project, "add", ".")
        git(self.project, "commit", "-m", "fixture")

    def tearDown(self) -> None:
        for worktree in self.linked_worktrees:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(worktree)],
                cwd=self.project,
                capture_output=True,
                check=False,
            )
        self.temp.cleanup()

    def _add_linked_worktree(self) -> Path:
        linked = Path(f"{self.project}-linked")
        git(self.project, "worktree", "add", "--detach", str(linked), "HEAD")
        self.linked_worktrees.append(linked)
        return linked

    def _state_payload(self, package_path: str, gate: dict | None) -> dict:
        return {
            "formatVersion": "3.7",
            "attempt": {"id": "initial", "plan": f"{package_path}/plan.yaml"},
            "attemptHistory": [
                {
                    "id": "initial",
                    "plan": f"{package_path}/plan.yaml",
                    "gate": gate,
                    "executionRecord": "execution/initial/execution-record.jsonl",
                }
            ],
            "tickets": {},
            "evidenceIndex": {},
            "activeCheckpoints": {},
            "acceptance": {"contractBaseline": {"head": "a" * 40, "files": {}}, "amendments": []},
        }

    def _write_state(self, package: Path, gate: dict | None) -> None:
        state_path = package / ".impl-package" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        package_path = package.resolve().relative_to(self.project.resolve()).as_posix()
        state_path.write_text(json.dumps(self._state_payload(package_path, gate)), encoding="utf-8")

    def _gate(self, commit: str, deltas: list[str] | dict | None = None, none: bool = False) -> dict:
        if isinstance(deltas, dict):
            durable = deltas.get("durableDeltas", [])
            reason = deltas.get("noDurableDeltaReason")
        elif none:
            durable, reason = [], "no durable project knowledge"
        else:
            durable = []
            for delta in deltas or ["DD-1: Example durable fact"]:
                delta_id, _, statement = delta.partition(": ")
                durable.append({"deltaId": delta_id, "statement": statement})
            reason = None
        return {
            "verdict": "pass",
            "comparisonCommit": commit,
            "reason": "fixture gate",
            "evidence": [],
            "durableDeltas": durable,
            "noDurableDeltaReason": reason,
        }

    def _write_gate(self, *, head: str | None = None, deltas: list[str] | dict | None = None, none: bool = False) -> str:
        commit = head or git(self.project, "rev-parse", "HEAD")
        package = self.project / "docs/implementations/example"
        package.mkdir(parents=True, exist_ok=True)
        self._write_state(package, self._gate(commit, deltas, none=none))
        return commit

    def _write_done(self, items: list[dict]) -> None:
        (self.project / "docs/done.json").write_text(json.dumps({"items": items}), encoding="utf-8")

    def _prepare_squash_target(self) -> None:
        self.config["targetBranch"] = "target"
        (self.project / ".stable-docs-backfill.json").write_text(json.dumps(self.config), encoding="utf-8")
        git(self.project, "add", ".stable-docs-backfill.json")
        git(self.project, "commit", "-m", "configure target branch")
        git(self.project, "branch", "target")
        git(self.project, "checkout", "-b", "feature")

    def _write_squash_feature(self) -> str:
        source = self.project / "src" / "Überblick.py"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("feature\n", encoding="utf-8")
        git(self.project, "add", "src")
        git(self.project, "commit", "-m", "implement feature")
        comparison = git(self.project, "rev-parse", "HEAD")
        self._write_gate(head=comparison)
        git(self.project, "add", "docs/implementations/example/.impl-package/state.json")
        git(self.project, "commit", "-m", "record gate")
        return comparison

    def test_config_uses_explicit_repository_relative_paths(self) -> None:
        validated = stable_docs_config.validate_config(self.config)
        self.assertEqual(validated["records"]["pending"], [])
        self.assertNotIn("reports", validated["records"])
        for invalid in ("C:/outside", "../outside", "docs/*"):
            changed = json.loads(json.dumps(self.config))
            changed["implementations"] = [invalid]
            with self.assertRaises(stable_docs_config.ConfigError):
                stable_docs_config.validate_config(changed)
        changed = json.loads(json.dumps(self.config))
        changed["ignore"] = [{"path": "docs/implementations/example", "owner": "repo-wide"}]
        with self.assertRaisesRegex(stable_docs_config.ConfigError, "owner, and reason"):
            stable_docs_config.validate_config(changed)
        changed["ignore"] = [{"path": "docs/implementations/example", "owner": "repo-wide", "reason": "fixture"}]
        validated = stable_docs_config.validate_config(changed)
        self.assertEqual(validated["ignore"][0]["owner"], "repo-wide")

    def test_pending_is_optional_and_reports_is_not_a_config_field(self) -> None:
        minimal = json.loads(json.dumps(self.config))
        del minimal["records"]["pending"]
        validated = stable_docs_config.validate_config(minimal)
        self.assertEqual(validated["records"]["pending"], [])
        with_reports = json.loads(json.dumps(self.config))
        with_reports["records"]["reports"] = "docs/reports"
        with self.assertRaisesRegex(stable_docs_config.ConfigError, "unknown records fields"):
            stable_docs_config.validate_config(with_reports)

    def test_inventory_enumerates_gap_catching_items_with_delta_ids(self) -> None:
        head = self._write_gate(deltas=["DD-1: Example durable fact"])
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["packageCount"], 1)
        row = inventory["packages"][0]
        self.assertEqual(row["gateRecognition"], "current")
        self.assertTrue(row["durableDeltaCandidate"])
        self.assertTrue(row["targetReachable"])
        self.assertEqual(row["targetReachableBy"], "ancestor")
        self.assertEqual(row["unreadableDeltaLines"], [])
        self.assertEqual(row["origin"], "gap-catching")
        self.assertEqual(inventory["gapCatchingCandidates"], ["docs/implementations/example::DD-1"])
        self.assertEqual(inventory["items"][0]["origin"], "gap-catching")
        self.assertEqual(inventory["items"][0]["status"], "candidate")
        self.assertEqual(inventory["items"][0]["comparisonCommit"], head)
        self.assertEqual(inventory["sourceWorktree"]["head"], head)
        self.assertEqual(inventory["config"]["source"], ".stable-docs-backfill.json")
        self.assertEqual(inventory["done"]["status"], "missing")

    def test_inventory_uses_linked_worktree_and_explicit_config(self) -> None:
        linked = self._add_linked_worktree()
        config_path = linked / "backfill.json"
        config_path.write_text(json.dumps(self.config), encoding="utf-8")
        package = linked / "docs/implementations/example"
        package.mkdir(parents=True, exist_ok=True)
        head = git(linked, "rev-parse", "HEAD")
        state_path = package / ".impl-package" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        gate = {
            "verdict": "pass",
            "comparisonCommit": head,
            "reason": "fixture gate",
            "evidence": [],
            "durableDeltas": [{"deltaId": "DD-1", "statement": "Linked workspace fact"}],
            "noDurableDeltaReason": None,
        }
        state_path.write_text(json.dumps(self._state_payload("docs/implementations/example", gate)), encoding="utf-8")

        inventory = collect_sources.collect_inventory(linked, config_path)

        self.assertEqual(inventory["sourceWorktree"]["path"], str(linked.resolve()))
        self.assertEqual(inventory["invokedWorktree"], str(linked.resolve()))
        self.assertEqual(inventory["config"]["source"], "backfill.json")
        self.assertEqual(inventory["gapCatchingCandidates"], ["docs/implementations/example::DD-1"])

    def test_gate_none_produces_no_candidates(self) -> None:
        self._write_gate(none=True)
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["gapCatchingCandidates"], [])
        self.assertEqual(inventory["durableDeltaCandidates"], [])
        self.assertEqual(inventory["packages"][0]["durableDeltaStatus"], "none")
        self.assertFalse(inventory["packages"][0]["gapCatchingCandidate"])

    def test_squash_merge_is_reachable_when_target_contains_gate_and_changed_paths(self) -> None:
        self._prepare_squash_target()
        self._write_squash_feature()
        git(self.project, "checkout", "target")
        git(self.project, "merge", "--squash", "feature")
        git(self.project, "commit", "-m", "squash feature")

        row = collect_sources.collect_inventory(self.project)["packages"][0]

        self.assertTrue(row["targetReachable"])
        self.assertEqual(row["targetReachableBy"], "squash")
        self.assertTrue(row["gapCatchingCandidate"])

    def test_gate_only_on_target_does_not_make_squash_comparison_reachable(self) -> None:
        self._prepare_squash_target()
        self._write_squash_feature()
        git(self.project, "checkout", "target")
        git(self.project, "checkout", "feature", "--", "docs/implementations/example/.impl-package/state.json")
        git(self.project, "commit", "-m", "copy gate only")

        row = collect_sources.collect_inventory(self.project)["packages"][0]

        self.assertFalse(row["targetReachable"])
        self.assertIsNone(row["targetReachableBy"])
        self.assertFalse(row["gapCatchingCandidate"])

    def test_target_independent_change_then_gate_copy_is_unreachable(self) -> None:
        self._prepare_squash_target()
        self._write_squash_feature()
        git(self.project, "checkout", "target")
        source = self.project / "src" / "Überblick.py"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("independent change\n", encoding="utf-8")
        git(self.project, "add", "src")
        git(self.project, "commit", "-m", "independent change")
        git(self.project, "checkout", "feature", "--", "docs/implementations/example/.impl-package/state.json")
        git(self.project, "commit", "-m", "copy gate only")

        row = collect_sources.collect_inventory(self.project)["packages"][0]

        self.assertFalse(row["targetReachable"])
        self.assertIsNone(row["targetReachableBy"])

    def test_squash_reachability_requires_target_gate_to_record_same_comparison(self) -> None:
        self._prepare_squash_target()
        comparison = self._write_squash_feature()
        git(self.project, "checkout", "target")
        git(self.project, "merge", "--squash", "feature")
        git(self.project, "commit", "-m", "squash feature")

        state_path = self.project / "docs/implementations/example/.impl-package/state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["attemptHistory"][0]["gate"]["comparisonCommit"] = git(self.project, "rev-parse", "feature")
        state_path.write_text(json.dumps(state), encoding="utf-8")
        row = collect_sources.collect_inventory(self.project)["packages"][0]

        self.assertFalse(row["targetReachable"])
        self.assertIsNone(row["targetReachableBy"])

    def test_squash_reachability_without_merge_base_is_unreachable(self) -> None:
        self._prepare_squash_target()
        self._write_squash_feature()
        tree = git(self.project, "rev-parse", "HEAD^{tree}")
        unrelated = git(self.project, "commit-tree", tree, "-m", "unrelated root")
        git(self.project, "branch", "unrelated", unrelated)
        self.config["targetBranch"] = "unrelated"
        (self.project / ".stable-docs-backfill.json").write_text(json.dumps(self.config), encoding="utf-8")

        row = collect_sources.collect_inventory(self.project)["packages"][0]

        self.assertFalse(row["targetReachable"])
        self.assertIsNone(row["targetReachableBy"])

    def test_unreadable_terminal_gate_durable_entries_need_manual_review(self) -> None:
        self._write_gate(deltas={"durableDeltas": [{"deltaId": "has space", "statement": "bad"}], "noDurableDeltaReason": None})

        inventory = collect_sources.collect_inventory(self.project)

        self.assertEqual(inventory["packages"][0]["durableDeltaStatus"], "empty")
        self.assertEqual(len(inventory["packages"][0]["unreadableDeltaLines"]), 1)
        self.assertEqual(inventory["manualDurableDeltaReviewCandidates"], ["example"])

    def test_pending_registry_is_optional_supplement_even_without_terminal_gate(self) -> None:
        (self.project / "docs/_pending.md").write_text("- docs/implementations/example::DD-1\n", encoding="utf-8")
        self.config["records"]["pending"] = ["docs/_pending.md"]
        (self.project / ".stable-docs-backfill.json").write_text(json.dumps(self.config), encoding="utf-8")
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["pendingRegistryCandidates"], ["docs/implementations/example::DD-1"])
        self.assertEqual(inventory["items"][0]["origin"], "pending-registry")
        self.assertTrue(inventory["packages"][0]["pendingRegistered"])
        self.assertFalse(inventory["packages"][0]["gapCatchingCandidate"])

    def test_empty_pending_does_not_block_gap_catching(self) -> None:
        self._write_gate(deltas=["DD-1: Fact"])
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["pending"], [])
        self.assertEqual(inventory["gapCatchingCandidates"], ["docs/implementations/example::DD-1"])

    def test_done_filters_gap_catching_and_does_not_repeat(self) -> None:
        head = self._write_gate(deltas=["DD-1: Fact", "DD-2: Other"])
        self._write_done([
            {
                "id": "docs/implementations/example::DD-1",
                "packagePath": "docs/implementations/example",
                "deltaId": "DD-1",
                "comparisonCommit": head,
                "disposition": "applied",
            }
        ])
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["gapCatchingCandidates"], ["docs/implementations/example::DD-2"])
        self.assertEqual(len(inventory["doneFilteredItems"]), 1)
        self.assertEqual(inventory["doneFilteredItems"][0]["id"], "docs/implementations/example::DD-1")
        self.assertIn("records.done", inventory["doneFilteredItems"][0]["doneFilterReason"])
        # Deleting pending (or having none) must not reintroduce the done item.
        self.assertNotIn("docs/implementations/example::DD-1", inventory["durableDeltaCandidates"])

    def test_done_filters_after_pending_removed(self) -> None:
        head = self._write_gate(deltas=["DD-1: Fact"])
        self._write_done([
            {
                "id": "docs/implementations/example::DD-1",
                "packagePath": "docs/implementations/example",
                "deltaId": "DD-1",
                "comparisonCommit": head,
                "disposition": "applied",
            }
        ])
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["gapCatchingCandidates"], [])
        self.assertEqual(inventory["doneFilteredItems"][0]["id"], "docs/implementations/example::DD-1")

    def test_done_without_comparison_commit_does_not_suppress_new_gate(self) -> None:
        head = self._write_gate(deltas=["DD-1: Fact"])
        self._write_done([{"id": "docs/implementations/example::DD-1", "disposition": "applied"}])
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["gapCatchingCandidates"], ["docs/implementations/example::DD-1"])
        self.assertEqual(inventory["items"][0]["comparisonCommit"], head)

    def test_new_comparison_commit_reopens_candidate(self) -> None:
        first = self._write_gate(deltas=["DD-1: Fact"])
        self._write_done([
            {
                "id": "docs/implementations/example::DD-1",
                "packagePath": "docs/implementations/example",
                "deltaId": "DD-1",
                "comparisonCommit": first,
                "disposition": "applied",
            }
        ])
        (self.project / "docs/module-knowledge/example.md").write_text("# Module\nupdated\n", encoding="utf-8")
        git(self.project, "add", ".")
        git(self.project, "commit", "-m", "patch")
        second = git(self.project, "rev-parse", "HEAD")
        self._write_gate(head=second, deltas=["DD-1: Fact revised"])
        inventory = collect_sources.collect_inventory(self.project)
        self.assertEqual(inventory["gapCatchingCandidates"], ["docs/implementations/example::DD-1"])
        self.assertEqual(inventory["items"][0]["comparisonCommit"], second)
        self.assertEqual(inventory["items"][0]["status"], "candidate")

    def test_pending_does_not_suppress_gap_catching(self) -> None:
        self._write_gate(deltas=["DD-1: Fact"])
        (self.project / "docs/_pending.md").write_text("- docs/implementations/example::DD-2\n", encoding="utf-8")
        self.config["records"]["pending"] = ["docs/_pending.md"]
        (self.project / ".stable-docs-backfill.json").write_text(json.dumps(self.config), encoding="utf-8")
        inventory = collect_sources.collect_inventory(self.project)
        self.assertIn("docs/implementations/example::DD-1", inventory["gapCatchingCandidates"])
        self.assertIn("docs/implementations/example::DD-2", inventory["pendingRegistryCandidates"])

    def test_readable_item_id_uses_source_and_delta(self) -> None:
        self.assertEqual(make_item_id.make_item_id("docs/implementations/example", "DD-1"), "docs/implementations/example::DD-1")
        with self.assertRaises(ValueError):
            make_item_id.make_item_id("../outside", "DD-1")

    def test_durable_deltas_from_state_gate_record(self) -> None:
        missing = collect_sources.durable_deltas_from_gate(None)
        self.assertEqual(missing["status"], "missing")
        none = collect_sources.durable_deltas_from_gate({
            "durableDeltas": [], "noDurableDeltaReason": "no durable project knowledge",
        })
        self.assertEqual(none["status"], "none")
        self.assertEqual(none["deltas"], [])
        empty = collect_sources.durable_deltas_from_gate({"durableDeltas": [], "noDurableDeltaReason": None})
        self.assertEqual(empty["status"], "empty")
        parsed = collect_sources.durable_deltas_from_gate({
            "durableDeltas": [
                {"deltaId": "DD-1", "statement": "Hello world"},
                {"deltaId": "DD-2", "statement": "Second"},
            ],
            "noDurableDeltaReason": None,
        })
        self.assertEqual(parsed["status"], "ok")
        self.assertEqual([row["deltaId"] for row in parsed["deltas"]], ["DD-1", "DD-2"])
        self.assertEqual(parsed["unreadableLines"], [])
        mixed = collect_sources.durable_deltas_from_gate({
            "durableDeltas": [{"deltaId": "DD-1", "statement": "readable"}, {"deltaId": "bad id", "statement": "x"}],
            "noDurableDeltaReason": None,
        })
        self.assertEqual(mixed["status"], "ok")
        self.assertEqual(len(mixed["unreadableLines"]), 1)

    def test_legacy_36_state_is_not_read(self) -> None:
        package = self.project / "docs/implementations/example"
        (package / ".impl-package").mkdir(parents=True, exist_ok=True)
        (package / ".impl-package/state.json").write_text(
            json.dumps({"formatVersion": "3.6", "attempt": {"id": "initial"}, "attemptHistory": []}),
            encoding="utf-8",
        )
        inventory = collect_sources.collect_inventory(self.project)
        row = inventory["packages"][0]
        self.assertEqual(row["gateRecognition"], "invalid")
        self.assertIn("3.7 only", row["reason"])
        self.assertEqual(inventory["manualGateReviewCandidates"], ["example"])
        self.assertEqual(inventory["gapCatchingCandidates"], [])


if __name__ == "__main__":
    unittest.main()
