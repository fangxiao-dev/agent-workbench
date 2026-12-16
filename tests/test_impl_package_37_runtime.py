"""Focused 3.7 runtime tests (L1): state write path, gate, render, hard evidence/contract checks."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugin-marketplace/plugins/impl-package/scripts"
CLI = SCRIPTS / "impl_package_state.py"
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"
HOOKS = ROOT / "plugin-marketplace/plugins/impl-package/hooks"
HOOK = HOOKS / "impl_package_hooks.py"
sys.path.insert(0, str(SCRIPTS))
from impl_package_runtime import cmd_gate, engine, package_model  # noqa: E402
from impl_package_runtime.state_core import StateError  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, encoding="utf-8")
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()


def _edit_acceptance(pkg: Path, mutate) -> None:
    path = pkg / "acceptance.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    mutate(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _journey(data: dict, journey_id: str) -> dict:
    return next(item for item in data["journeys"] if item["id"] == journey_id)


class Runtime37Tests(unittest.TestCase):
    def _build_repo(self, *, initialize: bool = True, mutate_acceptance=None):
        temp = tempfile.TemporaryDirectory(prefix="pkg37-rt-")
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name) / "repo"
        repo.mkdir()
        pkg = repo / FIXTURE.name
        plan_text = (FIXTURE / "plan.yaml").read_text(encoding="utf-8")
        plan_text = plan_text.replace(
            "  ownerApproval:\n    status: pending\n    statement: null",
            "  ownerApproval:\n    status: approved\n    statement: Owner approved",
            1,
        )
        pkg.mkdir()
        for source in FIXTURE.rglob("*"):
            if source.is_file():
                target = pkg / source.relative_to(FIXTURE)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())
        (pkg / "plan.yaml").write_text(plan_text, encoding="utf-8")
        if mutate_acceptance is not None:
            _edit_acceptance(pkg, mutate_acceptance)
        artifacts = pkg / "artifacts"
        artifacts.mkdir()
        (artifacts / "screen.png").write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        (artifacts / "setup.txt").write_text("setup ok\n", encoding="utf-8")
        (artifacts / "result.json").write_text('{"ok": true}\n', encoding="utf-8")
        (artifacts / "evidence.md").write_text("evidence\n", encoding="utf-8")
        _git(repo, "init")
        _git(repo, "config", "user.email", "runtime37@example.com")
        _git(repo, "config", "user.name", "Runtime 37")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "fixture")
        revision = _git(repo, "rev-parse", "HEAD")
        if initialize:
            engine.command_init(pkg, "initial", f"{pkg.name}/plan.yaml")
        return repo, pkg, revision

    def _add(self, pkg: Path, record: dict) -> dict:
        return engine.command_evidence_add(pkg, json.dumps(record, ensure_ascii=False))

    def _setup(self, pkg: Path, run_id: str, revision: str, *, environment: str = "local") -> dict:
        return self._add(pkg, {
            "kind": "run-setup", "runId": run_id, "artifact": "artifacts/setup.txt",
            "revision": revision, "environment": environment, "conclusion": "supporting",
        })

    def _page_record(self, revision: str, *, run_id: str = "r1", journey_id: str = "J1",
                     step_id: str = "J1-S1", actor: str = "店长 A",
                     entry: str = "/workspace/todos", environment: str = "local",
                     artifact: str = "artifacts/screen.png", manual_by: str | None = "walker",
                     **extra) -> dict:
        record = {
            "kind": "journey-step", "runId": run_id, "journeyId": journey_id, "stepId": step_id,
            "actor": actor, "entry": entry, "surface": "page", "artifact": artifact,
            "revision": revision, "environment": environment, "conclusion": "supporting",
        }
        if manual_by is not None:
            record["manualBy"] = manual_by
        record.update(extra)
        return record

    def _write_state(self, pkg: Path, state: dict) -> None:
        (pkg / ".impl-package/state.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def _state(self, pkg: Path) -> dict:
        return json.loads((pkg / ".impl-package/state.json").read_text(encoding="utf-8"))

    def _cli(self, repo: Path, pkg: Path, *args: str, input_text: str | None = None):
        return subprocess.run(
            [sys.executable, str(CLI), "--package", str(pkg), *args],
            cwd=repo, input=input_text, text=True, capture_output=True, encoding="utf-8",
        )

    # -- init / state shape / publication ---------------------------------

    def test_init_records_3_7_state_and_publishes_tickets(self) -> None:
        repo, pkg, revision = self._build_repo(initialize=False)
        before = [p for p in (pkg / "tickets").glob("*.yaml") if "publicationStatus: draft" in p.read_text(encoding="utf-8")]
        self.assertEqual(len(before), 2)
        engine.command_init(pkg, "initial", f"{pkg.name}/plan.yaml")
        state = self._state(pkg)
        self.assertEqual(set(state), {
            "formatVersion", "attempt", "attemptHistory", "tickets", "evidenceIndex",
            "activeCheckpoints", "acceptance",
        })
        self.assertEqual(state["formatVersion"], "3.7")
        self.assertEqual(state["attempt"], {"id": "initial", "plan": f"{pkg.name}/plan.yaml"})
        self.assertEqual(state["attemptHistory"], [{
            "id": "initial", "plan": f"{pkg.name}/plan.yaml", "gate": None,
            "executionRecord": "execution/initial/execution-record.jsonl",
        }])
        self.assertNotIn("predecessors", state)
        self.assertEqual(set(state["acceptance"]), {"contractBaseline", "amendments"})
        self.assertEqual(
            set(state["acceptance"]["contractBaseline"]["files"]),
            {"decision.md", "spec.md", "package.yaml", "acceptance.yaml", "contract-design.yaml"},
        )
        for name, blob in state["acceptance"]["contractBaseline"]["files"].items():
            self.assertEqual(blob, _git(repo, "hash-object", str(pkg / name)))
        for ticket_path in (pkg / "tickets").glob("*.yaml"):
            self.assertIn("publicationStatus: approved", ticket_path.read_text(encoding="utf-8"))
        record_path = pkg / "execution/initial/execution-record.jsonl"
        self.assertTrue(record_path.is_file())
        self.assertEqual(record_path.read_text(encoding="utf-8"), "")
        for retired in ("progress.md", "gate.md", "execution/initial/execution-record.md"):
            self.assertFalse((pkg / retired).exists(), retired)

    # -- render / refresh-progress / judgment -----------------------------

    def test_render_views_stdout_only_and_refresh_progress_retired(self) -> None:
        repo, pkg, revision = self._build_repo()
        package_rel = pkg.resolve().relative_to(repo.resolve()).as_posix()
        result = self._cli(repo, pkg, "recovery", "judgment", "--no-situation", input_text=json.dumps({
            "purpose": "judgment", "title": "Note", "content": "keep narrow",
            "evidence": [f"{package_rel}/artifacts/setup.txt"],
        }, ensure_ascii=False))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["recordId"], "initial-ER-1")
        lines = (pkg / "execution/initial/execution-record.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        stored = json.loads(lines[0])
        self.assertEqual((stored["id"], stored["seq"], stored["purpose"]), ("initial-ER-1", 1, "judgment"))
        repeat = engine.command_er_add(pkg, json.dumps({
            "purpose": "judgment", "title": "Note", "content": "keep narrow",
            "evidence": [f"{package_rel}/artifacts/setup.txt"],
        }, ensure_ascii=False))
        self.assertTrue(repeat["idempotent"])

        rendered = self._cli(repo, pkg, "package", "render", "--view", "execution-record", "--no-situation")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertTrue(rendered.stdout.startswith("# Execution Record · initial"))
        self.assertIn("keep narrow", rendered.stdout)
        self.assertNotIn("lifecycle", rendered.stdout.lower())

        progress = self._cli(repo, pkg, "package", "render", "--view", "progress", "--no-situation")
        self.assertEqual(progress.returncode, 0, progress.stderr)
        self.assertTrue(progress.stdout.startswith("# Attempt Progress · initial"))
        self.assertIn("Lifecycle: active", progress.stdout)
        self.assertIn("aci-01", progress.stdout)

        retired = self._cli(repo, pkg, "package", "refresh-progress", "--no-situation")
        self.assertNotEqual(retired.returncode, 0)
        self.assertIn("package render --view progress", retired.stderr)
        unknown = self._cli(repo, pkg, "package", "render", "--view", "progress", "--attempt", "nope", "--no-situation")
        self.assertNotEqual(unknown.returncode, 0)
        for name in ("progress.md", "gate.md", "execution/initial/execution-record.md"):
            self.assertFalse((pkg / name).exists())

    # -- evidence hard checks: git ancestry -------------------------------

    def test_evidence_revision_must_be_ancestor_of_comparison_commit(self) -> None:
        repo, pkg, revision = self._build_repo()
        tree = _git(repo, "rev-parse", "HEAD^{tree}")
        other = _git(repo, "commit-tree", tree, "-m", "orphan")
        with self.assertRaises(StateError) as ctx:
            self._setup(pkg, "r-orphan", other)
        self.assertIn("is not an ancestor of current HEAD", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, {
                "kind": "suite", "suiteId": "S-dismiss-unit", "artifact": "artifacts/setup.txt",
                "revision": other, "environment": "vitest 单元（无数据库）", "conclusion": "supporting",
            })
        self.assertIn("is not an ancestor", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(other))
        self.assertIn("is not an ancestor", str(ctx.exception))
        self.assertEqual(self._setup(pkg, "r1", revision)["evidenceKey"], "run-setup:r1")

    # -- evidence hard checks: artifacts, SHA-256, review-home, surfaces --

    def test_artifact_existence_file_sha256_review_home_and_surfaces(self) -> None:
        def mutate(data: dict) -> None:
            j4 = _journey(data, "J4")
            j4["steps"][0]["entryType"] = "file"
            j4["steps"][0]["control"] = None
            j4["steps"][1]["entryType"] = "record"
            j4["steps"][1]["control"] = None

        repo, pkg, revision = self._build_repo(mutate_acceptance=mutate)
        self._setup(pkg, "r1", revision)
        self._setup(pkg, "r4", revision)
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, {
                "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S1",
                "actor": "店长", "entry": "/workspace/todos", "surface": "file",
                "artifact": "artifacts/missing.json", "revision": revision,
                "environment": "local", "conclusion": "supporting",
            })
        self.assertIn("must be an existing package file", str(ctx.exception))
        added = self._add(pkg, {
            "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S1",
            "actor": "店长", "entry": "/workspace/todos", "surface": "file",
            "artifact": "artifacts/result.json", "revision": revision,
            "environment": "local", "conclusion": "supporting",
        })
        self.assertEqual(added["evidenceKey"], "journey:r4:J4-S1")
        record = self._state(pkg)["evidenceIndex"]["journey:r4:J4-S1"][0]
        digest = hashlib.sha256((pkg / "artifacts/result.json").read_bytes()).hexdigest()
        self.assertEqual(record["artifactSha256"], digest)
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, {
                "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S1",
                "actor": "店长", "entry": "/workspace/todos", "surface": "file",
                "artifact": "artifacts/result.json", "revision": revision,
                "environment": "local", "conclusion": "supporting", "artifactSha256": "a" * 64,
            })
        self.assertIn("artifactSha256", str(ctx.exception))
        with self.assertRaises(StateError):
            self._add(pkg, {
                "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S1",
                "actor": "店长", "entry": "/workspace/todos", "surface": "file",
                "artifact": "artifacts/evidence.md", "revision": revision,
                "environment": "local", "conclusion": "supporting",
            })
        (pkg / "artifacts/result.json").write_text('{"ok": false}\n', encoding="utf-8")
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("does not match artifactSha256", str(ctx.exception))
        (pkg / "artifacts/result.json").write_text('{"ok": true}\n', encoding="utf-8")

        # R1 test-output evidence on a page step
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(
                revision, run_id="r1", step_id="J1-S1", manual_by=None,
                artifact="artifacts/setup.txt", testFile="a.spec.ts", testCase="case",
            ))
        self.assertIn("only valid with route R1", str(ctx.exception))
        self._add(pkg, self._page_record(
            revision, run_id="r1", step_id="J1-S1", manual_by=None,
            artifact="artifacts/setup.txt", route="R1", testFile="a.spec.ts", testCase="case",
        ))
        # api surface rejects manualBy and bypasses the entry-type surface mapping
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, {
                "kind": "journey-step", "runId": "r1", "journeyId": "J1", "stepId": "J1-S2",
                "actor": "店长 A", "entry": "同一行", "surface": "api",
                "artifact": "artifacts/setup.txt", "revision": revision,
                "environment": "local", "conclusion": "supporting", "manualBy": "walker",
            })
        self.assertIn("cannot include manualBy or artifactSha256", str(ctx.exception))
        # log surface (record step) rejects manualBy and mismatched surfaces
        self._add(pkg, {
            "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S1",
            "actor": "店长", "entry": "/workspace/todos", "surface": "file",
            "artifact": "artifacts/result.json", "revision": revision,
            "environment": "local", "conclusion": "supporting", "outputRef": "day-1",
        })
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, {
                "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S2",
                "actor": "店长", "entry": "同页", "surface": "log",
                "artifact": "artifacts/setup.txt", "revision": revision,
                "environment": "local", "conclusion": "supporting", "manualBy": "walker", "inputRef": "day-1",
            })
        self.assertIn("log Journey evidence cannot include manualBy or artifactSha256", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, {
                "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S2",
                "actor": "店长", "entry": "同页", "surface": "page",
                "artifact": "artifacts/screen.png", "manualBy": "walker", "revision": revision,
                "environment": "local", "conclusion": "supporting", "inputRef": "day-1",
            })
        self.assertIn("requires surface=log", str(ctx.exception))
        self._add(pkg, {
            "kind": "journey-step", "runId": "r4", "journeyId": "J4", "stepId": "J4-S2",
            "actor": "店长", "entry": "同页", "surface": "log",
            "artifact": "artifacts/setup.txt", "revision": revision,
            "environment": "local", "conclusion": "supporting", "inputRef": "day-1",
        })

        # review-home syntax and applicability
        good = self._add(pkg, {
            "kind": "review", "ticket": "aci-01", "artifact": "review-home:reports/r1.md",
            "revision": revision, "environment": "local", "conclusion": "supporting",
        })
        self.assertEqual(good["evidenceKey"], "review:aci-01")
        for artifact in ("review-home:../escape.md", "review-home:/abs/r.md", "review-home:C:/x.md"):
            with self.assertRaises(StateError) as ctx:
                self._add(pkg, {
                    "kind": "review", "ticket": "aci-01", "artifact": artifact,
                    "revision": revision, "environment": "local", "conclusion": "supporting",
                })
            self.assertIn("review-home", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, {
                "kind": "suite", "suiteId": "S-dismiss-unit", "artifact": "review-home:reports/r.md",
                "revision": revision, "environment": "vitest 单元（无数据库）", "conclusion": "supporting",
            })
        self.assertIn("only valid for review evidence", str(ctx.exception))

    def test_manual_by_page_rules_and_playwright_trace(self) -> None:
        repo, pkg, revision = self._build_repo()
        self._setup(pkg, "r1", revision)
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, artifact="artifacts/setup.txt"))
        self.assertIn("manualBy requires a package image artifact", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, manual_by=None, artifact="artifacts/setup.txt"))
        self.assertIn("requires a Playwright trace .zip or manualBy", str(ctx.exception))
        trace_path = pkg / "artifacts/trace.zip"
        with zipfile.ZipFile(trace_path, "w") as archive:
            archive.writestr("notes.txt", "nothing")
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, manual_by=None, artifact="artifacts/trace.zip"))
        self.assertIn("未包含 *.trace", str(ctx.exception))
        with zipfile.ZipFile(trace_path, "w") as archive:
            archive.writestr("trace.trace", json.dumps({
                "type": "before", "method": "click", "params": {"selector": "text=别的"},
            }) + "\n")
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, manual_by=None, artifact="artifacts/trace.zip"))
        self.assertIn("Playwright trace must contain", str(ctx.exception))
        with zipfile.ZipFile(trace_path, "w") as archive:
            archive.writestr("trace.trace", "not json\n")
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, manual_by=None, artifact="artifacts/trace.zip"))
        self.assertIn("Playwright trace JSONL 无法解析", str(ctx.exception))
        with zipfile.ZipFile(trace_path, "w") as archive:
            archive.writestr("trace.trace", "\n".join([
                json.dumps({"type": "frame-snapshot", "snapshot": {}}),
                json.dumps({"type": "before", "method": "click", "params": {
                    "selector": "text=“现金日报”项目行 → 展开待办",
                }}),
            ]) + "\n")
        added = self._add(pkg, self._page_record(revision, manual_by=None, artifact="artifacts/trace.zip"))
        self.assertEqual(added["evidenceKey"], "journey:r1:J1-S1")

    # -- cross-record hard checks (run-setup, env, handoff chain) ---------

    def test_cross_record_run_setup_and_environment_checks(self) -> None:
        repo, pkg, revision = self._build_repo()
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, run_id="r-missing"))
        self.assertIn("缺少有效 run-setup", str(ctx.exception))
        self._setup(pkg, "r1", revision, environment="local")
        with self.assertRaises(StateError) as ctx:
            self._setup(pkg, "r1", revision, environment="other")
        self.assertIn("must use one environment", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, run_id="r1", environment="other"))
        self.assertIn("缺少有效 run-setup", str(ctx.exception))

        base_journey = {
            "kind": "journey-step", "runId": "r1", "journeyId": "J1", "stepId": "J1-S1",
            "actor": "店长 A", "entry": "/workspace/todos", "surface": "page",
            "artifact": "artifacts/screen.png", "manualBy": "walker",
            "revision": revision, "environment": "local", "conclusion": "supporting",
        }
        base_setup = {
            "kind": "run-setup", "runId": "r1", "artifact": "artifacts/setup.txt",
            "revision": revision, "environment": "local", "conclusion": "supporting",
        }
        state = self._state(pkg)
        state["evidenceIndex"] = {"journey:r1:J1-S1": [base_journey]}
        self._write_state(pkg, state)
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("missing run-setup", str(ctx.exception))
        state["evidenceIndex"] = {
            "run-setup:r1": [base_setup],
            "journey:r1:J1-S1": [{**base_journey, "environment": "other"}],
        }
        self._write_state(pkg, state)
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("Journey run-setup environment must match its Journey run: r1", str(ctx.exception))
        state["evidenceIndex"] = {
            "run-setup:r1": [base_setup, {**base_setup, "environment": "other"}],
            "journey:r1:J1-S1": [base_journey],
        }
        self._write_state(pkg, state)
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("run-setup r1 must use one environment", str(ctx.exception))
        state["evidenceIndex"] = {
            "run-setup:r1": [base_setup],
            "journey:r1:J1-S1": [base_journey],
            "journey:r1:J1-S2": [{
                **base_journey, "stepId": "J1-S2", "entry": "同一行", "environment": "other",
            }],
        }
        self._write_state(pkg, state)
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("must use one Journey and environment", str(ctx.exception))

    def test_cross_record_handoff_chain_and_first_step_object_reuse(self) -> None:
        repo, pkg, revision = self._build_repo()
        self._setup(pkg, "r1", revision)
        self._add(pkg, self._page_record(revision, run_id="r1", step_id="J1-S1", actor="店长 A",
                                        entry="/workspace/todos", outputRef="obj-1"))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, run_id="r1", step_id="J1-S2", actor="店长 A",
                                            entry="同一行", inputRef="obj-wrong"))
        self.assertIn("inputRef 与 J1-S1 outputRef 不一致", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, run_id="r1", step_id="J1-S2", actor="店长 A",
                                            entry="同一行"))
        self.assertIn("缺少 inputRef", str(ctx.exception))
        self._add(pkg, self._page_record(revision, run_id="r1", step_id="J1-S2", actor="店长 A",
                                        entry="同一行", inputRef="obj-1", outputRef="obj-2"))
        self._setup(pkg, "r2", revision)
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, run_id="r2", step_id="J1-S4", actor="店长 A",
                                            entry="/workspace/todos", inputRef="obj-2"))
        self.assertIn("must start at", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, self._page_record(revision, run_id="r2", journey_id="J3", step_id="J3-S1",
                                            actor="店长", entry="/workspace/todos", outputRef="obj-1"))
        self.assertIn("已在 run r1 中出现", str(ctx.exception))
        state = self._state(pkg)
        state["evidenceIndex"]["journey:r1:J1-S2"][0]["inputRef"] = "obj-wrong"
        self._write_state(pkg, state)
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("inputRef 与 J1-S1 outputRef 不一致", str(ctx.exception))
        state["evidenceIndex"]["journey:r1:J1-S2"][0]["inputRef"] = "obj-1"
        state["evidenceIndex"]["journey:r2:J3-S1"] = [{
            "kind": "journey-step", "runId": "r2", "journeyId": "J3", "stepId": "J3-S1",
            "actor": "店长", "entry": "/workspace/todos", "surface": "page",
            "artifact": "artifacts/screen.png", "manualBy": "walker",
            "revision": revision, "environment": "local", "conclusion": "supporting",
            "outputRef": "obj-1",
        }]
        self._write_state(pkg, state)
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("已在 run r1 中出现", str(ctx.exception))

    # -- contract hard checks: baseline / amendment blob proof ------------

    def test_contract_hard_checks_baseline_blob_proof_and_frozen_reads(self) -> None:
        repo, pkg, revision = self._build_repo()
        state = self._state(pkg)
        state["acceptance"]["contractBaseline"]["head"] = "a" * 40
        self._write_state(pkg, state)
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("not a resolvable Git commit", str(ctx.exception))
        state["acceptance"]["contractBaseline"]["head"] = revision
        self._write_state(pkg, state)
        spec_path = pkg / "spec.md"
        spec_path.write_text(spec_path.read_text(encoding="utf-8") + "\nOwner note.\n", encoding="utf-8")
        _git(repo, "add", str(spec_path.relative_to(repo)))
        _git(repo, "commit", "-m", "spec change without amendment")
        new_head = _git(repo, "rev-parse", "HEAD")
        with self.assertRaises(StateError) as ctx:
            engine.command_gate(pkg, "fail", new_head, "done", [], [], "no delta", None)
        self.assertIn("does not match contractBaseline or a recorded Amendment", str(ctx.exception))
        engine.command_amendment_add(pkg, "A1", "owner note", ["spec.md"])
        amendment = self._state(pkg)["acceptance"]["amendments"][0]
        self.assertEqual(amendment["affectedBlobs"]["spec.md"], _git(repo, "hash-object", str(spec_path)))
        confirmed = engine.command_amendment_confirm(pkg, "A1", "Owner", None)
        self.assertEqual(confirmed["status"], "CONFIRMED")
        result = engine.command_gate(pkg, "fail", new_head, "done", [], [], "no delta", None)
        self.assertEqual(result["verdict"], "fail")
        gate = self._state(pkg)["attemptHistory"][0]["gate"]
        self.assertEqual(gate["comparisonCommit"], new_head)
        self.assertEqual(gate["noDurableDeltaReason"], "no delta")
        self.assertEqual(gate["durableDeltas"], [])
        frozen = package_model.load(pkg, at=new_head)
        self.assertEqual(frozen.spec["repoPath"].split("/")[-1], "spec.md")
        for name in ("progress.md", "gate.md", "execution/initial/execution-record.md"):
            self.assertFalse((pkg / name).exists())

    # -- amendments (add/confirm/supersede/withdraw) ----------------------

    def test_amendment_lifecycle_and_contract_file_whitelist(self) -> None:
        repo, pkg, revision = self._build_repo()
        with self.assertRaises(StateError) as ctx:
            engine.command_amendment_add(pkg, "BAD", "x", ["plan.yaml"])
        self.assertIn("must name changed contract files", str(ctx.exception))
        spec_path = pkg / "spec.md"
        spec_path.write_text(spec_path.read_text(encoding="utf-8") + "\nWording.\n", encoding="utf-8")
        first = engine.command_amendment_add(pkg, "A1", "first", ["spec.md"])
        self.assertEqual(first["status"], "PENDING")
        spec_path.write_text(spec_path.read_text(encoding="utf-8") + "\nMore wording.\n", encoding="utf-8")
        with self.assertRaises(StateError) as ctx:
            engine.command_amendment_confirm(pkg, "A1", "Owner", None)
        self.assertIn("no longer matches affected file contents", str(ctx.exception))
        engine.command_amendment_add(pkg, "A2", "second", ["spec.md"])
        superseded = engine.command_amendment_supersede(pkg, "A1", "A2")
        self.assertEqual(superseded["status"], "SUPERSEDED")
        withdrawn = engine.command_amendment_withdraw(pkg, "A2", "no longer needed")
        self.assertEqual(withdrawn["status"], "WITHDRAWN")
        rows = self._state(pkg)["acceptance"]["amendments"]
        self.assertEqual([row["id"] for row in engine._pending_amendments(rows)], [])
        package_model.load(pkg)

    # -- ticket transitions (requiredReview boolean + expect CAS) ---------

    def test_ticket_satisfy_requires_review_only_when_required(self) -> None:
        repo, pkg, revision = self._build_repo()
        model = package_model.load(pkg)
        for suite_id in model.tickets_by_id["aci-01"]["coverage"]["suites"]:
            suite = model.acceptance["suitesById"][suite_id]
            self._add(pkg, {
                "kind": "suite", "suiteId": suite_id, "artifact": "artifacts/setup.txt",
                "revision": revision, "environment": suite["environment"], "conclusion": "supporting",
            })
        with self.assertRaises(StateError) as ctx:
            engine.command_set_state(pkg, "aci-01", "SATISFIED", "PENDING", revision, "local", None, None, None, None)
        self.assertIn("supporting review", str(ctx.exception))
        self._add(pkg, {
            "kind": "review", "ticket": "aci-01", "artifact": "review-home:reports/r1.md",
            "revision": revision, "environment": "local", "conclusion": "supporting",
        })
        with self.assertRaises(StateError) as ctx:
            engine.command_set_state(pkg, "aci-01", "SATISFIED", "BLOCKED", revision, "local", None, None, None, None)
        self.assertIn("stale ticket transition", str(ctx.exception))
        satisfied = engine.command_set_state(pkg, "aci-01", "SATISFIED", "PENDING", revision, "local", None, None, None, None)
        self.assertEqual(satisfied["state"], "SATISFIED")
        self.assertEqual(self._state(pkg)["tickets"]["aci-01"], {
            "state": "SATISFIED", "acceptance": {"revision": revision, "environment": "local"},
        })

    # -- gate pass, state record, archive and render gate -----------------

    def _pass_state(self, pkg: Path, revision: str) -> dict:
        model = package_model.load(pkg)
        state = self._state(pkg)
        index: dict[str, list[dict]] = {}
        run_map = {"J1": "r1", "J2": "r2", "J3": "r3", "J4": "r4"}
        for run_id in run_map.values():
            index[f"run-setup:{run_id}"] = [{
                "kind": "run-setup", "runId": run_id, "artifact": "artifacts/setup.txt",
                "revision": revision, "environment": "local", "conclusion": "supporting",
            }]
        for journey in model.acceptance["journeys"]:
            run_id = run_map[journey["id"]]
            for position, step in enumerate(journey["steps"]):
                record = {
                    "kind": "journey-step", "runId": run_id, "journeyId": journey["id"],
                    "stepId": step["id"], "actor": step["role"], "entry": step["operationEntry"],
                    "surface": "page", "artifact": "artifacts/screen.png", "manualBy": "walker",
                    "revision": revision, "environment": "local", "conclusion": "supporting",
                    "outputRef": f"{run_id}-obj-{position + 1}",
                }
                if step["handoff"] is not None and position > 0:
                    record["inputRef"] = f"{run_id}-obj-{position}"
                index[f"journey:{run_id}:{step['id']}"] = [record]
        for suite in model.acceptance["suites"]:
            index[f"suite:{suite['id']}"] = [{
                "kind": "suite", "suiteId": suite["id"], "artifact": "artifacts/setup.txt",
                "revision": revision, "environment": suite["environment"], "conclusion": "supporting",
            }]
        for ticket_id in ("aci-01", "aci-02"):
            index[f"review:{ticket_id}"] = [{
                "kind": "review", "ticket": ticket_id, "artifact": "review-home:reports/r.md",
                "revision": revision, "environment": "local", "conclusion": "supporting",
            }]
        state["evidenceIndex"] = index
        state["tickets"] = {
            ticket_id: {"state": "SATISFIED", "acceptance": {"revision": revision}}
            for ticket_id in ("aci-01", "aci-02")
        }
        self._write_state(pkg, state)
        return state

    def test_gate_pass_writes_state_record_only_and_renders_gate(self) -> None:
        repo, pkg, revision = self._build_repo()
        with self.assertRaises(StateError) as ctx:
            engine.command_gate(pkg, "pass", revision, "green", [], ["DD-1: fact"], None, None)
        self.assertIn("pass Gate rejected", str(ctx.exception))
        self._pass_state(pkg, revision)

        class _Fact:
            def __init__(self, value):
                self.known = True
                self.value = value
                self.reason = ""

        package_rel = pkg.resolve().relative_to(repo.resolve()).as_posix()
        evidence = [f"{package_rel}/artifacts/setup.txt"]
        with patch.object(cmd_gate, "terminal_coverage_fact", lambda _pkg: _Fact(True)), \
                patch.object(cmd_gate, "live_package_reference_fact", lambda _pkg: _Fact(False)):
            result = engine.command_gate(
                pkg, "pass", revision, "all green", evidence, ["DD-1: durable fact"], None, None,
            )
        self.assertEqual(result["verdict"], "pass")
        gate = self._state(pkg)["attemptHistory"][0]["gate"]
        self.assertEqual(gate["verdict"], "pass")
        self.assertEqual(gate["comparisonCommit"], revision)
        self.assertEqual(gate["durableDeltas"], [{"deltaId": "DD-1", "statement": "durable fact"}])
        self.assertEqual(gate["evidence"], evidence)
        self.assertIsNone(gate["noDurableDeltaReason"])
        self.assertNotIn("lifecycle", self._state(pkg)["attemptHistory"][0])
        for name in ("progress.md", "gate.md", "execution/initial/execution-record.md"):
            self.assertFalse((pkg / name).exists())
        self.assertTrue((pkg / ".impl-package/attempts/initial.json").is_file())
        rendered = self._cli(repo, pkg, "package", "render", "--view", "gate", "--no-situation")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertIn("## Owner Summary", rendered.stdout)
        self.assertIn("套件：6/6 通过", rendered.stdout)
        self.assertIn("DD-1: durable fact", rendered.stdout)
        self.assertIn("## Evidence", rendered.stdout)
        self.assertIn("artifacts/setup.txt", rendered.stdout)
        progress = self._cli(repo, pkg, "package", "render", "--view", "progress", "--no-situation")
        self.assertEqual(progress.returncode, 0, progress.stderr)
        self.assertIn("Lifecycle: frozen", progress.stdout)
        self.assertIn("Latest gate: pass", progress.stdout)
        with patch.object(cmd_gate, "terminal_coverage_fact", lambda _pkg: _Fact(True)), \
                patch.object(cmd_gate, "live_package_reference_fact", lambda _pkg: _Fact(False)):
            replay = engine.command_gate(
                pkg, "pass", revision, "all green", evidence, ["DD-1: durable fact"], None, None,
            )
        self.assertTrue(replay["idempotent"])
        with self.assertRaises(StateError) as ctx:
            self._setup(pkg, "r-frozen", revision)
        self.assertIn("frozen by terminal Gate pass", str(ctx.exception))
        # post-Gate wording amendment is allowed; structural drift is rejected
        _edit_acceptance(pkg, lambda data: _journey(data, "J1")["steps"][0].__setitem__("expected", "updated wording"))
        added = engine.command_amendment_add(pkg, "A1", "wording", ["acceptance.yaml"], post_gate=True)
        self.assertEqual(added["status"], "PENDING")
        engine.command_amendment_confirm(pkg, "A1", "Owner", None)

        def structural(data: dict) -> None:
            data["suites"][0]["kind"] = "safety"

        _edit_acceptance(pkg, structural)
        with self.assertRaises(StateError) as ctx:
            engine.command_amendment_add(pkg, "A2", "structural", ["acceptance.yaml"], post_gate=True)
        self.assertIn("only wording", str(ctx.exception))

    def test_execution_record_sequence_validation(self) -> None:
        repo, pkg, revision = self._build_repo()
        package_rel = pkg.resolve().relative_to(repo.resolve()).as_posix()
        engine.command_er_add(pkg, json.dumps({
            "purpose": "judgment", "title": "One", "content": "first",
            "evidence": [f"{package_rel}/artifacts/setup.txt"],
        }, ensure_ascii=False))
        record_path = pkg / "execution/initial/execution-record.jsonl"
        lines = record_path.read_text(encoding="utf-8").splitlines()
        bad = dict(json.loads(lines[0]))
        bad.update({"id": "initial-ER-3", "seq": 2})
        record_path.write_text(lines[0] + "\n" + json.dumps(bad, ensure_ascii=False) + "\n", encoding="utf-8")
        with self.assertRaises(StateError) as ctx:
            package_model.load(pkg)
        self.assertIn("expected initial-ER-2", str(ctx.exception))


    # -- draft Ticket publication blocks dispatch (CLI + hook) -------------

    def _draft_ticket(self, pkg: Path) -> None:
        path = pkg / "tickets/01-dismissal-and-rows.yaml"
        text = path.read_text(encoding="utf-8")
        self.assertIn("publicationStatus: approved", text)
        path.write_text(
            text.replace("publicationStatus: approved", "publicationStatus: draft", 1),
            encoding="utf-8",
        )

    def test_dispatch_rejects_draft_ticket_via_cli(self) -> None:
        repo, pkg, revision = self._build_repo()
        self._draft_ticket(pkg)
        event = {
            "kind": "dispatch", "subject": "ticket:aci-01", "worker": "researcher",
            "dispatch_id": "d-cli-1", "candidate_id": "c-cli-1", "mode": "verify",
            "chosen": "verify", "resource_keys": [],
            "receipt": "worker-1", "outcome": "RUNNING", "returned": False,
        }
        with self.assertRaises(StateError) as ctx:
            engine.command_trail_append(pkg, json.dumps(event, ensure_ascii=False))
        message = str(ctx.exception)
        self.assertIn("requires approved Tickets", message)
        self.assertIn("aci-01", message)
        trail = pkg / "execution/initial/trail.jsonl"
        self.assertTrue(not trail.exists() or trail.read_text(encoding="utf-8") == "")

    def test_dispatch_rejects_draft_ticket_via_hook(self) -> None:
        repo, pkg, revision = self._build_repo()
        self._draft_ticket(pkg)
        activate = subprocess.run(
            [sys.executable, str(HOOK), "activate", "--package",
             pkg.resolve().relative_to(repo.resolve()).as_posix(), "--session-id", "dispatch-session"],
            cwd=repo, text=True, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(activate.returncode, 0, activate.stderr or activate.stdout)
        event = {
            "session_id": "dispatch-session", "cwd": str(repo.resolve()),
            "hook_event_name": "PreToolUse", "tool_name": "Agent", "tool_use_id": "toolu-draft",
            "tool_input": {
                "subagent_type": "general-purpose",
                "prompt": "impl-dispatch: candidate=c-hook-1 subject=ticket:aci-01 mode=investigate\nRead the approved requirements.",
            },
            "permission_mode": "default",
        }
        result = subprocess.run(
            [sys.executable, str(HOOK), "pre-tool-use"],
            cwd=repo, input=json.dumps(event, ensure_ascii=False), text=True,
            capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        output = json.loads(result.stdout)
        hook_output = output["hookSpecificOutput"]
        self.assertEqual(hook_output["permissionDecision"], "deny")
        reason = hook_output["permissionDecisionReason"]
        self.assertIn("requires approved Tickets", reason)
        self.assertIn("aci-01", reason)
        trail = pkg / "execution/initial/trail.jsonl"
        self.assertTrue(not trail.exists() or trail.read_text(encoding="utf-8") == "")
    # -- reasoned override (class B ordering gaps) ------------------------

    def test_gate_pass_override_records_escape_and_owner_summary(self) -> None:
        repo, pkg, revision = self._build_repo()
        with self.assertRaises(StateError) as ctx:
            engine.command_gate(pkg, "pass", revision, "green", [], ["DD-1: fact"], None, None)
        self.assertIn("--override", str(ctx.exception))
        result = engine.command_gate(
            pkg, "pass", revision, "green", [], ["DD-1: fact"], None, None, override="收口顺序例外",
        )
        self.assertEqual(result["verdict"], "pass")
        self.assertIn("收口顺序例外", result["ownerSummary"])
        trail = [
            json.loads(line)
            for line in (pkg / "execution/initial/trail.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        escape = next(row for row in trail if row.get("kind") == "escape")
        self.assertTrue(escape["deviation"].startswith("gate pass:"))
        self.assertEqual(escape["reason"], "收口顺序例外")
        rendered = self._cli(repo, pkg, "package", "render", "--view", "gate", "--no-situation")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertIn("收口顺序例外", rendered.stdout)
        self.assertIn("跳过检查", rendered.stdout)

    def test_gate_override_keeps_comparison_head_hard_check(self) -> None:
        repo, pkg, revision = self._build_repo()
        (pkg / "artifacts/setup.txt").write_text("changed\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "head moves")
        with self.assertRaises(StateError) as ctx:
            engine.command_gate(
                pkg, "pass", revision, "green", [], ["DD-1: fact"], None, None, override="想跳过",
            )
        self.assertIn("must equal current HEAD", str(ctx.exception))

    def test_gate_override_waives_unregistered_amendment_gap(self) -> None:
        repo, pkg, revision = self._build_repo()
        spec = pkg / "spec.md"
        spec.write_text(spec.read_text(encoding="utf-8") + "\nOwner note.\n", encoding="utf-8")
        _git(repo, "add", str(spec.relative_to(repo)))
        _git(repo, "commit", "-m", "spec change without amendment")
        head = _git(repo, "rev-parse", "HEAD")
        with self.assertRaises(StateError) as ctx:
            engine.command_gate(pkg, "pass", head, "green", [], ["DD-1: fact"], None, None)
        self.assertIn("spec.md", str(ctx.exception))
        result = engine.command_gate(
            pkg, "pass", head, "green", [], ["DD-1: fact"], None, None, override="合同修订后补登记",
        )
        self.assertEqual(result["verdict"], "pass")
        package_model.load(pkg)

    def test_ticket_satisfy_override_and_hard_checks(self) -> None:
        repo, pkg, revision = self._build_repo()
        with self.assertRaises(StateError) as ctx:
            engine.command_set_state(pkg, "aci-01", "SATISFIED", "PENDING", revision, "local", None, None, None, None)
        self.assertIn("--override", str(ctx.exception))
        with self.assertRaises(StateError) as ctx:
            engine.command_set_state(
                pkg, "aci-01", "SATISFIED", "BLOCKED", revision, "local", None, None, None, None,
                override="想跳过",
            )
        self.assertIn("stale ticket transition", str(ctx.exception))
        satisfied = engine.command_set_state(
            pkg, "aci-01", "SATISFIED", "PENDING", revision, "local", None, None, None, None,
            override="验收证据后补",
        )
        self.assertEqual(satisfied["state"], "SATISFIED")
        trail = [
            json.loads(line)
            for line in (pkg / "execution/initial/trail.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        escape = next(row for row in trail if row.get("kind") == "escape")
        self.assertTrue(escape["deviation"].startswith("ticket satisfy:"))
        self.assertEqual(escape["reason"], "验收证据后补")

    def test_evidence_add_override_records_escape_and_keeps_revision_hard(self) -> None:
        repo, pkg, revision = self._build_repo()
        record = self._page_record(revision, run_id="r-missing")
        with self.assertRaises(StateError) as ctx:
            self._add(pkg, record)
        self.assertIn("--override", str(ctx.exception))
        added = engine.command_evidence_add(
            pkg, json.dumps(record, ensure_ascii=False), override="先登记步骤，run-setup 后补",
        )
        self.assertEqual(added["evidenceKey"], "journey:r-missing:J1-S1")
        self.assertIn("journey:r-missing:J1-S1", self._state(pkg)["evidenceIndex"])
        trail = [
            json.loads(line)
            for line in (pkg / "execution/initial/trail.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        escape = next(row for row in trail if row.get("kind") == "escape")
        self.assertTrue(escape["deviation"].startswith("evidence add:"))
        self.assertEqual(escape["reason"], "先登记步骤，run-setup 后补")
        package_model.load(pkg)
        tree = _git(repo, "rev-parse", "HEAD^{tree}")
        orphan = _git(repo, "commit-tree", tree, "-m", "orphan")
        with self.assertRaises(StateError) as ctx:
            engine.command_evidence_add(
                pkg, json.dumps(self._page_record(orphan, run_id="r2"), ensure_ascii=False), override="想跳过",
            )
        self.assertIn("is not an ancestor", str(ctx.exception))

    def test_dispatch_override_via_cli_records_escape_and_keeps_trail_corrupt_hard(self) -> None:
        repo, pkg, revision = self._build_repo()
        self._draft_ticket(pkg)
        event = {
            "kind": "dispatch", "subject": "ticket:aci-01", "worker": "researcher",
            "dispatch_id": "d-cli-override", "candidate_id": "c-cli-override", "mode": "verify",
            "chosen": "verify", "resource_keys": [],
            "receipt": "worker-1", "outcome": "RUNNING", "returned": False,
        }
        with self.assertRaises(StateError) as ctx:
            engine.command_trail_append(pkg, json.dumps(event, ensure_ascii=False))
        self.assertIn("--override", str(ctx.exception))
        appended = engine.command_trail_append(
            pkg, json.dumps(event, ensure_ascii=False), override="draft 票先派",
        )
        self.assertTrue(appended["appended"])
        trail = [
            json.loads(line)
            for line in (pkg / "execution/initial/trail.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        escape = next(row for row in trail if row.get("kind") == "escape")
        self.assertTrue(escape["deviation"].startswith("dispatch:"))
        self.assertIn("draft", escape["deviation"])
        self.assertEqual(escape["reason"], "draft 票先派")
        (pkg / "execution/initial/trail.jsonl").write_text('{"kind":"dispatch"\n', encoding="utf-8")
        second = {**event, "dispatch_id": "d-cli-override-2", "candidate_id": "c-cli-override-2", "receipt": "worker-2"}
        with self.assertRaises(StateError):
            engine.command_trail_append(pkg, json.dumps(second, ensure_ascii=False), override="跳过")


if __name__ == "__main__":
    unittest.main()
