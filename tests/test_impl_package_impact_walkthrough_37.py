from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugin-marketplace/plugins/impl-package/scripts"
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"
sys.path.insert(0, str(SCRIPTS))
from impl_package_runtime import impact, walkthrough  # noqa: E402
from impl_package_runtime.state_core import StateError  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
    if result.returncode:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()


def _repo_with_fixture(tmp_path: Path, *, step_covers=None, suite_overrides=None, state=None) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    package = repo / FIXTURE.name
    shutil.copytree(FIXTURE, package)
    acceptance_path = package / "acceptance.yaml"
    acceptance = yaml.safe_load(acceptance_path.read_text(encoding="utf-8"))
    for journey in acceptance["journeys"]:
        for step in journey["steps"]:
            if step_covers and step["id"] in step_covers:
                step["covers"] = list(step_covers[step["id"]])
    for suite in acceptance["suites"]:
        if suite_overrides and suite["id"] in suite_overrides:
            suite.update(suite_overrides[suite["id"]])
    acceptance_path.write_text(
        yaml.safe_dump(acceptance, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    artifacts = package / "artifacts"
    artifacts.mkdir()
    (artifacts / "manual.png").write_bytes(b"png fixture")
    (artifacts / "suite.md").write_text("suite output\n", encoding="utf-8")
    (artifacts / "setup.md").write_text("setup output\n", encoding="utf-8")
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    rev = _git(repo, "rev-parse", "HEAD")
    if state is None:
        state = {
            "formatVersion": "3.7",
            "attempt": {"id": "initial", "plan": f"{package.name}/plan.yaml"},
            "attemptHistory": [
                {
                    "id": "initial",
                    "plan": f"{package.name}/plan.yaml",
                    "gate": None,
                    "executionRecord": "execution/initial/execution-record.jsonl",
                }
            ],
            "tickets": {"aci-01": {"state": "PENDING"}, "aci-02": {"state": "PENDING"}},
            "evidenceIndex": {},
            "activeCheckpoints": {},
            "acceptance": {
                "contractBaseline": {
                    "head": rev,
                    "files": {
                        name: _git(repo, "rev-parse", f"{rev}:{package.name}/{name}")
                        for name in ("spec.md", "package.yaml", "acceptance.yaml", "contract-design.yaml", "decision.md")
                    },
                },
                "amendments": [],
            },
        }
    state_path = package / ".impl-package" / "state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return repo, package, rev


def _suite_record(rev: str, suite: dict) -> dict:
    return {
        "kind": "suite",
        "suiteId": suite["id"],
        "artifact": "artifacts/suite.md",
        "revision": rev,
        "environment": suite["environment"],
        "conclusion": "supporting",
    }


def _journey_records(rev: str, journey: dict, step_id: str) -> list[dict]:
    step = next(item for item in journey["steps"] if item["id"] == step_id)
    return [
        {
            "kind": "run-setup",
            "runId": "run-1",
            "artifact": "artifacts/setup.md",
            "revision": rev,
            "environment": "local-test",
            "conclusion": "supporting",
        },
        {
            "kind": "journey-step",
            "runId": "run-1",
            "journeyId": journey["id"],
            "stepId": step["id"],
            "actor": step["role"],
            "entry": step["operationEntry"],
            "surface": "page",
            "artifact": "artifacts/manual.png",
            "revision": rev,
            "environment": "local-test",
            "conclusion": "supporting",
            "manualBy": "walker",
        },
    ]


def _write_evidence_state(repo, package, rev, *, suite_ids=(), step_id=None) -> dict:
    accepted = yaml.safe_load((package / "acceptance.yaml").read_text(encoding="utf-8"))
    suites = {suite["id"]: suite for suite in accepted["suites"]}
    journey = accepted["journeys"][0]
    index: dict[str, list[dict]] = {}
    for suite_id in suite_ids:
        index[f"suite:{suite_id}"] = [_suite_record(rev, suites[suite_id])]
    if step_id is not None:
        for record in _journey_records(rev, journey, step_id):
            if record["kind"] == "run-setup":
                index["run-setup:run-1"] = [record]
            else:
                index[f"journey:run-1:{record['stepId']}"] = [record]
    state = json.loads((package / ".impl-package/state.json").read_text(encoding="utf-8"))
    state["evidenceIndex"] = index
    (package / ".impl-package/state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def _commit_file(repo: Path, relative: str, content: str) -> str:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    _git(repo, "add", relative)
    _git(repo, "commit", "-m", f"change {relative}")
    return _git(repo, "rev-parse", "HEAD")


# ---------------------------------------------------------------------------
# impact


def test_impact_cover_paths_come_from_structured_covers_only() -> None:
    assert impact.suite_cover_paths({"covers": ["lib/x/", "app/y"], "entry": "pnpm vitest --spec tests/a/x.ts"}) == ["lib/x", "app/y"]
    assert impact.suite_cover_paths({"covers": [], "entry": "pnpm vitest --spec tests/a/x.test.ts"}) == ["tests/a"]
    assert impact.suite_cover_paths({"covers": [], "entry": "pnpm vitest --spec=./tests/a/x.ts --spec tests/b/y.ts"}) == ["tests/a", "tests/b"]
    assert impact.suite_cover_paths({"covers": [], "entry": "pnpm test resolver"}) is None
    assert impact.step_cover_tokens({"covers": ["app/billing"]}) == ["app/billing"]
    # 3.6 文本 token 猜测已删除：没有 covers[] 就返回 None（保守视为受影响）
    assert impact.step_cover_tokens(
        {"covers": [], "operationEntry": "/employees/new", "observationSurface": "app/employees/page.tsx", "expected": "", "control": ""}
    ) is None


def test_impact_splits_rerun_and_carry_from_acceptance_model(tmp_path: Path) -> None:
    repo, package, rev = _repo_with_fixture(
        tmp_path,
        step_covers={"J1-S1": ["apps/api/src/action-center"]},
        suite_overrides={"S-dismiss-unit": {"covers": ["lib/workflow"]}, "S-source-unit": {"covers": ["apps/api/src/action-center"]}},
    )
    _write_evidence_state(repo, package, rev, suite_ids=("S-dismiss-unit", "S-source-unit"), step_id="J1-S1")
    head = _commit_file(repo, "lib/workflow/engine.py", "x = 1\n")
    before = (package / ".impl-package/state.json").read_bytes()
    result = impact.evidence_impact(package, head, "me")
    assert [unit["key"] for unit in result["rerun"]] == ["suite:S-dismiss-unit"]
    assert {unit["key"] for unit in result["carry"]} == {"suite:S-source-unit", "run:run-1"}
    assert result["rerun"][0]["command"] == "新增 apps/api/src/action-center/action-item-dismissal.service.spec.ts（幂等、状态与有效期分支）"
    assert f"--to {head}" in result["carryCommand"] and "--select key:suite:S-source-unit" in result["carryCommand"]
    assert (package / ".impl-package/state.json").read_bytes() == before  # read-only


def test_impact_journey_step_hit_reruns_whole_run(tmp_path: Path) -> None:
    repo, package, rev = _repo_with_fixture(
        tmp_path,
        step_covers={"J1-S1": ["apps/api/src/action-center"]},
        suite_overrides={"S-dismiss-unit": {"covers": ["lib/workflow"]}, "S-source-unit": {"covers": ["apps/api/src/action-center"]}},
    )
    _write_evidence_state(repo, package, rev, suite_ids=("S-dismiss-unit", "S-source-unit"), step_id="J1-S1")
    head = _commit_file(repo, "apps/api/src/action-center/foo.ts", "x\n")
    result = impact.evidence_impact(package, head)
    assert {unit["key"] for unit in result["rerun"]} == {"suite:S-source-unit", "run:run-1"}
    assert [unit["key"] for unit in result["carry"]] == ["suite:S-dismiss-unit"]


def test_impact_step_without_covers_is_undecided_not_clean(tmp_path: Path) -> None:
    repo, package, rev = _repo_with_fixture(tmp_path)
    _write_evidence_state(repo, package, rev, step_id="J1-S1")
    head = _commit_file(repo, "lib/workflow/engine.py", "x\n")
    result = impact.evidence_impact(package, head)
    assert result["rerun"] == [] and result["carry"] == []
    undecided = {unit["key"]: unit for unit in result["undecided"]}
    assert "journey:run-1:J1-S1" in undecided
    assert "acceptance.yaml" in undecided["journey:run-1:J1-S1"]["reason"]
    assert "covers[]" in undecided["journey:run-1:J1-S1"]["reason"]


def test_impact_underivable_suite_stays_conservative_even_with_text_covers(tmp_path: Path) -> None:
    repo, package, rev = _repo_with_fixture(
        tmp_path,
        suite_overrides={"S-dismiss-unit": {"covers": [], "entry": "pnpm test resolver # covers: lib/workflow"}},
    )
    _write_evidence_state(repo, package, rev, suite_ids=("S-dismiss-unit",))
    head = _commit_file(repo, "lib/workflow/engine.py", "x\n")
    result = impact.evidence_impact(package, head)
    assert [unit["key"] for unit in result["rerun"]] == ["suite:S-dismiss-unit"]
    assert result["rerun"][0]["covers"] == []
    assert result["carry"] == []


# ---------------------------------------------------------------------------
# from-walkthrough


def _walkthrough_files(repo: Path, run: str = "run-1", skip: tuple[str, ...] = ()) -> None:
    folder = repo / "output/qa" / run
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "J1-walkthrough.md").write_text("setup\n", encoding="utf-8")
    for number in range(1, 7):
        if f"S{number}" not in skip:
            (folder / f"J1-S{number}-after.png").write_bytes(f"png S{number}".encode())


def test_walkthrough_builds_records_from_acceptance_model(tmp_path: Path) -> None:
    repo, package, rev = _repo_with_fixture(tmp_path)
    _walkthrough_files(repo)
    records = walkthrough.build_records(package, "J1", "run-1", rev, "walker", "local-test", set())
    assert records[0]["kind"] == "run-setup"
    assert records[0]["artifact"] == "output/qa/run-1/J1-walkthrough.md"
    steps = records[1:]
    assert [record["stepId"] for record in steps] == [f"J1-S{number}" for number in range(1, 7)]
    first, second = steps[0], steps[1]
    assert first["actor"] == "店长 A" and first["entry"] == "/workspace/todos"
    assert first["surface"] == "page" and first["manualBy"] == "walker"
    assert second["inputRef"] == first["outputRef"] == "run-1-待办 ID"
    assert steps[2]["inputRef"] == second["outputRef"] == "run-1-待办 ID"


def test_walkthrough_unknown_journey_and_broken_handoff(tmp_path: Path) -> None:
    repo, package, rev = _repo_with_fixture(tmp_path)
    _walkthrough_files(repo)
    with pytest.raises(StateError, match="acceptance.yaml has: J1"):
        walkthrough.build_records(package, "J9", "run-1", rev, "walker", "local-test", set())
    with pytest.raises(StateError, match="承接链不能断开"):
        walkthrough.build_records(package, "J1", "run-1", rev, "walker", "local-test", {"J1-S2"})
