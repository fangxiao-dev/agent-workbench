from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_impl_package_journey import (  # noqa: E402
    _cli,
    _git,
    _init_v36,
    _make_package,
    _review_record,
    _satisfy,
    _state,
    _suite_record,
    _ticket,
    _template_cache,
)

_ = _template_cache  # autouse session fixture that primes the repo template cache

ROOT = Path(__file__).resolve().parents[1]
REVIEW_LEDGER = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "do-review" / "scripts" / "review_ledger.py"
REVIEW_ROUNDS = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "do-review" / "scripts" / "review_rounds.py"


def _run_script(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", env=env, check=False)


def test_review_evidence_waits_for_a_fresh_converged_group_then_satisfies(tmp_path: Path, monkeypatch) -> None:
    tickets = {
        "01.md": _ticket("TKT-01", "J1-S1", "S-resolver", required_review="terminal-final"),
        "02.md": _ticket("TKT-02", "J1-S2", "S-workflow"),
    }
    repo, package = _make_package(tmp_path, tickets=tickets, initialized=True)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "implementation.py").write_text("result = 'reviewed'\n", encoding="utf-8")
    _git(repo, "add", "implementation.py")
    _git(repo, "commit", "-m", "reviewable change")
    head = _git(repo, "rev-parse", "HEAD")
    assert _cli(repo, package, "package", "refresh-progress").returncode == 0
    assert _cli(repo, package, "evidence", "add", input_value=_suite_record(head, "S-resolver")).returncode == 0
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(tmp_path / "review-home"))

    created = json.loads(_run_script(
        REVIEW_LEDGER, "create", "--repo-root", str(repo), "--package", str(package),
        "--base", base, "--head", head, "--source",
        package.relative_to(repo).as_posix() + "/plan.md", "--slug", "t01", "--ticket", "TKT-01",
        "--timestamp", "2611291200", cwd=repo,
    ).stdout)
    ledger = created["ledgerPath"]
    report = Path(ledger).parent / "Track-A.md"
    report.write_text(
        f"verdict: PASS\nreviewed-head: {head}\nreview-run: t01\nreview-track: Track A\n", encoding="utf-8")
    common = ("--ledger", ledger)

    def round_(group: str, *extra: str) -> None:
        opened = _run_script(REVIEW_ROUNDS, "open", *common, "--group", group, "--phase", "initial",
                             "--track", "Track A", *extra, cwd=repo)
        assert opened.returncode == 0, opened.stderr
        recorded = _run_script(REVIEW_ROUNDS, "record", *common, "--track", "Track A",
                               "--report", str(report), cwd=repo)
        assert recorded.returncode == 0, recorded.stderr
        assert json.loads(recorded.stdout)["closed"]["overall"] == "PASS"

    round_("g1")
    rejected = _run_script(REVIEW_ROUNDS, "export", "--evidence", *common, cwd=repo)
    assert rejected.returncode != 0
    assert "not converged" in rejected.stderr
    assert "--succeeds g1" in rejected.stderr

    round_("g2", "--succeeds", "g1")
    exported = _run_script(REVIEW_ROUNDS, "export", "--evidence", *common, cwd=repo)
    assert exported.returncode == 0, exported.stderr
    payload = json.loads(exported.stdout)
    assert payload["state"] == "converged"
    assert [record["conclusion"] for record in payload["records"]] == ["supporting"]

    added = _cli(repo, package, "evidence", "add", input_value=payload)
    assert added.returncode == 0, added.stderr
    assert _state(package)["evidenceIndex"]["review:TKT-01"][0]["conclusion"] == "supporting"
    satisfied = _satisfy(repo, package, "TKT-01", head, environment="local")
    assert json.loads(satisfied.stdout)["state"] == "SATISFIED"


def test_review_home_evidence_survives_a_review_home_change(tmp_path: Path, monkeypatch) -> None:
    repo, package, revision = _init_v36(tmp_path)
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(tmp_path / "home-a"))
    record = {**_review_record(revision, "TKT-01"), "artifact": "review-home:repo-hash/pkg-hash/initial/review-a.md"}
    added = _cli(repo, package, "evidence", "add", input_value=record)
    assert added.returncode == 0, added.stderr
    assert _state(package)["evidenceIndex"]["review:TKT-01"][0]["artifact"] == record["artifact"]

    # State carries the review-home-relative reference, not a machine path: another root still reads.
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(tmp_path / "home-b"))
    status = _cli(repo, package, "package", "status")
    assert status.returncode == 0, status.stderr
    assert record["artifact"] in json.dumps(_state(package))
    preflight = _cli(repo, package, "gate", "preflight")
    assert preflight.returncode in (0, 1), preflight.stderr
    assert "review-home" not in preflight.stderr


def test_package_local_review_evidence_still_requires_an_existing_file(tmp_path: Path) -> None:
    repo, package, revision = _init_v36(tmp_path)
    assert _cli(repo, package, "evidence", "add", input_value=_review_record(revision, "TKT-01")).returncode == 0
    missing = {**_review_record(revision, "TKT-01"), "artifact": "artifacts/missing-review.md"}
    rejected = _cli(repo, package, "evidence", "add", input_value=missing)
    assert rejected.returncode != 0
    assert "does not exist" in rejected.stderr
    malformed = {**_review_record(revision, "TKT-01"), "artifact": "review-home:../escape.md"}
    rejected = _cli(repo, package, "evidence", "add", input_value=malformed)
    assert rejected.returncode != 0
    assert "review-home" in rejected.stderr


def test_only_review_evidence_may_use_a_review_home_artifact(tmp_path: Path) -> None:
    repo, package, revision = _init_v36(tmp_path)
    record = {**_suite_record(revision, "S-resolver"), "artifact": "review-home:repo-hash/pkg-hash/initial/suite.txt"}
    rejected = _cli(repo, package, "evidence", "add", input_value=record)
    assert rejected.returncode != 0
    assert "review-home" in rejected.stderr
    assert _state(package)["evidenceIndex"] == {}


@pytest.mark.parametrize(
    "artifact",
    [
        "review-home:C:/x.md",
        r"review-home:C:\x.md",
        "review-home://server/share/x.md",
        r"review-home:\\server\share\x.md",
        "review-home:/x.md",
        "review-home:a/C:/x.md",
    ],
)
def test_review_evidence_rejects_drive_unc_and_root_review_home_paths(tmp_path: Path, artifact: str) -> None:
    repo, package, revision = _init_v36(tmp_path)
    rejected = _cli(repo, package, "evidence", "add", input_value={**_review_record(revision, "TKT-01"), "artifact": artifact})
    assert rejected.returncode != 0
    assert "review-home" in rejected.stderr
