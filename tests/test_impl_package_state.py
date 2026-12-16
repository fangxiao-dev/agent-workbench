from __future__ import annotations

import json
import os
import re
import shutil
import subprocess as _subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "plugin-marketplace/plugins/impl-package/scripts/impl_package_state.py"
FIXTURE = ROOT / "tests/fixtures/impl-package-state"
BACKFILL_SCRIPTS = ROOT / "plugin-marketplace/plugins/impl-package/skills/backfill-stable-docs/scripts"
_PYTHON_CACHE_PREFIX = Path(
    os.environ.get("PYTHONPYCACHEPREFIX")
    or Path(tempfile.gettempdir()) / f"impl-package-cli-pycache-{os.getpid()}"
)
SUBPROCESS_TESTS = (
    "test_init_uses_exact_36_schema",
    "test_evidence_add_batch_preserves_order_and_duplicate_noop",
    "test_gate_checks_release_edges_and_clears_active_checkpoints",
    "test_no_situation_flag_and_environment_switch_each_disable_footer",
    "test_trail_append_named_flags_reject_invalid_values",
)
sys.path.insert(0, str(ROOT / "plugin-marketplace/plugins/impl-package/scripts"))
sys.path.insert(0, str(BACKFILL_SCRIPTS))
import collect_sources  # noqa: E402
from impl_package_runtime import attempt_store, cmd_gate, cmd_trail, command_groups, engine, validate_state  # noqa: E402
from impl_package_state import main as cli_main  # noqa: E402
from situation import Fact  # noqa: E402


def git(repo: Path, *args: str) -> str:
    result = _subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=False)
    if result.returncode:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()


def _cli(
    repo: Path,
    package: Path,
    *args: str,
    input_text: str | None = None,
    subprocess: bool = False,
    no_situation: bool | None = None,
) -> _subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    env["PYTHONPYCACHEPREFIX"] = str(_PYTHON_CACHE_PREFIX)
    if no_situation is not None:
        env["IMPL_PACKAGE_NO_SITUATION"] = "1" if no_situation else "0"
    _PYTHON_CACHE_PREFIX.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, str(CLI), "--package", str(package), *args]
    if subprocess:
        return _subprocess.run(
            command,
            cwd=repo,
            input=input_text,
            text=True,
            capture_output=True,
            encoding="utf-8",
            env=env,
            check=False,
        )

    stdout, stderr = StringIO(), StringIO()
    previous_cwd, previous_stdin = Path.cwd(), sys.stdin
    try:
        os.chdir(repo)
        sys.stdin = StringIO(input_text or "")
        with patch.dict(os.environ, env, clear=True), redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                returncode = cli_main(["--package", str(package), *args])
            except SystemExit as exc:
                if isinstance(exc.code, int):
                    returncode = exc.code
                elif exc.code is None:
                    returncode = 0
                else:
                    print(exc.code, file=sys.stderr)
                    returncode = 1
    finally:
        sys.stdin = previous_stdin
        os.chdir(previous_cwd)
    return _subprocess.CompletedProcess(command, returncode, stdout.getvalue(), stderr.getvalue())


