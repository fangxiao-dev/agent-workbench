"""Retrospective metrics (retro.py) and retro-home archive tests."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugin-marketplace/plugins/impl-package/scripts"
CLI = SCRIPTS / "impl_package_state.py"
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"
sys.path.insert(0, str(SCRIPTS))
import impl_package_state  # noqa: E402
from impl_package_runtime import engine, retro, usage_log  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, encoding="utf-8")
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()


def _ts(delta_seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=delta_seconds)).isoformat().replace("+00:00", "Z")


def _build_repo(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    pkg = repo / FIXTURE.name
    pkg.mkdir()
    for source in FIXTURE.rglob("*"):
        if source.is_file():
            target = pkg / source.relative_to(FIXTURE)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
    plan_path = pkg / "plan.yaml"
    plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    plan["bundleReview"]["ownerApproval"] = {"status": "approved", "statement": "Owner approved"}
    plan_path.write_text(yaml.safe_dump(plan, allow_unicode=True, sort_keys=False), encoding="utf-8")
    _git(repo, "init")
    _git(repo, "config", "user.email", "retro@example.com")
    _git(repo, "config", "user.name", "Retro Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fixture")
    revision = _git(repo, "rev-parse", "HEAD")
    engine.command_init(pkg, "initial", f"{pkg.name}/plan.yaml")
    return repo, pkg, revision


def _append_trail(pkg: Path, rows: list[dict]) -> None:
    path = pkg / "execution/initial/trail.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def _read_state(pkg: Path) -> dict:
    return json.loads((pkg / ".impl-package/state.json").read_text(encoding="utf-8"))


def _write_state(pkg: Path, state: dict) -> None:
    (pkg / ".impl-package/state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def test_retro_without_escape_reports_empty_sections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, pkg, _revision = _build_repo(tmp_path)
    monkeypatch.setenv("IMPL_PACKAGE_RETRO_HOME", str(tmp_path / "retro-home"))
    data = retro.collect(pkg)
    assert data["attempt"] == "initial"
    assert data["archivePath"] == str(tmp_path / "retro-home" / "repo" / pkg.name / "initial.json")
    assert data["overrides"]["trail"]["count"] == 0
    assert data["overrides"]["trail"]["warnings"] == []
    assert data["evidenceOverride"]["present"] is False
    assert data["deltaReviews"]["status"] == "no-data"
    text = retro.render_text(data)
    assert "## 复盘" in text
    assert "流程 override：无" in text
    assert "evidence override：无" in text
    assert "无数据" in text


def test_retro_escape_groups_warnings_and_journey_steps_after(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, pkg, _revision = _build_repo(tmp_path)
    monkeypatch.setenv("IMPL_PACKAGE_RETRO_HOME", str(tmp_path / "retro-home"))
    escape_ts = "2026-12-16T10:00:00Z"
    _append_trail(pkg, [
        {"kind": "escape", "subject": "attempt", "deviation": "evidence add: journey step order", "reason": "短", "ts": escape_ts, "seq": 90, "v": 1, "head": "x"},
        {"kind": "escape", "subject": "attempt", "deviation": "gate pass: missing suite", "reason": "短", "ts": escape_ts, "seq": 91, "v": 1, "head": "x"},
    ])
    state = _read_state(pkg)
    state["evidenceIndex"]["journey:r1:J1:S1"] = [{
        "kind": "journey-step", "runId": "r1", "journeyId": "J1", "stepId": "J1-S1",
        "recordedAt": "2026-12-16T10:05:00Z", "conclusion": "supporting",
    }]
    state["evidenceIndex"]["run-setup:r1"] = [{
        "kind": "run-setup", "runId": "r1", "recordedAt": "2026-12-16T10:06:00Z",
    }]
    _write_state(pkg, state)
    (pkg / "kickoff-state.json").write_text(json.dumps({
        "stage": "build",
        "overrides": [{"stage": "plan", "target": "build", "reason": "过短", "skipped": ["a", "b"], "ts": escape_ts}],
    }, ensure_ascii=False), encoding="utf-8")

    data = retro.collect(pkg)
    trail = data["overrides"]["trail"]
    assert trail["count"] == 2
    assert len(trail["groups"]) == 2
    assert {group["command"] for group in trail["groups"]} == {"evidence add", "gate pass"}
    warning_types = {warning["type"] for warning in trail["warnings"]}
    assert {"shortReason", "duplicateReason"} <= warning_types
    kickoff = data["overrides"]["kickoff"]
    assert kickoff["status"] == "ok" and len(kickoff["items"]) == 1
    assert kickoff["warnings"][0]["type"] == "shortReason"
    assert data["overrides"]["ledger"]["status"] == "skipped"
    evidence = data["evidenceOverride"]
    assert evidence["present"] is True and len(evidence["escapes"]) == 1
    assert evidence["journeyStepsAfter"] == 1
    text = retro.render_text(data)
    assert "⚠" in text
    assert "evidence override：1 条" in text and "journey-step 证据 1 条" in text
    assert "do-review ledger override：跳过" in text


def test_retro_ledger_override_from_review_home_artifact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, pkg, _revision = _build_repo(tmp_path)
    review_root = tmp_path / "reviews"
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(review_root))
    monkeypatch.setenv("IMPL_PACKAGE_RETRO_HOME", str(tmp_path / "retro-home"))
    ledger = review_root / "reports" / "20261216-review-abc1234.md"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("# ledger\n", encoding="utf-8")
    ledger.with_suffix(".rounds.json").write_text(json.dumps({
        "schemaVersion": 2, "rounds": [], "findings": [], "triageDone": [],
        "decisions": [
            {"at": "2026-12-16T10:00:00Z", "state": "code-open", "override": "理由太短", "reason": "理由太短"},
            {"at": "2026-12-16T10:01:00Z", "state": "code-open", "choice": "next"},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    state = _read_state(pkg)
    state["evidenceIndex"]["review:aci-01"] = [{
        "kind": "review", "ticket": "aci-01", "artifact": "review-home:reports/20261216-review-abc1234.md",
        "conclusion": "supporting",
    }]
    _write_state(pkg, state)
    data = retro.collect(pkg)
    ledger_section = data["overrides"]["ledger"]
    assert ledger_section["status"] == "ok"
    assert len(ledger_section["items"]) == 1
    assert ledger_section["items"][0]["override"] == "理由太短"
    assert ledger_section["warnings"][0]["type"] == "shortReason"


def test_retro_delta_review_over_threshold_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, pkg, base = _build_repo(tmp_path)
    monkeypatch.setenv("IMPL_PACKAGE_RETRO_HOME", str(tmp_path / "retro-home"))
    source_dir = repo / "src"
    source_dir.mkdir()
    for index in range(16):
        (source_dir / f"mod{index}.py").write_text("x = 1\n" * 30, encoding="utf-8")
    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "large runtime change")
    target = _git(repo, "rev-parse", "HEAD")
    _append_trail(pkg, [{
        "kind": "fact", "subject": "attempt", "key": "review.terminal_summary", "seq": 50, "v": 1, "head": target,
        "ts": "2026-12-16T10:00:00Z",
        "value": {
            "reviewRunId": "rr-1", "comparisonHead": base, "safetyApplicable": False,
            "architectureApplicable": False, "results": [],
            "deltaReviews": [{
                "from": base, "to": target, "artifact": "review-home:delta.md",
                "verdict": "PASS", "reason": "small fix", "judgedBy": "parent",
            }],
        },
    }])
    data = retro.collect(pkg)
    segment = data["deltaReviews"]["segments"][0]
    assert segment["files"] == 16
    assert segment["lines"] == 16 * 30
    assert segment["warn"] is True
    assert "疑似应重启终审" in segment["warning"]
    assert data["deltaReviews"]["warnings"]
    text = retro.render_text(data)
    assert "⚠ 终审 delta review" in text
    assert "疑似应重启终审" in text


def test_retro_cli_rework_counts_usage_log_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, pkg, _revision = _build_repo(tmp_path)
    monkeypatch.setenv("IMPL_PACKAGE_RETRO_HOME", str(tmp_path / "retro-home"))
    log_path = tmp_path / "usage.jsonl"
    monkeypatch.setattr(usage_log, "log_path", lambda: str(log_path))
    _append_trail(pkg, [{
        "kind": "fact", "subject": "attempt", "key": "noop", "seq": 1, "v": 1, "head": "x",
        "ts": _ts(-3600),
    }])
    rows = [
        {"ts": _ts(-1800), "command": "package check-spec", "ok": False, "error_type": "StateError", "reason": "bad spec\nsecond line"},
        {"ts": _ts(-1700), "command": "package check-spec", "ok": False, "error_type": "StateError", "reason": "bad spec"},
        {"ts": _ts(-1600), "command": "package check-spec", "ok": False, "error_type": "StateError", "reason": "other"},
        {"ts": _ts(-1500), "command": "evidence add", "ok": False, "error_type": "StateError", "reason": "missing artifact"},
        {"ts": _ts(-1400), "command": "gate pass", "ok": True, "error_type": None, "reason": None},
        {"ts": _ts(-7200), "command": "ticket satisfy", "ok": False, "error_type": "StateError", "reason": "too old"},
        {"ts": _ts(-1300), "command": "ticket satisfy", "ok": False, "error_type": "StateError", "reason": "not ready"},
    ]
    log_path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    data = retro.collect(pkg)
    cli = data["cliRework"]
    assert cli["status"] == "ok"
    assert "本机同期" in cli["scope"]
    assert cli["commands"]["package check-spec"]["failures"] == 3
    assert cli["commands"]["package check-spec"]["topReason"] == "bad spec"
    assert cli["commands"]["package check-spec"]["topReasonCount"] == 2
    assert cli["commands"]["evidence add"]["failures"] == 1
    assert cli["commands"]["gate pass"]["failures"] == 0
    assert cli["commands"]["ticket satisfy"]["failures"] == 1
    assert cli["commands"]["package validate"]["failures"] == 0
    text = retro.render_text(data)
    assert "CLI 返工（本机同期）" in text
    assert "package check-spec 3 次（最常见：bad spec）" in text


def test_gate_writes_archive_and_owner_summary_has_retro(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, pkg, revision = _build_repo(tmp_path)
    retro_home = tmp_path / "retro-home"
    monkeypatch.setenv("IMPL_PACKAGE_RETRO_HOME", str(retro_home))
    result = engine.command_gate(
        pkg, "pass", revision, "green", [], ["DD-1: fact"], None, None, override="跳过检查",
    )
    assert result["verdict"] == "pass"
    assert "## 复盘" in result["ownerSummary"]
    assert "流程 override" in result["ownerSummary"]
    assert "⚠" in result["ownerSummary"]
    archive = retro_home / "repo" / pkg.name / "initial.json"
    assert archive.is_file()
    archived = json.loads(archive.read_text(encoding="utf-8"))
    assert archived["packagePath"] == pkg.name
    assert archived["gateVerdict"] == "pass"
    assert archived["comparisonCommit"] == revision
    assert archived["writtenAt"].endswith("Z")
    assert archived["archivePath"] == str(archive)
    assert archived["attempt"] == "initial"
    assert set(archived["overrides"]) == {"trail", "kickoff", "ledger"}
    rendered = subprocess.run(
        [sys.executable, str(CLI), "--package", str(pkg), "package", "render", "--view", "gate", "--no-situation"],
        cwd=repo, text=True, capture_output=True, encoding="utf-8",
    )
    assert rendered.returncode == 0, rendered.stderr
    assert "## 复盘" in rendered.stdout


def test_retro_json_cli_and_archive_overwrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    repo, pkg, _revision = _build_repo(tmp_path)
    retro_home = tmp_path / "custom-retro"
    monkeypatch.setenv("IMPL_PACKAGE_RETRO_HOME", str(retro_home))
    code = impl_package_state.main(["--package", str(pkg), "retro", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["attempt"] == "initial"
    assert set(payload) >= {
        "attempt", "archivePath", "overrides", "deltaReviews",
        "evidenceOverride", "cliRework", "closeout",
    }
    archive = Path(payload["archivePath"])
    assert archive == retro_home / "repo" / pkg.name / "initial.json"
    assert not archive.exists()

    code = impl_package_state.main(["--package", str(pkg), "retro", "--archive", "--json"])
    assert code == 0
    archived_payload = json.loads(capsys.readouterr().out)
    assert archive.is_file()
    assert archived_payload["archivePath"] == str(archive)
    archive.write_text(json.dumps({"marker": True}), encoding="utf-8")
    code = impl_package_state.main(["--package", str(pkg), "retro", "--archive", "--json"])
    assert code == 0
    capsys.readouterr()
    overwritten = json.loads(archive.read_text(encoding="utf-8"))
    assert "marker" not in overwritten
    assert overwritten["packagePath"] == pkg.name
    assert overwritten["gateVerdict"] is None


def test_archive_write_failure_does_not_block_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    repo, pkg, revision = _build_repo(tmp_path)

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(retro, "write_archive", boom)
    result = engine.command_gate(
        pkg, "pass", revision, "green", [], ["DD-1: fact"], None, None, override="这是一条足够长的跳过理由",
    )
    assert result["verdict"] == "pass"
    captured = capsys.readouterr()
    assert "retro archive write failed" in captured.err
