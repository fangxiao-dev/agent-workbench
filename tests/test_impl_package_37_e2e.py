"""End-to-end 3.7 journey: check-spec, init, evidence, preflight, render and dev-loop status."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"
CLI = ROOT / "plugin-marketplace/plugins/impl-package/scripts/impl_package_state.py"
DEV_LOOP = ROOT / "skills/dev-loop/scripts/dev_loop.py"


def _run(cwd: Path, *args: str, input_text: str | None = None, ok: bool = True):
    result = subprocess.run(
        [sys.executable, *args], cwd=cwd, input=input_text, text=True,
        capture_output=True, encoding="utf-8", check=False,
    )
    if ok:
        assert result.returncode == 0, result.stderr or result.stdout
    return result


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return result.stdout.strip()


def test_impl_package_37_e2e(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    package = repo / FIXTURE.name
    shutil.copytree(FIXTURE, package)

    plan_path = package / "plan.yaml"
    plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    plan["bundleReview"]["ownerApproval"]["status"] = "approved"
    plan["bundleReview"]["ownerApproval"]["statement"] = "Owner approved the 3.7 bundle"
    plan_path.write_text(yaml.safe_dump(plan, allow_unicode=True, sort_keys=False), encoding="utf-8")
    artifacts = package / "artifacts"
    artifacts.mkdir()
    (artifacts / "suite.txt").write_text("suite output\n", encoding="utf-8")

    _git(repo, "init")
    _git(repo, "config", "user.email", "e2e37@example.com")
    _git(repo, "config", "user.name", "E2E 37")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fixture")
    revision = _git(repo, "rev-parse", "HEAD")

    def cli(*args: str, input_text: str | None = None, ok: bool = True):
        return _run(
            repo, CLI, "--package", package, "--no-situation", *args, input_text=input_text, ok=ok,
        )

    checked = cli("package", "check-spec")
    checked_body = json.loads(checked.stdout)
    assert checked_body["valid"] is True
    assert checked_body["suites"] == 6

    initialized = cli("package", "init", "--attempt", "initial", "--plan", f"{package.name}/plan.yaml")
    assert json.loads(initialized.stdout)["formatVersion"] == "3.7"

    suite = yaml.safe_load((package / "acceptance.yaml").read_text(encoding="utf-8"))["suites"][0]
    added = cli("evidence", "add", input_text=json.dumps({
        "kind": "suite",
        "suiteId": suite["id"],
        "artifact": "artifacts/suite.txt",
        "revision": revision,
        "environment": suite["environment"],
        "conclusion": "supporting",
    }, ensure_ascii=False))
    assert json.loads(added.stdout)["evidenceKey"] == f"suite:{suite['id']}"

    preflight = cli("gate", "preflight", "--json", ok=False)
    assert preflight.returncode == 1
    preflight_body = json.loads(preflight.stdout)
    assert preflight_body["ok"] is False
    assert preflight_body["gaps"], preflight.stdout

    rendered = cli("package", "render", "--view", "progress")
    assert rendered.stdout.startswith("# Attempt Progress · initial")
    assert "aci-01" in rendered.stdout

    status = _run(repo, DEV_LOOP, "status", "--package", package, "--json")
    status_body = json.loads(status.stdout)
    assert [stage["id"] for stage in status_body["pipeline"]] == [
        "intake", "tickets", "final-review", "final-verify", "gate", "closeout",
    ]
    assert status_body["tickets"]["counts"]["PENDING"] == 2
    assert status_body["next_step"]["command"]