class ImplPackageStateTests(unittest.TestCase):
    _templates: dict[bool, tuple[tempfile.TemporaryDirectory[str], Path]] = {}

    def test_subprocess_test_names_exist(self) -> None:
        self.assertTrue(SUBPROCESS_TESTS)
        self.assertTrue(all(callable(getattr(type(self), name, None)) for name in SUBPROCESS_TESTS))

    @classmethod
    def _template_repo(cls, initialized: bool) -> Path:
        cached = cls._templates.get(initialized)
        if cached is not None:
            return cached[1]

        temp = tempfile.TemporaryDirectory(prefix="impl-package-state-template-")
        repo = Path(temp.name) / "repo"
        repo.mkdir()
        git(repo, "init")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "user.name", "Ticket-first fixture")
        package = repo / "docs/implementations/20260813-example"
        (package / "tickets").mkdir(parents=True)
        shutil.copy2(FIXTURE / "plan.md", package / "plan.md")
        shutil.copy2(FIXTURE / "spec.md", package / "spec.md")
        (package / "artifacts").mkdir()
        (package / "artifacts/result.csv").write_text("id,value\n1,ok\n", encoding="utf-8")
        (package / "artifacts/evidence.md").write_text("fixture evidence\n", encoding="utf-8")
        (package / "decision.md").write_text("# Decision\n", encoding="utf-8")
        for source in (FIXTURE / "tickets").glob("*.md"):
            shutil.copy2(source, package / "tickets" / source.name)
        (repo / "evidence.md").write_text("fixture evidence\n", encoding="utf-8")
        (repo / "docs/implementations/retired.json").write_text('{"packages": []}\n', encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "fixture")

        if initialized:
            result = _cli(
                repo,
                package,
                "package",
                "init",
                "--attempt",
                "initial",
                "--plan",
                "docs/implementations/20260813-example/plan.md",
            )
            if result.returncode:
                temp.cleanup()
                raise AssertionError(result.stderr or result.stdout)

        cls._templates[initialized] = (temp, repo)
        return repo

    @classmethod
    def tearDownClass(cls) -> None:
        for temp, _ in cls._templates.values():
            temp.cleanup()
        cls._templates.clear()

    def make_repo(self, *, initialized: bool = True) -> tuple[tempfile.TemporaryDirectory[str], Path, Path]:
        temp = tempfile.TemporaryDirectory()
        repo = Path(temp.name) / "repo"
        shutil.copytree(self._template_repo(initialized), repo)
        package = repo / "docs/implementations/20260813-example"
        return temp, repo, package

    def cli(
        self,
        repo: Path,
        package: Path,
        *args: str,
        ok: bool = True,
        input_text: str | None = None,
        subprocess: bool = False,
    ) -> _subprocess.CompletedProcess[str]:
        result = _cli(repo, package, *args, input_text=input_text, subprocess=subprocess)
        if ok and result.returncode:
            raise AssertionError(result.stderr or result.stdout)
        return result

    def cli_with_situation(
        self,
        repo: Path,
        package: Path,
        *args: str,
        input_text: str | None = None,
        subprocess: bool = False,
    ) -> _subprocess.CompletedProcess[str]:
        with patch.dict(os.environ, {"IMPL_PACKAGE_NO_SITUATION": "0"}):
            return self.cli(repo, package, *args, input_text=input_text, subprocess=subprocess)

    def assert_situation_footer(self, result: _subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0)
        self.assertRegex(result.stdout, r"\[处境\]")
        for partition in ("blocking", "runnable", "withheld", "in_flight"):
            self.assertIn(f"{partition}:", result.stdout)

    def init(self, repo: Path, package: Path, *, subprocess: bool = False) -> dict:
        state_path = package / ".impl-package/state.json"
        if state_path.is_file():
            return json.loads(state_path.read_text(encoding="utf-8"))
        return json.loads(
            self.cli(
                repo,
                package,
                "package",
                "init",
                "--attempt",
                "initial",
                "--plan",
                "docs/implementations/20260813-example/plan.md",
                subprocess=subprocess,
            ).stdout
        )

    def state(self, package: Path) -> dict:
        return json.loads((package / ".impl-package/state.json").read_text(encoding="utf-8"))

    def dispatch_fields(self) -> dict:
        return {"dispatch_id": "dispatch-01", "candidate_id": "candidate-01",
                "chosen": "dispatch-verify",
                "mode": "verify", "resource_keys": [], "receipt": {"worker_id": "worker-01"}}

    def render_current(self, package: Path, *args: str) -> dict:
        output = StringIO()
        with redirect_stdout(output):
            code = command_groups.situation.main(["render", "--package", str(package), "--json", *args])
        self.assertEqual(code, 0)
        return json.loads(output.getvalue())

    def append_dispatch(self, package: Path, **fields) -> dict:
        event = {"kind": "dispatch", "subject": "ticket:TKT-01", "worker": "worker-A",
                 "dispatch_id": "A", "candidate_id": "A", "mode": "implement", "chosen": "continue-implementation",
                 "resource_keys": ["worktree:A"], "receipt": "worker-A", "outcome": "RUNNING", "returned": False,
                 **fields}
        return engine.command_trail_append(package, json.dumps(event))

    def acquire_lease(self, repo: Path, package: Path, *keys: str, owner: str = "worker-A") -> dict:
        argv = ["--no-situation", "recovery", "lease", "acquire", "--owner", owner]
        for key in keys:
            argv.extend(("--key", key))
        return json.loads(self.cli(repo, package, *argv).stdout)

    def release_lease(self, repo: Path, package: Path, lease: dict, *, token: str | None = None, ok: bool = True):
        return self.cli(
            repo,
            package,
            "--no-situation",
            "recovery",
            "lease",
            "release",
            "--lease-id",
            lease["lease_id"],
            "--owner-token",
            token if token is not None else lease["owner_token"],
            ok=ok,
        )

    def test_dispatch_identity_dependencies_and_independent_work(self):
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.append_dispatch(package)
        self.assertFalse(engine.RETIRED_DISPATCH_FIELDS & engine._active_trail_rows(package, "initial")[-1].keys())
        for overrides in ({"candidate_id": "renamed"}, {"candidate_id": "renamed", "mode": "verify"},
                          {"candidate_id": "child", "subject": "ticket:TKT-02", "chosen": "implement-child"}):
            with self.subTest(overrides=overrides), self.assertRaises(engine.StateError):
                self.append_dispatch(package, dispatch_id="bypass", **overrides)
        self.append_dispatch(package, dispatch_id="B", candidate_id="B", chosen="independent-step", resource_keys=["worktree:B"])
        self.assertEqual(len([row for row in engine._active_trail_rows(package, "initial") if row["kind"] == "dispatch"]), 2)
        engine.command_trail_append(package, json.dumps({"kind": "worker-return", "subject": "ticket:TKT-01",
            "of": "A", "return_id": "return-A", "outcome": "INCOMPLETE"}))
        self.append_dispatch(package, dispatch_id="A-resume")
        engine.command_trail_append(package, json.dumps({"kind": "worker-return", "subject": "ticket:TKT-01",
            "of": "A-resume", "return_id": "return-A-done", "outcome": "DONE"}))
        with self.assertRaisesRegex(engine.StateError, "DONE"):
            self.append_dispatch(package, dispatch_id="A-again")

    def test_pending_review_is_visible_until_actual_review_receipt(self):
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.append_dispatch(package)
        delta = {"base": git(repo, "rev-parse", "HEAD"), "head": git(repo, "rev-parse", "HEAD")}
        engine.command_trail_append(package, json.dumps({"kind": "worker-return", "subject": "ticket:TKT-01",
            "of": "A", "return_id": "return-A", "outcome": "DONE", "code_delta": delta, "consumption_id": "consume-A"}))
        engine.command_trail_append(package, json.dumps({"kind": "fact", "subject": "ticket:TKT-01",
            "key": "review.dispatch_pending", "value": {"return_id": "return-A", "code_delta": delta,
            "consumption_id": "consume-A", "reason": "reviewer was unavailable"}}))
        projection = self.render_current(package)
        self.assertTrue(any(item.get("return_id") == "return-A" for item in projection["runnable"]))
        self.append_dispatch(package, dispatch_id="review-A", candidate_id="review:return-A", mode="verify",
            chosen="dispatch-delta-review", worker="reviewer", receipt="reviewer", reviews="return-A",
            code_delta=delta, consumption_id="consume-A", resource_keys=[])
        projection = self.render_current(package)
        self.assertFalse(any(item.get("return_id") == "return-A" for item in projection["runnable"]))
        self.assertTrue(any(item.get("dispatch_id") == "review-A" for item in projection["in_flight"]))

    def test_actual_dispatch_subject_is_canonical_and_mutations_are_ticket_scoped(self):
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        for subject, mode in (("TKT-02", "implement"), ("ticket:missing", "implement"), ("attempt", "fix"), ("finding:missing", "verify")):
            with self.subTest(subject=subject), self.assertRaisesRegex(engine.StateError, "subject"):
                self.append_dispatch(package, subject=subject, mode=mode, chosen="custom-work")

    def test_retired_registration_cannot_be_written_and_old_dispatch_metadata_is_ignored(self):
        with self.assertRaisesRegex(engine.StateError, "fact key"):
            engine._validate_trail_event({"kind": "fact", "subject": "attempt", "key": "dispatch.candidates", "value": {"candidates": []}})
        event = {**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt", "worker": "worker-01",
                 "outcome": "RUNNING", "returned": False}
        legacy = {**event, "candidates_of": 7, "declaration_status": "current", "runnable_candidate_ids": ["candidate-01"], "state_sha256": "old", "situation_digest": "a1b2c3d4e5f6"}
        self.assertEqual(engine._validate_trail_event(dict(legacy)), event)
        self.assertTrue(engine._same_event(legacy, event))

    def test_dispatch_contract_requires_identity_resources_and_receipt(self) -> None:
        valid = {**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt",
                 "worker": "worker-01", "outcome": "RUNNING", "returned": False}
        for field in ("dispatch_id", "candidate_id", "resource_keys", "receipt", "mode", "chosen"):
            with self.subTest(field=field), self.assertRaises(engine.StateError):
                engine._validate_trail_event({key: value for key, value in valid.items() if key != field})
        with self.assertRaises(engine.StateError):
            engine._validate_trail_event({**valid, "mode": "review"})
        returned = {"kind": "worker-return", "subject": "attempt", "of": "dispatch-01",
                    "return_id": "return-01", "outcome": "DONE", "consumption_id": "consume-01",
                    "code_delta": {"base": "a" * 40, "head": "b" * 40}}
        self.assertEqual(engine._validate_trail_event(returned), returned)
        with self.assertRaises(engine.StateError):
            engine._validate_trail_event({**returned, "code_delta": {"base": "a" * 7, "head": "b" * 40}})

    def test_lease_double_acquire_fails_and_release_allows_reacquire(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        lease = self.acquire_lease(repo, package, "worktree:A", "database:fixture")
        self.assertEqual(len(lease["lease_relative_paths"]), 2)
        conflict = self.cli(
            repo, package, "--no-situation", "recovery", "lease", "acquire", "--owner", "worker-B",
            "--key", "worktree:A", ok=False,
        )
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("already held", conflict.stderr)

        released = json.loads(self.release_lease(repo, package, lease).stdout)
        self.assertTrue(released["released"])
        reacquired = self.acquire_lease(repo, package, "worktree:A", "database:fixture", owner="worker-B")
        self.assertNotEqual(reacquired["lease_id"], lease["lease_id"])

    def test_lease_release_checks_owner_and_is_idempotent(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        lease = self.acquire_lease(repo, package, "database:fixture")
        wrong_owner = self.release_lease(repo, package, lease, token="not-the-owner-token", ok=False)
        self.assertNotEqual(wrong_owner.returncode, 0)
        self.assertIn("owner token mismatch", wrong_owner.stderr)
        self.assertTrue((package / lease["lease_relative_paths"][0]).exists())

        first = json.loads(self.release_lease(repo, package, lease).stdout)
        second = json.loads(self.release_lease(repo, package, lease).stdout)
        self.assertTrue(first["released"])
        self.assertTrue(second["idempotent"])

    def test_dispatch_lease_is_optional_but_validates_held_owner(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)

        legacy = self.append_dispatch(package)
        self.assertTrue(legacy["appended"])
        own_lease = self.acquire_lease(repo, package, "worktree:B")
        leased = self.append_dispatch(
            package,
            dispatch_id="leased",
            candidate_id="leased",
            resource_keys=["worktree:B"],
            lease_id=own_lease["lease_id"],
        )
        self.assertTrue(leased["appended"])

        other_lease = self.acquire_lease(repo, package, "worktree:C", owner="worker-C")
        with self.assertRaisesRegex(engine.StateError, "does not match lease owner"):
            self.append_dispatch(
                package,
                dispatch_id="wrong-owner",
                candidate_id="wrong-owner",
                resource_keys=["worktree:C"],
                lease_id=other_lease["lease_id"],
            )
        with self.assertRaisesRegex(engine.StateError, "does not identify a held lease"):
            self.append_dispatch(
                package,
                dispatch_id="missing-lease",
                candidate_id="missing-lease",
                resource_keys=["worktree:D"],
                lease_id="0" * 32,
            )

    def test_dispatch_retry_and_return_identity_survive_handoff_archive(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        dispatch = {**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt", "worker": "worker-01",
                    "outcome": "RUNNING", "returned": False}
        first = json.loads(self.cli(repo, package, "trail", "append", input_text=json.dumps(dispatch)).stdout)
        self.cli(repo, package, "trail", "append", input_text=json.dumps({
            "kind": "fact", "subject": "attempt", "key": "review.terminal_summary", "value": {"placeholder": True}}))
        stale = self.cli(repo, package, "trail", "append", input_text=json.dumps({**dispatch, "dispatch_id": "dispatch-new"}), ok=False)
        self.assertNotEqual(stale.returncode, 0)
        repeated = json.loads(self.cli(repo, package, "trail", "append", input_text=json.dumps(dispatch)).stdout)
        self.assertFalse(repeated["appended"])
        self.assertEqual(repeated["seq"], first["seq"])
        self.cli(repo, package, "recovery", "checkpoint", "--subject", "attempt", "--next", "consume running worker",
                 "--evidence", "evidence.md", "--handoff")
        self.assertTrue((package / "execution/initial/trail.001.jsonl").exists())
        returned = {"kind": "worker-return", "subject": "attempt", "outcome": "DONE", "of": "dispatch-01", "return_id": "return-01"}
        wrong_subject = self.cli(repo, package, "trail", "append", input_text=json.dumps({**returned, "subject": "ticket:TKT-01"}), ok=False)
        self.assertNotEqual(wrong_subject.returncode, 0)
        self.assertIn("subject", wrong_subject.stderr)
        self.cli(repo, package, "trail", "append", input_text=json.dumps(returned))
        self.cli(repo, package, "recovery", "checkpoint", "--subject", "attempt", "--next", "recover after completed return",
                 "--evidence", "evidence.md", "--handoff")
        repeated_return = json.loads(self.cli(repo, package, "trail", "append", input_text=json.dumps(returned)).stdout)
        self.assertFalse(repeated_return["appended"])
        self.assertEqual(sum(row.get("return_id") == "return-01" for row in engine._active_trail_rows(package, "initial")), 1)
        late = self.cli(repo, package, "trail", "append", input_text=json.dumps({**returned, "return_id": "late-return"}), ok=False)
        self.assertNotEqual(late.returncode, 0)
        self.assertIn("already has a worker-return", late.stderr)


    def evidence_records(self, revision: str, environment: str = "local-test") -> list[dict]:
        return [
            {"kind": "run-setup", "runId": "run-1", "artifact": "artifacts/evidence.md",
             "revision": revision, "environment": environment, "conclusion": "supporting"},
            {"kind": "journey-step", "runId": "run-1", "journeyId": "J1", "stepId": "J1-S1",
             "actor": "操作员", "entry": "下载结果文件", "surface": "file", "artifact": "artifacts/result.csv",
             "revision": revision, "environment": environment, "conclusion": "supporting"},
            {"kind": "suite", "suiteId": "S-source", "artifact": "artifacts/evidence.md",
             "revision": revision, "environment": "local-test", "conclusion": "supporting"},
            {"kind": "suite", "suiteId": "S-safety", "artifact": "artifacts/evidence.md",
             "revision": revision, "environment": "local-test", "conclusion": "supporting"},
        ]

    def add_evidence(self, repo: Path, package: Path, *, revision: str | None = None, environment: str = "local-test") -> None:
        revision = revision or git(repo, "rev-parse", "HEAD")
        self.cli(repo, package, "evidence", "add", input_text=json.dumps(self.evidence_records(revision, environment)))

    def add_terminal_summary(self, repo: Path, package: Path, *, tracks: tuple[str, ...] = ("Track A", "Track B", "Track C"), architecture: bool | None = None) -> None:
        head = git(repo, "rev-parse", "HEAD")
        results = []
        for track in tracks:
            artifact = f"execution/initial/review-{track.split()[-1].lower()}.md"
            (package / artifact).write_text(
                f"verdict: PASS\nreviewed-head: {head}\nreview-run: run-1\nreview-track: {track}\n\n", encoding="utf-8")
            results.append({"track": track, "verdict": "PASS", "reviewedHead": head, "artifact": artifact})
        self.cli(repo, package, "trail", "append", input_text=json.dumps({
            "kind": "fact", "subject": "attempt", "key": "review.terminal_summary",
            "value": {"reviewRunId": "run-1", "comparisonHead": head,
                      "safetyApplicable": "Track D" in tracks,
                      "architectureApplicable": ("Track B" in tracks) if architecture is None else architecture,
                      "results": results}}))

    def satisfy(self, repo: Path, package: Path, ticket: str, *, expect: str = "PENDING") -> None:
        self.cli(repo, package, "ticket", "satisfy", ticket, "--expect", expect, "--revision", git(repo, "rev-parse", "HEAD"), "--environment", "test")

    def test_init_uses_exact_36_schema(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        result = self.init(repo, package, subprocess=True)
        self.assertEqual(result["formatVersion"], "3.6")
        self.assertEqual(result["tasks"], 0)
        self.assertEqual(result["readyTickets"], ["TKT-01", "TKT-03", "TKT-04"])
        self.assertIsNone(self.state(package)["predecessors"])
        self.assertEqual(set(self.state(package)), {"formatVersion", "attempt", "attemptHistory", "predecessors", "tickets", "evidenceIndex", "activeCheckpoints", "acceptance"})
        self.assertNotIn("tasks", self.state(package))
        self.assertNotIn("resume", self.state(package))
        self.assertFalse((package / "dag.md").exists())
        self.assertFalse((package / "execution/initial/task-handoffs").exists())

    def test_canonical_english_metadata_is_accepted(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        replacements = {
            "Attempt ID：": "Attempt ID:",
            "Composition：": "Composition:",
            "前置包（Predecessors）：": "Predecessors:",
            "Ticket ID：": "Ticket ID:",
            "Publication Status：": "Publication Status:",
            "到达路径：": "Arrival path:",
            "## 阻塞依赖": "## Blocking Dependencies",
        }
        for path in [package / "plan.md", *(package / "tickets").glob("*.md")]:
            text = path.read_text(encoding="utf-8")
            for source, target in replacements.items():
                text = text.replace(source, target)
            path.write_text(text, encoding="utf-8")

        result = self.init(repo, package)

        self.assertEqual(result["formatVersion"], "3.6")
        self.assertEqual(result["tickets"], 4)

    def test_plan_must_explicitly_declare_predecessors(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        plan = package / "plan.md"
        plan.write_text(plan.read_text(encoding="utf-8").replace("- 前置包（Predecessors）：None\n", ""), encoding="utf-8")

        failed = self.cli(
            repo,
            package,
            "package",
            "init",
            "--attempt",
            "initial",
            "--plan",
            "docs/implementations/20260813-example/plan.md",
            ok=False,
        )

        self.assertIn("declare 前置包", failed.stderr)

    def test_predecessor_paths_are_recorded_and_searched_first(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        predecessor = repo / "docs/implementations/20260801-base"
        predecessor.mkdir(parents=True)
        second_predecessor = repo / "docs/implementations/20260802-policy"
        second_predecessor.mkdir(parents=True)
        (predecessor / "output.py").write_text(
            "def DatevPolicyWorkbenchDto():\n    pass\n",
            encoding="utf-8",
        )
        plan = package / "plan.md"
        plan.write_text(
            plan.read_text(encoding="utf-8").replace(
                "- 前置包（Predecessors）：None",
                "- 前置包（Predecessors）：docs/implementations/20260801-base, docs/implementations/20260802-policy",
            ),
            encoding="utf-8",
        )
        ticket = package / "tickets" / "01-source.md"
        text = ticket.read_text(encoding="utf-8")
        ticket.write_text(
            text.replace(
                "\n## Coverage\n",
                "\n- 到达路径：entry → EXISTS: DatevPolicyWorkbenchDto（前置包产出） → arrival\n\n## Coverage\n",
            ),
            encoding="utf-8",
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add predecessor output")

        self.init(repo, package)
        state = self.state(package)
        self.assertEqual(state["predecessors"], ["docs/implementations/20260801-base", "docs/implementations/20260802-policy"])
        payload = json.loads(self.cli(repo, package, "package", "validate").stdout)

        self.assertEqual(
            [item for item in payload["findings"] if item["code"] == "arrival-exists-symbol-not-found"],
            [],
        )

    def test_state_requires_predecessors_field(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        state_path = package / ".impl-package" / "state.json"
        state = self.state(package)
        del state["predecessors"]
        state_path.write_text(json.dumps(state), encoding="utf-8")

        failed = self.cli(repo, package, "package", "validate", ok=False)

        self.assertIn("predecessors", failed.stderr)

    def test_state_predecessors_must_match_plan(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        predecessor = repo / "docs/implementations/20260801-base"
        predecessor.mkdir(parents=True)
        plan = package / "plan.md"
        plan.write_text(
            plan.read_text(encoding="utf-8").replace(
                "- 前置包（Predecessors）：None",
                "- 前置包（Predecessors）：docs/implementations/20260801-base",
            ),
            encoding="utf-8",
        )
        self.init(repo, package)
        plan.write_text(plan.read_text(encoding="utf-8").replace("docs/implementations/20260801-base", "None"), encoding="utf-8")

        failed = self.cli(repo, package, "package", "validate", ok=False)

        self.assertIn("state predecessors do not match", failed.stderr)

    def test_typed_dependency_accepts_trailing_note(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        notes = ["（需要上游产物）", " (upstream artifact)", "：共享文件串行", " — shared file"]
        for index, ticket in enumerate(sorted((package / "tickets").glob("*.md"))):
            text = ticket.read_text(encoding="utf-8")
            for kind in ("implementation", "acceptance", "release"):
                text = re.sub(rf"(?m)^(- {kind}: TKT-01)$", rf"\g<1>{notes[index % len(notes)]}", text)
            ticket.write_text(text, encoding="utf-8")
        annotated = [line for ticket in (package / "tickets").glob("*.md") for line in ticket.read_text(encoding="utf-8").splitlines() if re.match(r"- (implementation|acceptance|release): TKT-01\S", line) or re.match(r"- (implementation|acceptance|release): TKT-01 ", line)]
        self.assertTrue(annotated)
        result = self.init(repo, package, subprocess=True)
        self.assertEqual(result["readyTickets"], ["TKT-01", "TKT-03", "TKT-04"])

    def test_typed_dependency_still_rejects_malformed_line(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        ticket = package / "tickets" / "02-transform.md"
        ticket.write_text(ticket.read_text(encoding="utf-8").replace("- implementation: TKT-01", "- implementation TKT-01"), encoding="utf-8")
        failed = self.cli(repo, package, "package", "init", "--attempt", "initial", "--plan", "docs/implementations/20260813-example/plan.md", ok=False)
        self.assertIn("invalid typed dependency", failed.stderr)
        self.assertIn("正确格式：`- implementation: T01`", failed.stderr)

    def test_satisfied_requires_released_dependencies_and_records_acceptance(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        head = git(repo, "rev-parse", "HEAD")
        self.add_evidence(repo, package)
        blocked = self.cli(repo, package, "ticket", "satisfy", "TKT-03", "--expect", "PENDING", "--revision", head, "--environment", "test", ok=False)
        self.assertIn("dependencies", blocked.stderr)
        # --revision omitted: defaults to HEAD
        self.cli(repo, package, "ticket", "satisfy", "TKT-01", "--expect", "PENDING", "--environment", "test")
        accepted = self.state(package)["tickets"]["TKT-01"]
        self.assertEqual(accepted["state"], "SATISFIED")
        self.assertEqual(accepted["acceptance"]["revision"], head)
        self.assertEqual(accepted["acceptance"]["environment"], "test")

    def test_ticket_expect_optional_and_head_resolved_to_full_sha(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        head = git(repo, "rev-parse", "HEAD")
        self.add_evidence(repo, package)
        wrong = self.cli(repo, package, "ticket", "satisfy", "TKT-01", "--expect", "SATISFIED", "--environment", "test", ok=False)
        self.assertIn("stale ticket transition", wrong.stderr)
        self.cli(repo, package, "ticket", "satisfy", "TKT-01", "--revision", "HEAD", "--environment", "test")
        accepted = self.state(package)["tickets"]["TKT-01"]
        self.assertEqual(accepted["acceptance"]["revision"], head)
        self.cli(repo, package, "ticket", "block", "TKT-01", "--evidence", "evidence.md")
        self.assertEqual(self.state(package)["tickets"]["TKT-01"]["state"], "BLOCKED")

    def test_invalid_commit_argument_reports_clean_error(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        for value in ("no-such-ref", "-not-a-ref"):
            with self.subTest(value=value):
                failed = self.cli(repo, package, "package", "validate", f"--commit={value}", ok=False)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("invalid Git commit ID", failed.stderr)
                self.assertNotIn("Traceback", failed.stderr + failed.stdout)

    def test_validate_rejects_symbolic_head_in_state(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        state_path = package / ".impl-package/state.json"
        state = self.state(package)
        state["acceptance"]["contractBaseline"]["head"] = "HEAD"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        failed = self.cli(repo, package, "package", "validate", ok=False)
        self.assertIn("invalid Git commit ID", failed.stderr)

    def test_evidence_add_batch_preserves_order_and_duplicate_noop(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        revision = git(repo, "rev-parse", "HEAD")
        first, second = self.evidence_records(revision)[2:]

        single = json.loads(
            self.cli(repo, package, "evidence", "add", input_text=json.dumps(first), subprocess=True).stdout
        )
        self.assertEqual(single, {"evidenceKey": "suite:S-source", "idempotent": False})
        result = json.loads(
            self.cli(repo, package, "evidence", "add", input_text=json.dumps([first, second, second])).stdout
        )
        self.assertEqual(
            result,
            {
                "records": [
                    {"evidenceKey": "suite:S-source", "idempotent": True},
                    {"evidenceKey": "suite:S-safety", "idempotent": False},
                    {"evidenceKey": "suite:S-safety", "idempotent": True},
                ],
                "added": 1,
                "duplicates": 2,
            },
        )

        state_path = package / ".impl-package/state.json"
        progress_path = package / "progress.md"
        state_before = state_path.read_bytes()
        progress_before = progress_path.read_bytes()
        with patch.object(engine, "_write_json", wraps=engine._write_json) as write_json, patch.object(
            engine, "_refresh_projections", wraps=engine._refresh_projections
        ) as refresh:
            repeated = engine.command_evidence_add(package, json.dumps([first, second, second]))
        self.assertEqual(repeated["added"], 0)
        self.assertEqual(repeated["duplicates"], 3)
        self.assertTrue(all(item["idempotent"] for item in repeated["records"]))
        self.assertEqual(write_json.call_count, 0)
        self.assertEqual(refresh.call_count, 0)
        self.assertEqual(state_path.read_bytes(), state_before)
        self.assertEqual(progress_path.read_bytes(), progress_before)

        stdout = StringIO()
        with patch.dict(os.environ, {"IMPL_PACKAGE_NO_SITUATION": "0"}), patch.object(
            command_groups, "_situation_footer", return_value="footer"
        ) as footer, patch("sys.stdin", StringIO(json.dumps([first, second]))), redirect_stdout(stdout):
            code = command_groups.main(package, "evidence", ["add"])
        self.assertEqual(code, 0)
        self.assertEqual(footer.call_count, 1)
        self.assertIn("footer", stdout.getvalue())

    def test_evidence_add_batch_invalid_input_does_not_write_state(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        revision = git(repo, "rev-parse", "HEAD")
        valid = self.evidence_records(revision)[2]
        invalid_batches = (
            [valid, "invalid record"],
            [valid, {**valid, "kind": []}],
            [valid, {**valid, "suiteId": []}],
            [valid, {**valid, "suiteId": "S-missing"}],
            [valid, {**valid, "artifact": []}],
            [valid, {**valid, "artifact": "missing-evidence.md"}],
            [valid, {**valid, "revision": []}],
            [valid, {**valid, "environment": []}],
            [valid, {**valid, "environment": "wrong-environment"}],
            [valid, {**valid, "conclusion": {}}],
            [valid, {**valid, "unknown": True}],
            [valid, {**valid, "recordedAt": "2026-01-01T00:00:00Z"}],
        )
        state_path = package / ".impl-package/state.json"
        progress_path = package / "progress.md"
        for payload in invalid_batches:
            with self.subTest(payload=payload[1]):
                state_before = state_path.read_bytes()
                progress_before = progress_path.read_bytes()
                failed = self.cli(repo, package, "evidence", "add", input_text=json.dumps(payload), ok=False)
                self.assertNotEqual(failed.returncode, 0)
                self.assertEqual(state_path.read_bytes(), state_before)
                self.assertEqual(progress_path.read_bytes(), progress_before)
        failed = self.cli(repo, package, "evidence", "add", input_text=json.dumps([]), ok=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(state_path.read_bytes(), state_before)
        self.assertEqual(progress_path.read_bytes(), progress_before)

    def test_evidence_add_batch_writes_and_refreshes_once(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        records = self.evidence_records(git(repo, "rev-parse", "HEAD"))
        with patch.object(engine, "_validate_state", wraps=engine._validate_state) as validate, patch.object(
            engine, "_write_json", wraps=engine._write_json
        ) as write_json, patch.object(engine, "_refresh_projections", wraps=engine._refresh_projections) as refresh, patch.object(
            validate_state, "_validate_state", validate
        ):
            result = engine.command_evidence_add(package, json.dumps(records))
        self.assertEqual(result["added"], len(records))
        self.assertEqual(write_json.call_count, 1)
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(validate.call_count, 3)
        self.assertEqual(len(self.state(package)["evidenceIndex"]["suite:S-source"]), 1)

    def test_evidence_add_batch_projection_failure_is_recoverable(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        payload = [self.evidence_records(git(repo, "rev-parse", "HEAD"))[2]]
        with patch.object(engine, "_refresh_projections", side_effect=engine.StateError("projection failed")):
            with self.assertRaisesRegex(engine.StateError, "projection failed"):
                engine.command_evidence_add(package, json.dumps(payload))
        self.assertEqual(len(self.state(package)["evidenceIndex"]["suite:S-source"]), 1)
        engine.command_refresh_progress(package)
        self.assertIn("| S-source | rule | ticket | supporting |", (package / "progress.md").read_text(encoding="utf-8"))

    def test_evidence_add_batch_keeps_ticket_and_gate_revision_semantics(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        revision = git(repo, "rev-parse", "HEAD")
        records = self.evidence_records(revision)
        result = json.loads(self.cli(repo, package, "evidence", "add", input_text=json.dumps(records)).stdout)
        self.assertEqual(result["added"], len(records))
        for ticket in ("TKT-01", "TKT-02", "TKT-03", "TKT-04"):
            self.satisfy(repo, package, ticket)
        self.add_terminal_summary(repo, package)
        passed = self.cli(
            repo,
            package,
            "gate",
            "pass",
            "--comparison-commit",
            revision,
            "--reason",
            "batch evidence",
            "--no-durable-delta-reason",
            "fixture",
        )
        self.assertEqual(json.loads(passed.stdout.splitlines()[0])["verdict"], "pass")

    def test_arrival_path_requires_exists_or_new_markers(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        ticket = package / "tickets" / "01-source.md"
        ticket.write_text(
            ticket.read_text(encoding="utf-8")
            + "\n- 到达路径：entry → TaxOfficeDelegatedAccessAdapter → arrival\n",
            encoding="utf-8",
        )

        failed = self.cli(
            repo,
            package,
            "package",
            "init",
            "--attempt",
            "initial",
            "--plan",
            "docs/implementations/20260813-example/plan.md",
            ok=False,
        )

        self.assertIn("unmarked segment", failed.stderr)

    def test_package_validate_reports_missing_exists_symbols_without_blocking(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        symbols = (
            "TaxOfficeDelegatedAccessAdapter",
            "DatevMandantPolicySnapshotMapper",
            "DatevPrivateSourceConfirmParticipant",
            "CreateDatevPolicyCandidateResponse",
        )
        route = "entry → " + " → ".join(f"EXISTS: {symbol}" for symbol in symbols) + " → arrival"
        ticket = package / "tickets" / "01-source.md"
        text = ticket.read_text(encoding="utf-8")
        ticket.write_text(text.replace("\n## Coverage\n", f"\n- 到达路径：{route}\n\n## Coverage\n"), encoding="utf-8")
        self.init(repo, package)

        result = self.cli(repo, package, "package", "validate")
        payload = json.loads(result.stdout)

        self.assertEqual(result.returncode, 0)
        self.assertEqual(payload["comparisonCommit"], git(repo, "rev-parse", "HEAD"))
        arrival_findings = [item for item in payload["findings"] if item["code"] == "arrival-exists-symbol-not-found"]
        self.assertEqual({item["symbol"] for item in arrival_findings}, set(symbols))
        self.assertTrue(all(item["code"] == "arrival-exists-symbol-not-found" for item in arrival_findings))

    def test_package_validate_checks_exists_at_comparison_commit_and_skips_new(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        ticket = package / "tickets" / "01-source.md"
        text = ticket.read_text(encoding="utf-8")
        ticket.write_text(
            text.replace(
                "\n## Coverage\n",
                "\n- 到达路径：entry → EXISTS: withTaxOfficeDelegatedFinanceScopeLease → NEW: CreateDatevPolicyCandidateResponse → arrival\n\n## Coverage\n",
            ),
            encoding="utf-8",
        )
        (repo / "src").mkdir()
        (repo / "src" / "finance.py").write_text(
            "def withTaxOfficeDelegatedFinanceScopeLease():\n    pass\n",
            encoding="utf-8",
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", "add existing arrival symbol")
        self.init(repo, package)

        payload = json.loads(self.cli(repo, package, "package", "validate").stdout)

        self.assertEqual(
            [item for item in payload["findings"] if item["code"] == "arrival-exists-symbol-not-found"],
            [],
        )

    def test_package_validate_and_situation_scope_tickets_to_current_attempt(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        historical = package / "tickets" / "90-historical.md"
        historical.write_text(
            "Ticket ID: OLD-TICKET\nAttempt ID: previous-attempt\n",
            encoding="utf-8",
        )

        validated = self.cli(repo, package, "--no-situation", "package", "validate")
        rendered = self.render_current(package)

        self.assertEqual(json.loads(validated.stdout)["tickets"], len(self.state(package)["tickets"]))
        self.assertTrue(rendered["sources"]["state"]["valid"], rendered["sources"]["state"]["reason"])
        self.assertFalse(any("OLD-TICKET" in warning for warning in rendered["warnings"]))

        unreadable = package / "tickets" / "93-unreadable.md"
        unreadable.write_bytes(b"\xff")
        rendered = self.render_current(package)
        self.assertFalse(rendered["sources"]["state"]["valid"])
        self.assertIn("93-unreadable.md", rendered["sources"]["state"]["reason"])
        unreadable.unlink()

        duplicate = package / "tickets" / "91-duplicate.md"
        duplicate.write_text("Ticket ID: TKT-01\nAttempt ID: initial\n", encoding="utf-8")
        rendered = self.render_current(package)
        rejected = self.cli(repo, package, "--no-situation", "package", "validate", ok=False)
        self.assertFalse(rendered["sources"]["state"]["valid"])
        self.assertIn("重复 Ticket ID：TKT-01", rendered["sources"]["state"]["reason"])
        self.assertIn("duplicate Ticket ID for Attempt initial", rejected.stderr)
        duplicate.unlink()

        unscoped = package / "tickets" / "92-unscoped.md"
        unscoped.write_text("Attempt ID: initial\n", encoding="utf-8")
        rendered = self.render_current(package)
        rejected = self.cli(repo, package, "--no-situation", "package", "validate", ok=False)
        self.assertFalse(rendered["sources"]["state"]["valid"])
        self.assertIn("92-unscoped.md", rendered["sources"]["state"]["reason"])
        self.assertIn("Ticket ID in 92-unscoped.md", rejected.stderr)
        unscoped.unlink()

        current_ticket = package / "tickets" / "02-transform.md"
        text = current_ticket.read_text(encoding="utf-8")
        current_ticket.write_text(
            text.replace("**Attempt ID：** initial", "**Attempt ID：** previous-attempt"),
            encoding="utf-8",
        )
        rendered = self.render_current(package)
        rejected = self.cli(repo, package, "--no-situation", "package", "validate", ok=False)

        self.assertFalse(rendered["sources"]["state"]["valid"])
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("ticket state does not match current Attempt Ticket files", rejected.stderr)

    def test_trail_append_help_shows_valid_event_and_judgment_input(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        trail_event = (
            '{"subject":"attempt","kind":"escape","deviation":"manual route",'
            '"reason":"no matching situation"}'
        )
        judgment = (
            '{"purpose":"judgment","subject":"attempt","title":"Decision",'
            '"content":"Keep the narrow path."}'
        )

        help_result = self.cli(repo, package, "--no-situation", "trail", "append", "--help")

        self.assertIn("Minimum valid stdin JSON:", help_result.stdout)
        self.assertIn(trail_event, help_result.stdout)
        self.assertNotIn(judgment, help_result.stdout)
        judgment_help = self.cli(repo, package, "--no-situation", "recovery", "judgment", "--help")
        self.assertIn(judgment, judgment_help.stdout)
        appended = self.cli(repo, package, "--no-situation", "trail", "append", input_text=trail_event)
        self.assertTrue(json.loads(appended.stdout)["appended"])
        recorded = self.cli(repo, package, "--no-situation", "recovery", "judgment", input_text=judgment)
        self.assertEqual(json.loads(recorded.stdout)["recordId"], "initial-ER-001")

    def test_checkpoint_overwrites_state_and_er_accepts_judgment_only(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        first = json.loads(self.cli(repo, package, "recovery", "checkpoint", "--subject", "ticket:TKT-01", "--next", "run source test", "--evidence", "evidence.md").stdout)
        second = json.loads(self.cli(repo, package, "recovery", "checkpoint", "--subject", "ticket:TKT-01", "--next", "read result", "--evidence", "evidence.md").stdout)
        self.assertEqual(first["subject"], "ticket:TKT-01")
        self.assertEqual(second["checkpoint"]["next"], "read result")
        state = self.state(package)
        self.assertEqual(set(state["activeCheckpoints"]), {"ticket:TKT-01"})
        er = (package / "execution/initial/execution-record.md").read_text(encoding="utf-8")
        self.assertNotIn("· checkpoint", er)
        bad = self.cli(repo, package, "recovery", "judgment", input_text=json.dumps({"purpose": "checkpoint", "subject": "attempt", "title": "bad", "content": "bad", "nextAction": "no"}), ok=False)
        self.assertIn("judgment only", bad.stderr)
        good = self.cli(repo, package, "recovery", "judgment", input_text=json.dumps({"purpose": "judgment", "subject": "attempt", "title": "Decision", "content": "Keep the narrow path."}))
        self.assertIn("recordId", json.loads(good.stdout))

    def test_handoff_checkpoint_rotates_only_with_flag_and_records_handoff(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)

        ordinary = self.cli(
            repo,
            package,
            "recovery",
            "checkpoint",
            "--subject",
            "attempt",
            "--next",
            "ordinary recovery",
            "--evidence",
            "evidence.md",
        )
        self.assertEqual(set(json.loads(ordinary.stdout)), {"subject", "checkpoint", "idempotent"})
        trail_dir = package / "execution" / "initial"
        self.assertFalse((trail_dir / "trail.001.jsonl").exists())

        handoff = self.cli(
            repo,
            package,
            "recovery",
            "checkpoint",
            "--subject",
            "attempt",
            "--next",
            "handoff recovery",
            "--evidence",
            "evidence.md",
            "--handoff",
        )
        self.assertEqual(set(json.loads(handoff.stdout)), {"subject", "checkpoint", "idempotent"})
        archive = trail_dir / "trail.001.jsonl"
        current = trail_dir / "trail.jsonl"
        archived_rows = [json.loads(line) for line in archive.read_text(encoding="utf-8").splitlines()]
        current_rows = [json.loads(line) for line in current.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(archived_rows[-1]["kind"], "checkpoint")
        self.assertEqual(current_rows[0]["kind"], "handoff")
        self.assertTrue(current_rows[0]["checkpoint"])
        self.assertEqual(current_rows[0]["next"], "handoff recovery")
        self.assertEqual(self.state(package)["activeCheckpoints"]["attempt"]["next"], "handoff recovery")

    def test_handoff_rotation_failure_does_not_fail_checkpoint(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        stderr = StringIO()

        with patch.object(attempt_store, "_rotate_trail", side_effect=OSError("disk full")), redirect_stderr(stderr):
            result = engine.command_checkpoint(package, "attempt", "continue after handoff", None, [], True)

        self.assertEqual(set(result), {"subject", "checkpoint", "idempotent"})
        self.assertEqual(self.state(package)["activeCheckpoints"]["attempt"]["next"], "continue after handoff")
        self.assertIn("trail rotation failed", stderr.getvalue())

    def test_cli_mutations_append_trail_rows_and_dedupe_repeated_checkpoint(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)

        checkpoint = self.cli(repo, package, "recovery", "checkpoint", "--subject", "attempt", "--next", "run source test", "--evidence", "evidence.md")
        repeated_checkpoint = self.cli(repo, package, "recovery", "checkpoint", "--subject", "attempt", "--next", "run source test", "--evidence", "evidence.md")
        self.assertEqual(checkpoint.returncode, 0)
        self.assertEqual(repeated_checkpoint.returncode, 0)
        self.assertEqual(set(json.loads(checkpoint.stdout)), {"subject", "checkpoint", "idempotent"})
        self.add_evidence(repo, package)
        satisfied = self.cli(
            repo,
            package,
            "ticket",
            "satisfy",
            "TKT-01",
            "--expect",
            "PENDING",
            "--revision",
            git(repo, "rev-parse", "HEAD"),
            "--environment",
            "test",
        )
        retired = self.cli(
            repo,
            package,
            "ticket",
            "retire",
            "TKT-02",
            "--expect",
            "PENDING",
            "--disposition",
            "waived",
            "--evidence",
            "evidence.md",
        )
        self.assertFalse(json.loads(satisfied.stdout)["idempotent"])
        self.assertEqual(satisfied.returncode, 0)
        self.assertEqual(set(json.loads(satisfied.stdout)), {"kind", "id", "state", "idempotent"})
        self.assertEqual(retired.returncode, 0)
        self.assertEqual(set(json.loads(retired.stdout)), {"kind", "id", "state", "idempotent"})

        rows = [json.loads(line) for line in (package / "execution/initial/trail.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["kind"], "checkpoint")
        self.assertEqual(rows[0]["subject"], "attempt")
        self.assertTrue(rows[0]["checkpoint"])
        self.assertEqual(rows[0]["next"], "run source test")
        self.assertEqual(rows[1]["kind"], "result")
        self.assertEqual(rows[1]["subject"], "ticket:TKT-01")
        self.assertEqual(rows[1]["transition"], "ticket-state")
        self.assertEqual(rows[1]["from"], "PENDING")
        self.assertEqual(rows[1]["to"], "SATISFIED")
        self.assertEqual(rows[1]["outcome"], "SATISFIED")
        self.assertEqual(rows[2]["subject"], "ticket:TKT-02")
        self.assertEqual(rows[2]["outcome"], "RETIRED")
        self.assertEqual(rows[2]["to"], "RETIRED")
        self.assertEqual([row["seq"] for row in rows], [1, 2, 3])

    def test_trail_append_assigns_sequence_and_common_fields(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)

        fact = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({"kind": "fact", "subject": "attempt", "key": "review.terminal_summary", "value": {"placeholder": True}}),
        )
        dispatch = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt", "outcome": "RUNNING", "worker": "worker-01", "returned": False}),
        )
        self.assertEqual(json.loads(fact.stdout)["appended"], True)
        self.assertEqual(json.loads(dispatch.stdout)["appended"], True)
        rows = [json.loads(line) for line in (package / "execution/initial/trail.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["seq"] for row in rows], [1, 2])
        for row in rows:
            self.assertEqual(row["v"], 1)
            self.assertTrue(row["ts"].endswith("Z"))
            self.assertEqual(row["head"], git(repo, "rev-parse", "HEAD"))
        self.assertNotIn("situation_digest", rows[1])

    def test_trail_append_named_flags_merge_into_event(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)

        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            "--review-phase",
            "initial",
            "--review-track",
            "Track A",
            "--review-recheck",
            input_text=json.dumps(
                {
                    **self.dispatch_fields(), "kind": "dispatch",
                    "subject": "attempt",
                    "outcome": "RUNNING",
                    "worker": "worker-01",
                    "returned": False,
                }
            ),
        )

        self.assertTrue(json.loads(result.stdout)["appended"])
        row = json.loads((package / "execution/initial/trail.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertNotIn("situation_digest", row)
        self.assertEqual(row["review_phase"], "initial")
        self.assertEqual(row["review_track"], "Track A")
        self.assertTrue(row["review_recheck"])

    def test_trail_append_named_flags_reject_invalid_values(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        payload = json.dumps({"kind": "fact", "subject": "attempt", "key": "review.terminal_summary", "value": {"placeholder": True}})

        invalid = (
            (("--review-phase", "terminal"), "invalid choice"),
            (("--review-track", "Track E"), "invalid choice"),
        )
        for index, ((option, value), message) in enumerate(invalid):
            result = self.cli(
                repo,
                package,
                "trail",
                "append",
                option,
                value,
                input_text=payload,
                ok=False,
                subprocess=index == 0,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn(message, result.stderr)

    def test_trail_append_named_flags_reject_conflicting_stdin_values(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        base = {
            **self.dispatch_fields(), "kind": "dispatch",
            "subject": "attempt",
            "outcome": "RUNNING",
            "worker": "worker-01",
            "returned": False,
        }
        conflicts = (
            (("--review-phase", "finding-closure"), {"review_phase": "initial", "review_track": "Track A"}, "review_phase"),
            (("--review-track", "Track B"), {"review_phase": "initial", "review_track": "Track A"}, "review_track"),
            (("--review-recheck", None), {"review_recheck": False}, "review_recheck"),
        )
        for (option, value), fields, field in conflicts:
            argv = ["trail", "append", option]
            if value is not None:
                argv.append(value)
            result = self.cli(repo, package, *argv, input_text=json.dumps({**base, **fields}), ok=False)
            self.assertIn("conflicts", result.stderr)
            self.assertIn(field, result.stderr)

    def test_trail_append_named_flags_accept_matching_stdin_values(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        payload = {
            **self.dispatch_fields(), "kind": "dispatch",
            "subject": "attempt",
            "outcome": "RUNNING",
            "worker": "worker-01",
            "returned": False,
            "review_phase": "initial",
            "review_track": "Track A",
            "review_recheck": True,
        }

        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            "--review-phase",
            "initial",
            "--review-track",
            "Track A",
            "--review-recheck",
            input_text=json.dumps(payload),
        )
        self.assertTrue(json.loads(result.stdout)["appended"])

    def test_trail_append_stdin_named_fields_remain_compatible(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps(
                {
                    **self.dispatch_fields(), "kind": "dispatch",
                    "subject": "attempt",
                    "outcome": "RUNNING",
                    "worker": "worker-01",
                    "returned": False,
                    "review_phase": "initial",
                    "review_track": "Track A",
                    "review_recheck": False,
                }
            ),
        )
        self.assertTrue(json.loads(result.stdout)["appended"])

    def test_review_dispatch_fields_use_closed_vocabulary_and_pairing(self) -> None:
        base = {
            **self.dispatch_fields(), "kind": "dispatch",
            "subject": "attempt",
            "outcome": "RUNNING",
            "worker": "worker-01",
            "returned": False,
        }

        valid = engine._validate_trail_event(
            {**base, "review_phase": "terminal-final", "review_track": "Track D", "review_recheck": True}
        )
        self.assertEqual(valid["review_phase"], "terminal-final")
        self.assertEqual(valid["review_track"], "Track D")

        for invalid_phase in ("terminal", "final", 1):
            with self.assertRaisesRegex(engine.StateError, "initial.*finding-closure.*terminal-final"):
                engine._validate_trail_event(
                    {**base, "review_phase": invalid_phase, "review_track": "Track A"}
                )
        for invalid_track in ("Track C source recheck", "Track E", 1):
            with self.assertRaisesRegex(engine.StateError, "Track A.*Track B.*Track C.*Track D"):
                engine._validate_trail_event(
                    {**base, "review_phase": "initial", "review_track": invalid_track}
                )

        for partial in (
            {**base, "review_phase": "initial"},
            {**base, "review_track": "Track A"},
        ):
            with self.assertRaisesRegex(engine.StateError, "review_phase.*review_track"):
                engine._validate_trail_event(partial)

        self.assertEqual(engine._validate_trail_event(base), base)
        with self.assertRaisesRegex(engine.StateError, "review_recheck.*boolean"):
            engine._validate_trail_event(
                {**base, "review_phase": "initial", "review_track": "Track A", "review_recheck": "true"}
            )

    def test_trail_append_dispatch_without_digest_passes_when_not_blocked(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.assertFalse(self.render_current(package)["blocking"])
        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt", "outcome": "RUNNING", "worker": "worker-01", "returned": False}),
        )
        self.assertTrue(json.loads(result.stdout)["appended"])
        self.assertFalse((package / "execution/initial/situation-digest.json").exists())

    def test_trail_append_dispatch_rejects_real_projection_drift_and_lists_slug(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        # progress.md 漂移会自动重建；Execution Record 投影漂移仍阻塞派发。
        record = package / "execution/initial/execution-record.md"
        record.write_text(record.read_text(encoding="utf-8").replace("active", "frozen", 1), encoding="utf-8")
        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt",
                                   "worker": "worker-01", "outcome": "RUNNING", "returned": False}),
            ok=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("package.record.projection-drift", result.stderr)
        self.assertFalse((package / "execution/initial/trail.jsonl").exists())

    def test_trail_append_dispatch_rebuilds_drifted_progress(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        progress = package / "progress.md"
        clean = progress.read_text(encoding="utf-8")
        progress.write_text("drift", encoding="utf-8")
        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt",
                                   "worker": "worker-01", "outcome": "RUNNING", "returned": False}),
        )
        self.assertTrue(json.loads(result.stdout)["appended"])
        self.assertEqual(progress.read_text(encoding="utf-8"), clean)

    def test_old_trail_row_with_situation_digest_still_parses_and_new_digest_is_ignored(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        event = {**self.dispatch_fields(), "kind": "dispatch", "subject": "attempt", "worker": "worker-01",
                 "outcome": "RUNNING", "returned": False}
        old = {"v": 1, "seq": 1, "ts": "2026-08-18T10:00:00Z", "head": git(repo, "rev-parse", "HEAD"),
               **event, "situation_digest": "a1b2c3d4e5f6"}
        trail = package / "execution/initial/trail.jsonl"
        trail.parent.mkdir(parents=True, exist_ok=True)
        trail.write_text(json.dumps(old) + "\n", encoding="utf-8")
        self.assertEqual(engine._active_trail_rows(package, "initial")[0]["situation_digest"], "a1b2c3d4e5f6")
        self.assertEqual(engine._validate_trail_event({**event, "situation_digest": "not-a-digest"}), event)
        again = engine.command_trail_append(package, json.dumps({**event, "situation_digest": "deadbeefdead"}))
        self.assertFalse(again["appended"])
        self.assertEqual(self.render_current(package)["in_flight"][0]["dispatch_id"], "dispatch-01")

    def test_trail_append_non_dispatch_kinds_do_not_require_situation_digest(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.cli(repo, package, "trail", "append", input_text=json.dumps({
            **self.dispatch_fields(), "kind": "dispatch", "subject": "attempt",
            "worker": "worker-01", "outcome": "RUNNING", "returned": False,
        }))
        for payload in (
            {"kind": "escape", "subject": "attempt", "deviation": "manual", "reason": "fixture"},
            {"kind": "fact", "subject": "attempt", "key": "review.terminal_summary", "value": {"placeholder": True}},
            {"kind": "worker-return", "subject": "attempt", "outcome": "DONE", "of": "dispatch-01", "return_id": "return-01"},
        ):
            result = self.cli(repo, package, "trail", "append", input_text=json.dumps(payload))
            self.assertTrue(json.loads(result.stdout)["appended"])

    def test_trail_append_rejects_removed_fact_key(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({"kind": "fact", "subject": "attempt", "key": "attempt.in_flight", "value": True}),
            ok=False,
        )
        self.assertIn("attempt.in_flight", result.stderr)
        self.assertFalse((package / "execution/initial/trail.jsonl").exists())

    def test_trail_append_rejects_unsupported_kind(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        result = self.cli(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({"kind": "checkpoint", "subject": "attempt"}),
            ok=False,
        )
        self.assertIn("invalid trail kind", result.stderr)
        self.assertIn("worker-return", result.stderr)

    def test_trail_append_failure_returns_nonzero(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        stderr = StringIO()
        stdout = StringIO()
        payload = json.dumps({"kind": "escape", "subject": "attempt", "deviation": "manual", "reason": "fixture"})
        with patch.object(cmd_trail, "_append_trail", side_effect=OSError("disk full")), patch.object(command_groups.sys, "stdin", StringIO(payload)), redirect_stderr(stderr), redirect_stdout(stdout):
            result = command_groups.main(package, "trail", ["append"])
        self.assertEqual(result, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("disk full", stderr.getvalue())

    def test_trail_append_failure_does_not_fail_ticket_mutation(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        revision = git(repo, "rev-parse", "HEAD")
        stderr = StringIO()

        with patch.object(attempt_store, "_append_trail", side_effect=OSError("disk full")), redirect_stderr(stderr):
            result = engine.command_set_state(
                package,
                "TKT-01",
                "SATISFIED",
                "PENDING",
                revision,
                "test",
                None,
                None,
                None,
                None,
                None,
            )

        self.assertFalse(result["idempotent"])
        self.assertEqual(self.state(package)["tickets"]["TKT-01"]["state"], "SATISFIED")
        self.assertIn("trail append failed", stderr.getvalue())

    def test_superseded_requires_successor_and_no_inbound_edges(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        bad = self.cli(repo, package, "ticket", "retire", "TKT-01", "--expect", "PENDING", "--disposition", "superseded", "--evidence", "evidence.md", ok=False)
        self.assertIn("successor", bad.stderr)
        failed = self.cli(repo, package, "ticket", "retire", "TKT-01", "--expect", "PENDING", "--disposition", "superseded", "--successor", "TKT-02", "--evidence", "evidence.md", ok=False)
        self.assertIn("inbound edges", failed.stderr)
        self.assertEqual(self.state(package)["tickets"]["TKT-01"], {"state": "PENDING"})

    def test_superseded_ticket_releases_only_after_successor_is_released(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        for name in ("02-transform.md", "03-verify.md", "04-publish.md"):
            ticket = package / "tickets" / name
            text = ticket.read_text(encoding="utf-8")
            text = text.replace("implementation: TKT-01", "implementation: TKT-02")
            text = text.replace("acceptance: TKT-01", "acceptance: TKT-02")
            text = text.replace("release: TKT-01", "release: TKT-02")
            if name == "02-transform.md":
                text = text.replace("- implementation: TKT-02", "- None")
            ticket.write_text(text, encoding="utf-8")
        self.init(repo, package)
        self.cli(repo, package, "ticket", "retire", "TKT-01", "--expect", "PENDING", "--disposition", "superseded", "--successor", "TKT-02", "--evidence", "evidence.md")
        self.add_evidence(repo, package)
        blocked = self.cli(repo, package, "ticket", "satisfy", "TKT-03", "--expect", "PENDING", "--revision", git(repo, "rev-parse", "HEAD"), "--environment", "test", ok=False)
        self.assertIn("dependencies are not released", blocked.stderr)
        head = git(repo, "rev-parse", "HEAD")
        preflight = ["gate", "preflight", "--comparison-commit", head, "--no-durable-delta-reason", "fixture"]
        before = self.cli(repo, package, *preflight, ok=False)
        self.assertIn("TKT-01 已 RETIRED/superseded，但 successor TKT-02 未释放", before.stdout + before.stderr)
        self.satisfy(repo, package, "TKT-02")
        self.satisfy(repo, package, "TKT-03")
        after = self.cli(repo, package, *preflight, ok=False)
        self.assertNotIn("TKT-01", after.stdout + after.stderr)

    def test_retired_is_terminal_and_identical_retry_is_idempotent(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        retired = self.cli(repo, package, "ticket", "retire", "TKT-01", "--expect", "PENDING", "--disposition", "waived", "--evidence", "evidence.md")
        self.assertFalse(json.loads(retired.stdout)["idempotent"])
        repeated = self.cli(repo, package, "ticket", "retire", "TKT-01", "--expect", "RETIRED", "--disposition", "waived", "--evidence", "evidence.md")
        self.assertTrue(json.loads(repeated.stdout)["idempotent"])
        before = self.state(package)["tickets"]["TKT-01"]
        for target in ("pending", "block"):
            args = ["ticket", target, "TKT-01", "--expect", "RETIRED"]
            if target == "block":
                args += ["--evidence", "evidence.md"]
            failed = self.cli(repo, package, *args, ok=False)
            self.assertIn("terminal", failed.stderr)
            self.assertEqual(self.state(package)["tickets"]["TKT-01"], before)

    def test_needs_revalidation_invalidates_ticket_owned_evidence_only(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        self.satisfy(repo, package, "TKT-01")
        transition = self.cli(
            repo, package, "ticket", "needs-revalidation", "TKT-01", "--expect", "SATISFIED",
            "--invalidated-by", "spec-change",
        )
        result = json.loads(transition.stdout)
        self.assertEqual(result["state"], "NEEDS-REVALIDATION")
        self.assertEqual(result["invalidatedEvidence"], 1)
        self.assertNotIn("claims", result)
        index = self.state(package)["evidenceIndex"]
        self.assertTrue(all(row.get("invalidatedBy") == "spec-change" for row in index["suite:S-source"]))
        self.assertTrue(all(row.get("invalidatedBy") is None for row in index["suite:S-safety"]))
        self.assertTrue(all(row.get("invalidatedBy") is None for row in index["journey:run-1:J1-S1"]))
        repeated = json.loads(self.cli(
            repo, package, "ticket", "needs-revalidation", "TKT-01", "--expect", "NEEDS-REVALIDATION",
            "--invalidated-by", "spec-change",
        ).stdout)
        self.assertTrue(repeated["idempotent"])
        self.cli(repo, package, "ticket", "pending", "TKT-01", "--expect", "NEEDS-REVALIDATION", "--revalidation-plan", "docs/implementations/20260813-example/plan.md")
        old_only = self.cli(repo, package, "ticket", "satisfy", "TKT-01", "--expect", "PENDING", "--revision", git(repo, "rev-parse", "HEAD"), "--environment", "test", ok=False)
        self.assertIn("Suite S-source", old_only.stderr)
        self.add_evidence(repo, package)
        self.satisfy(repo, package, "TKT-01")

    def test_needs_revalidation_requires_reason_and_has_no_claim_option(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        self.satisfy(repo, package, "TKT-01")
        no_reason = self.cli(repo, package, "ticket", "needs-revalidation", "TKT-01", "--expect", "SATISFIED", ok=False)
        self.assertIn("--invalidated-by", no_reason.stderr)
        with_claim = self.cli(
            repo, package, "ticket", "needs-revalidation", "TKT-01", "--expect", "SATISFIED",
            "--claim", "AC-1", "--invalidated-by", "x", ok=False,
        )
        self.assertIn("--claim", with_claim.stderr)
        self.assertEqual(self.state(package)["tickets"]["TKT-01"]["state"], "SATISFIED")

    def test_evidence_invalidate_requires_key_and_retire_claim_is_gone(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        no_key = self.cli(repo, package, "evidence", "invalidate", "--invalidated-by", "x", ok=False)
        self.assertIn("--key", no_key.stderr)
        legacy = self.cli(repo, package, "evidence", "invalidate", "--ticket", "TKT-01", "--claim", "AC-1", "--artifact", "evidence.md", "--invalidated-by", "x", ok=False)
        self.assertNotEqual(legacy.returncode, 0)
        retired = self.cli(repo, package, "evidence", "retire-claim", "--ticket", "TKT-01", "--claim", "AC-1", ok=False)
        self.assertNotEqual(retired.returncode, 0)
        invalidated = json.loads(self.cli(repo, package, "evidence", "invalidate", "--key", "suite:S-safety", "--invalidated-by", "x").stdout)
        self.assertEqual(invalidated, {"evidenceKey": "suite:S-safety", "idempotent": False, "invalidated": True})

    def test_unsupported_state_format_is_rejected_by_every_command(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        state_path = package / ".impl-package/state.json"
        state = self.state(package)
        state["formatVersion"] = "3.5"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        before = state_path.read_bytes()
        record = json.dumps(self.evidence_records(git(repo, "rev-parse", "HEAD"))[2])
        invocations = (
            (("package", "validate"), None),
            (("package", "status"), None),
            (("package", "refresh-progress"), None),
            (("package", "init", "--attempt", "initial", "--plan", "docs/implementations/20260813-example/plan.md"), None),
            (("evidence", "add"), record),
            (("evidence", "invalidate", "--key", "suite:S-safety", "--invalidated-by", "x"), None),
            (("ticket", "block", "TKT-01", "--expect", "PENDING", "--evidence", "evidence.md"), None),
            (("recovery", "checkpoint", "--next", "x", "--evidence", "evidence.md"), None),
            (("trail", "append"), json.dumps({"kind": "escape", "subject": "attempt", "deviation": "x", "reason": "y"})),
            (("gate", "blocked", "--comparison-commit", "HEAD", "--reason", "x"), None),
        )
        for args, input_text in invocations:
            with self.subTest(args=args):
                failed = self.cli(repo, package, "--no-situation", *args, input_text=input_text, ok=False)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("format 3.5 is no longer supported; start a new package", failed.stderr)
        self.assertEqual(state_path.read_bytes(), before)

    def test_plan_without_acceptance_journey_is_rejected(self) -> None:
        temp, repo, package = self.make_repo(initialized=False)
        self.addCleanup(temp.cleanup)
        plan = package / "plan.md"
        plan.write_text(plan.read_text(encoding="utf-8").replace("Acceptance: journey\n", ""), encoding="utf-8")
        failed = self.cli(
            repo, package, "package", "init", "--attempt", "initial",
            "--plan", "docs/implementations/20260813-example/plan.md", ok=False,
        )
        self.assertIn("Acceptance: journey", failed.stderr)
        self.assertFalse((package / ".impl-package/state.json").exists())

    def test_ticket_bytes_are_stable_after_runtime_updates(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        before = {path.name: path.read_bytes() for path in (package / "tickets").glob("*.md")}
        self.add_evidence(repo, package)
        self.satisfy(repo, package, "TKT-01")
        self.cli(repo, package, "recovery", "checkpoint", "--subject", "ticket:TKT-01", "--next", "run verification", "--evidence", "evidence.md")
        self.cli(repo, package, "package", "refresh-progress")
        self.satisfy(repo, package, "TKT-02")
        self.satisfy(repo, package, "TKT-03")
        self.satisfy(repo, package, "TKT-04")
        head = git(repo, "rev-parse", "HEAD")
        self.add_terminal_summary(repo, package)
        self.cli(repo, package, "gate", "pass", "--comparison-commit", head, "--reason", "stable ticket fixture", "--no-durable-delta-reason", "fixture", "--environment", "test")
        for path in (package / "tickets").glob("*.md"):
            self.assertEqual(path.read_bytes(), before[path.name])

    def test_blocked_retains_direct_evidence_and_does_not_enter_ready(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.cli(repo, package, "ticket", "block", "TKT-01", "--expect", "PENDING", "--evidence", "evidence.md")
        self.assertEqual(self.state(package)["tickets"]["TKT-01"], {"state": "BLOCKED", "evidence": "evidence.md"})
        status = json.loads(self.cli(repo, package, "package", "validate").stdout)
        self.assertNotIn("TKT-01", status["readyTickets"])

    def test_gate_checks_release_edges_and_clears_active_checkpoints(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        self.satisfy(repo, package, "TKT-01")
        self.satisfy(repo, package, "TKT-02")
        self.satisfy(repo, package, "TKT-03")
        self.satisfy(repo, package, "TKT-04")
        self.cli(repo, package, "recovery", "checkpoint", "--next", "gate", "--evidence", "evidence.md")
        head = git(repo, "rev-parse", "HEAD")
        gate_args = ("gate", "pass", "--comparison-commit", head, "--reason", "fixture", "--no-durable-delta-reason", "fixture", "--environment", "test")
        rejected = self.cli(repo, package, *gate_args, ok=False, subprocess=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("terminal review coverage", rejected.stderr + rejected.stdout)
        self.assertIn("trail append --help", rejected.stderr + rejected.stdout)
        # Applicable Track B missing its PASS keeps coverage incomplete.
        self.add_terminal_summary(repo, package, tracks=("Track A", "Track B"))
        coverage = engine.terminal_coverage_fact(package)
        self.assertTrue(coverage.known)
        self.assertIs(coverage.value, False)
        self.assertIn("Track C", coverage.reason)
        self.assertNotEqual(self.cli(repo, package, *gate_args, ok=False).returncode, 0)
        # A report header that disagrees with the summary names the expected and the actual header.
        self.add_terminal_summary(repo, package)
        (package / "execution/initial/review-a.md").write_text(
            f"verdict: PASS\nreviewed-head: {head}\nreview-run: other\nreview-track: Track A\n\n", encoding="utf-8")
        mismatch = engine.terminal_coverage_fact(package)
        self.assertIs(mismatch.value, False)
        self.assertIn("期望", mismatch.reason)
        self.assertIn("'review-run': 'other'", mismatch.reason)
        unknown_reason = "无法读取 execution/initial/trail.jsonl"
        with patch.object(cmd_gate, "terminal_coverage_fact", return_value=Fact.unknown(unknown_reason)):
            with self.assertRaises(engine.StateError) as unknown_rejection:
                engine.command_gate(package, "pass", head, "fixture", [], [], "fixture", "test")
        message = str(unknown_rejection.exception)
        self.assertIn(unknown_reason, message)
        self.assertIn("terminal review coverage unknown", message)
        # A/B/C completes terminal coverage.
        self.add_terminal_summary(repo, package)
        coverage = engine.terminal_coverage_fact(package)
        self.assertTrue(coverage.known)
        self.assertIs(coverage.value, True)
        result = self.cli(repo, package, *gate_args)
        self.assertEqual(json.loads(result.stdout.splitlines()[0])["verdict"], "pass")
        self.assertEqual(self.state(package)["activeCheckpoints"], {})
        self.assertEqual(self.state(package)["attemptHistory"][-1]["lifecycle"], "frozen")

    def test_gate_rejects_path_durable_delta_and_preflight_reports_durable_gap(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        head = git(repo, "rev-parse", "HEAD")
        invalid = "execution/initial/durable-delta.md"

        rejected = self.cli(
            repo, package, "gate", "blocked", "--comparison-commit", head,
            "--reason", "fixture", "--durable-delta", invalid, ok=False,
        )
        message = rejected.stderr + rejected.stdout
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("one line '<delta-id>: <text>'", message)
        expected_error = f"invalid --durable-delta value {invalid!r}"
        self.assertIn(expected_error, message)

        preflight = self.cli(
            repo, package, "gate", "preflight", "--comparison-commit", head,
            "--durable-delta", invalid, ok=False,
        )
        self.assertNotEqual(preflight.returncode, 0)
        self.assertIn("[durable]", preflight.stdout)
        self.assertIn(expected_error, preflight.stdout)
        self.assertIn('--durable-delta "<delta-id>: <事实增量及 truth pointer>"', preflight.stdout)

    def test_gate_durable_delta_round_trips_and_no_delta_writes_both_lines(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        head = git(repo, "rev-parse", "HEAD")

        self.cli(
            repo, package, "gate", "blocked", "--comparison-commit", head,
            "--reason", "fixture", "--evidence", "evidence.md",
            "--durable-delta", "DD-1: stable fact; docs/reference.md §2",
        )
        gate = (package / "gate.md").read_text(encoding="utf-8")
        evidence_section = gate.split("## Evidence\n", 1)[1].split("\n## Durable Deltas\n", 1)[0]
        self.assertEqual(evidence_section.strip(), "- evidence.md")
        durable_section = gate.split("## Durable Deltas\n", 1)[1]
        self.assertEqual(durable_section.strip(), "- DD-1: stable fact; docs/reference.md §2")
        parsed = collect_sources.parse_durable_deltas(gate)
        self.assertEqual(parsed["status"], "ok")
        self.assertEqual(parsed["deltas"][0]["deltaId"], "DD-1")
        self.assertEqual(parsed["deltas"][0]["statement"], "stable fact; docs/reference.md §2")

        self.init(repo, package)
        self.cli(
            repo, package, "gate", "blocked", "--comparison-commit", head,
            "--reason", "fixture", "--evidence", "evidence.md",
        )
        gate = (package / "gate.md").read_text(encoding="utf-8")
        self.assertIn("## Evidence\n- evidence.md\n", gate)
        durable_section = gate.split("## Durable Deltas\n", 1)[1]
        self.assertEqual(durable_section.strip(), "- none\n- Reason: none")
        self.assertEqual(collect_sources.parse_durable_deltas(gate)["status"], "none")

        self.cli(
            repo, package, "gate", "blocked", "--comparison-commit", head,
            "--reason", "fixture", "--no-durable-delta-reason", "no lasting project change",
        )
        gate = (package / "gate.md").read_text(encoding="utf-8")
        durable_section = gate.split("## Durable Deltas\n", 1)[1]
        self.assertEqual(durable_section.strip(), "- none\n- Reason: no lasting project change")

    def test_gate_rejects_invalid_durable_delta_for_every_verdict(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        head = git(repo, "rev-parse", "HEAD")

        invalid_values = (
            "execution/initial/durable-delta.md",
            "none: this is not a delta ID",
            "Reason: not a delta",
            "rEaSoN: not a delta",
            "bad/id: invalid delta ID",
            "DD-1: first line\nsecond line",
        )
        for verdict in engine.VERDICTS:
            for value in invalid_values:
                with self.subTest(verdict=verdict, value=value), self.assertRaisesRegex(engine.StateError, "invalid --durable-delta"):
                    engine.command_gate(package, verdict, head, "fixture", [], [value], None, None)

    def test_legacy_track_b_report_in_terminal_summary_stays_readable(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        for ticket_id in ("TKT-01", "TKT-02", "TKT-03", "TKT-04"):
            self.satisfy(repo, package, ticket_id)
        head = git(repo, "rev-parse", "HEAD")
        self.add_terminal_summary(repo, package, tracks=("Track A", "Track B", "Track C"))
        result = self.cli(repo, package, "gate", "pass", "--comparison-commit", head, "--reason", "fixture", "--no-durable-delta-reason", "fixture", "--environment", "test")
        self.assertEqual(json.loads(result.stdout.splitlines()[0])["verdict"], "pass")

    def test_terminal_gate_archives_ticket_state_idempotently(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        for ticket_id in ("TKT-01", "TKT-02", "TKT-03", "TKT-04"):
            self.satisfy(repo, package, ticket_id)
        head = git(repo, "rev-parse", "HEAD")

        self.add_terminal_summary(repo, package)
        self.cli(
            repo,
            package,
            "gate",
            "pass",
            "--comparison-commit",
            head,
            "--reason",
            "fixture",
            "--no-durable-delta-reason",
            "fixture",
            "--environment",
            "test",
        )

        archive_path = package / ".impl-package" / "attempts" / "initial.json"
        archive = json.loads(archive_path.read_text(encoding="utf-8"))
        self.assertEqual(archive["attempt"], "initial")
        self.assertEqual(set(archive["tickets"]), {"TKT-01", "TKT-02", "TKT-03", "TKT-04"})
        self.assertTrue(all(row["state"] == "SATISFIED" for row in archive["tickets"].values()))
        before = archive_path.read_bytes()

        repeated = self.cli(
            repo,
            package,
            "gate",
            "pass",
            "--comparison-commit",
            head,
            "--reason",
            "fixture",
            "--no-durable-delta-reason",
            "fixture",
            "--environment",
            "test",
        )
        self.assertTrue(json.loads(repeated.stdout.splitlines()[0])["idempotent"])
        self.assertEqual(archive_path.read_bytes(), before)

    def test_package_archive_attempt_backfills_from_revision_and_rejects_conflict(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        self.add_evidence(repo, package)
        for ticket_id in ("TKT-01", "TKT-02", "TKT-03", "TKT-04"):
            self.satisfy(repo, package, ticket_id)
        head = git(repo, "rev-parse", "HEAD")
        self.cli(
            repo,
            package,
            "gate",
            "defer",
            "--comparison-commit",
            head,
            "--reason",
            "fixture",
            "--no-durable-delta-reason",
            "fixture",
        )
        git(repo, "add", ".")
        git(repo, "commit", "-m", "freeze initial attempt")
        revision = git(repo, "rev-parse", "HEAD")
        archive_path = package / ".impl-package" / "attempts" / "initial.json"
        archive_path.unlink()

        created = self.cli(
            repo,
            package,
            "package",
            "archive-attempt",
            "--attempt",
            "initial",
            "--from-revision",
            revision,
        )
        self.assertFalse(json.loads(created.stdout)["idempotent"])
        repeated = self.cli(
            repo,
            package,
            "package",
            "archive-attempt",
            "--attempt",
            "initial",
            "--from-revision",
            revision,
        )
        self.assertTrue(json.loads(repeated.stdout)["idempotent"])

        archive = json.loads(archive_path.read_text(encoding="utf-8"))
        archive["tickets"]["TKT-01"] = {"state": "PENDING"}
        archive_path.write_text(json.dumps(archive), encoding="utf-8")
        conflict = self.cli(
            repo,
            package,
            "package",
            "archive-attempt",
            "--attempt",
            "initial",
            "--from-revision",
            revision,
            ok=False,
        )
        self.assertIn("archive conflict", conflict.stderr)

    def test_next_attempt_init_archives_a_legacy_frozen_attempt_before_replacement(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        head = git(repo, "rev-parse", "HEAD")
        self.cli(
            repo,
            package,
            "gate",
            "defer",
            "--comparison-commit",
            head,
            "--reason",
            "fixture",
            "--no-durable-delta-reason",
            "fixture",
        )
        archive_path = package / ".impl-package" / "attempts" / "initial.json"
        archive_path.unlink()
        patch_plan = package / "patch-plan.md"
        patch_plan.write_text(
            (package / "plan.md").read_text(encoding="utf-8").replace("Attempt ID：initial", "Attempt ID：patch").replace("@ TKT-01", "@ TKT-05"),
            encoding="utf-8",
        )
        patch_ticket = package / "tickets" / "05-patch.md"
        patch_ticket.write_text(
            (package / "tickets" / "01-source.md")
            .read_text(encoding="utf-8")
            .replace("TKT-01", "TKT-05")
            .replace("initial", "patch"),
            encoding="utf-8",
        )

        self.cli(
            repo,
            package,
            "package",
            "init",
            "--attempt",
            "patch",
            "--plan",
            "docs/implementations/20260813-example/patch-plan.md",
        )

        archive = json.loads(archive_path.read_text(encoding="utf-8"))
        self.assertEqual(archive["attempt"], "initial")
        self.assertEqual(set(archive["tickets"]), {"TKT-01", "TKT-02", "TKT-03", "TKT-04"})
        self.assertEqual(set(self.state(package)["tickets"]), {"TKT-05"})

    def _reinit(self, repo: Path, package: Path, *, ok: bool = True):
        return self.cli(repo, package, "package", "init", "--attempt", "initial", "--plan", "docs/implementations/20260813-example/plan.md", ok=ok)

    def _recut(self, package: Path) -> None:
        source = (package / "tickets/01-source.md").read_text(encoding="utf-8")
        for number in ("05", "06"):
            (package / f"tickets/{number}-recut.md").write_text(source.replace("TKT-01", f"TKT-{number}"), encoding="utf-8")
        plan = package / "plan.md"
        text = plan.read_text(encoding="utf-8").replace("@ TKT-01", "@ TKT-05")
        for action in ("setup", "precheck", "cleanup"):
            text = text.replace(f"harness.py {action}", f"harness_v2.py {action}")
        plan.write_text(text, encoding="utf-8")

    def test_init_rerun_adds_recut_tickets_and_syncs_harness(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.cli(repo, package, "ticket", "block", "TKT-02", "--expect", "PENDING", "--evidence", "evidence.md")
        before = self.state(package)
        self._recut(package)

        result = json.loads(self._reinit(repo, package).stdout)

        self.assertEqual(result["addedTickets"], ["TKT-05", "TKT-06"])
        self.assertTrue(result["harnessUpdated"])
        after = self.state(package)
        self.assertEqual(after["tickets"], {**before["tickets"], "TKT-05": {"state": "PENDING"}, "TKT-06": {"state": "PENDING"}})
        self.assertEqual(after["evidenceIndex"], before["evidenceIndex"])
        self.assertEqual(after["acceptance"]["harness"]["setup"], "python harness_v2.py setup")
        self.assertEqual(after["acceptance"]["harness"]["firstVisibleStep"]["ticket"], "TKT-05")
        self.assertEqual({key: value for key, value in after["acceptance"].items() if key != "harness"}, {key: value for key, value in before["acceptance"].items() if key != "harness"})
        self.assertIn("Approved", (package / "tickets/05-recut.md").read_text(encoding="utf-8"))
        self.cli(repo, package, "package", "validate")

        state_bytes = (package / ".impl-package/state.json").read_bytes()
        again = json.loads(self._reinit(repo, package).stdout)
        self.assertNotIn("addedTickets", again)
        self.assertNotIn("harnessUpdated", again)
        self.assertNotIn("predecessorsUpdated", again)
        self.assertEqual((package / ".impl-package/state.json").read_bytes(), state_bytes)

        self.cli(repo, package, "ticket", "retire", "TKT-02", "--expect", "BLOCKED", "--disposition", "superseded", "--successor", "TKT-05", "--evidence", "evidence.md")
        self.assertEqual(self.state(package)["tickets"]["TKT-02"]["successor"], "TKT-05")

    def test_init_rerun_syncs_predecessors_together_with_recut_tickets(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self._recut(package)
        (repo / "upstream").mkdir()
        plan = package / "plan.md"
        text = plan.read_text(encoding="utf-8")
        self.assertIn("前置包（Predecessors）：None", text)
        plan.write_text(text.replace("前置包（Predecessors）：None", "前置包（Predecessors）：upstream"), encoding="utf-8")

        result = json.loads(self._reinit(repo, package).stdout)

        self.assertTrue(result["predecessorsUpdated"])
        self.assertEqual(result["addedTickets"], ["TKT-05", "TKT-06"])
        self.assertEqual(self.state(package)["predecessors"], ["upstream"])
        self.cli(repo, package, "package", "validate")

    def _package_bytes(self, package: Path) -> dict[str, bytes]:
        paths = [package / ".impl-package/state.json", package / "progress.md", *sorted((package / "tickets").glob("*.md"))]
        return {path.name: path.read_bytes() for path in paths if path.is_file()}

    def test_init_rerun_rejects_new_unreleased_edge_on_satisfied_ticket(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.add_evidence(repo, package)
        self.satisfy(repo, package, "TKT-01")
        self._recut(package)
        satisfied = package / "tickets/01-source.md"
        original = satisfied.read_text(encoding="utf-8")
        self.assertIn("- None", original)
        satisfied.write_text(original.replace("- None", "- implementation: TKT-05"), encoding="utf-8")
        before = self._package_bytes(package)

        failed = self._reinit(repo, package, ok=False)

        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("TKT-01", failed.stderr)
        self.assertIn("ticket needs-revalidation", failed.stderr)
        self.assertEqual(self._package_bytes(package), before)

        # the correction named by the error works with the existing commands
        satisfied.write_text(original, encoding="utf-8")
        self._reinit(repo, package)
        self.cli(repo, package, "ticket", "needs-revalidation", "TKT-01", "--expect", "SATISFIED", "--invalidated-by", "re-cut")
        satisfied.write_text(original.replace("- None", "- implementation: TKT-05"), encoding="utf-8")
        self._reinit(repo, package)
        self.cli(repo, package, "package", "validate")

    def test_init_rerun_preflight_failure_writes_nothing(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self._recut(package)
        record = package / "execution/initial/execution-record.md"
        record.write_text(record.read_text(encoding="utf-8").replace("- Gate: open", "- Gate: blocked"), encoding="utf-8")
        before = self._package_bytes(package)

        failed = self._reinit(repo, package, ok=False)

        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Execution Record", failed.stderr)
        self.assertEqual(self._package_bytes(package), before)

    def test_init_rerun_rejects_a_different_plan_path(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        shutil.copy2(package / "plan.md", package / "other-plan.md")
        before = self._package_bytes(package)

        failed = self.cli(repo, package, "package", "init", "--attempt", "initial", "--plan", "docs/implementations/20260813-example/other-plan.md", ok=False)

        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("--plan docs/implementations/20260813-example/plan.md", failed.stderr)
        self.assertEqual(self._package_bytes(package), before)

    def test_init_rerun_refuses_to_drop_a_ticket(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self._recut(package)
        (package / "tickets/02-transform.md").unlink()
        state_bytes = (package / ".impl-package/state.json").read_bytes()

        failed = self._reinit(repo, package, ok=False)

        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("TKT-02", failed.stderr)
        self.assertIn("ticket retire", failed.stderr)
        self.assertEqual((package / ".impl-package/state.json").read_bytes(), state_bytes)

    def test_init_rerun_leaves_a_frozen_attempt_unchanged(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.cli(repo, package, "gate", "defer", "--comparison-commit", git(repo, "rev-parse", "HEAD"), "--reason", "fixture", "--no-durable-delta-reason", "fixture")
        self._recut(package)
        state_bytes = (package / ".impl-package/state.json").read_bytes()

        failed = self._reinit(repo, package, ok=False)

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual((package / ".impl-package/state.json").read_bytes(), state_bytes)

    def test_situation_footer_covers_each_trigger_class(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        revision = git(repo, "rev-parse", "HEAD")

        ticket = self.cli_with_situation(
            repo, package, "ticket", "block", "TKT-01", "--expect", "PENDING", "--evidence", "evidence.md"
        )
        evidence = self.cli_with_situation(
            repo,
            package,
            "evidence",
            "add",
            input_text=json.dumps(self.evidence_records(revision)[3]),
        )
        recovery = self.cli_with_situation(
            repo, package, "recovery", "checkpoint", "--next", "continue with fixture", "--evidence", "evidence.md"
        )
        gate = self.cli_with_situation(
            repo, package, "gate", "blocked", "--comparison-commit", revision, "--reason", "footer fixture"
        )
        trail = self.cli_with_situation(
            repo,
            package,
            "trail",
            "append",
            input_text=json.dumps({"kind": "escape", "subject": "attempt", "deviation": "fixture", "reason": "footer"}),
        )
        validate = self.cli_with_situation(repo, package, "package", "validate")

        for result in (ticket, evidence, recovery, gate, trail, validate):
            self.assert_situation_footer(result)

    def test_situation_footer_does_not_write_digest_credential(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)

        result = self.cli_with_situation(
            repo, package, "recovery", "checkpoint", "--next", "verify after mutation", "--evidence", "evidence.md"
        )
        self.assert_situation_footer(result)
        self.assertNotIn("digest", result.stdout)
        self.assertFalse((package / "execution/initial/situation-digest.json").exists())

    def test_render_failure_does_not_change_success_or_stdout(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        stdout = StringIO()
        stderr = StringIO()

        with patch.dict(os.environ, {"IMPL_PACKAGE_NO_SITUATION": "0"}), patch.object(
            command_groups.situation, "main", side_effect=RuntimeError("render boom")
        ), redirect_stdout(stdout), redirect_stderr(stderr):
            code = command_groups.main(
                package,
                "recovery",
                ["checkpoint", "--next", "render failure path", "--evidence", "evidence.md"],
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertNotIn("[处境]", stdout.getvalue())
        self.assertEqual(json.loads(stdout.getvalue())["subject"], "attempt")

    def test_package_validate_appends_footer_on_nonzero_exit(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)
        stdout = StringIO()
        stderr = StringIO()

        with patch.dict(os.environ, {"IMPL_PACKAGE_NO_SITUATION": "0"}), patch.object(
            engine, "command_validate", side_effect=engine.StateError("validate fixture failure")
        ), redirect_stdout(stdout), redirect_stderr(stderr):
            code = command_groups.main(package, "package", ["validate"])

        self.assertEqual(code, 1)
        self.assertIn("validate fixture failure", stderr.getvalue())
        self.assertRegex(stdout.getvalue(), r"\[处境\]")

    def test_no_situation_flag_and_environment_switch_each_disable_footer(self) -> None:
        temp, repo, package = self.make_repo()
        self.addCleanup(temp.cleanup)
        self.init(repo, package)

        with patch.dict(os.environ, {"IMPL_PACKAGE_NO_SITUATION": "0"}):
            footer = self.cli(
                repo,
                package,
                "recovery",
                "checkpoint",
                "--next",
                "footer enabled",
                "--evidence",
                "evidence.md",
                subprocess=True,
            )
            flag = self.cli(
                repo,
                package,
                "--no-situation",
                "recovery",
                "checkpoint",
                "--next",
                "flag disabled",
                "--evidence",
                "evidence.md",
                subprocess=True,
            )
        with patch.dict(os.environ, {"IMPL_PACKAGE_NO_SITUATION": "1"}):
            env = self.cli(
                repo,
                package,
                "recovery",
                "checkpoint",
                "--next",
                "environment disabled",
                "--evidence",
                "evidence.md",
                subprocess=True,
            )

        self.assert_situation_footer(footer)
        for result in (flag, env):
            self.assertEqual(result.returncode, 0)
            self.assertNotIn("[处境]", result.stdout)
            self.assertIsInstance(json.loads(result.stdout), dict)


if __name__ == "__main__":
    unittest.main()
