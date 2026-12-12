"""Closeout tooling: evidence from-walkthrough, gate freeze, test-file runtime classification, step-level impact, auto collect-qa."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_impl_package_journey import (  # noqa: E402
    _template_cache, _cli, _commit_file, _commit_path, _git, _init_v36, _journey_record, _state,
)

_ = _template_cache

STEP1_ENTRY = "税务端 Review 页点击“完成”"
STEP2_ENTRY = "企业端打开下一张同类账单"


def _walkthrough_files(repo: Path, run: str = "run-9", skip: tuple[str, ...] = ()) -> None:
    folder = repo / "output/qa" / run
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "J1-walkthrough.md").write_text("setup\n", encoding="utf-8")
    for step in ("S1", "S2"):
        if step not in skip:
            (folder / f"J1-{step}-after.png").write_bytes(b"png " + step.encode())


def _from_walkthrough(repo: Path, package: Path, rev: str, *extra: str):
    return _cli(repo, package, "evidence", "from-walkthrough", "--journey", "J1", "--run", "run-9", "--rev", rev, *extra)


def test_from_walkthrough_builds_chain_and_applies(tmp_path: Path) -> None:
    repo, package, rev = _init_v36(tmp_path)
    _walkthrough_files(repo)
    printed = _from_walkthrough(repo, package, rev, "--walker", "sonnet")
    assert printed.returncode == 0, printed.stderr
    records = json.loads(printed.stdout.splitlines()[0])["records"]
    setup, first, second = records
    assert setup["kind"] == "run-setup" and setup["artifact"] == "output/qa/run-9/J1-walkthrough.md"
    assert first["stepId"] == "J1-S1" and first["manualBy"] == "sonnet"
    assert first["artifact"] == "output/qa/run-9/J1-S1-after.png"
    # J1-S2 的承接“账单 ID”：本步 inputRef = 上一步 outputRef，且带 runId 前缀
    assert second["inputRef"] == first["outputRef"] == "run-9-账单 ID"
    assert _state(package)["evidenceIndex"] == {}  # 默认只打印
    applied = _from_walkthrough(repo, package, rev, "--apply")
    assert applied.returncode == 0, applied.stderr
    index = _state(package)["evidenceIndex"]
    assert {"run-setup:run-9", "journey:run-9:J1-S1", "journey:run-9:J1-S2"} <= set(index)


def test_from_walkthrough_reports_steps_without_screenshot_and_honours_skip(tmp_path: Path) -> None:
    repo, package, rev = _init_v36(tmp_path)
    _walkthrough_files(repo, skip=("S2",))
    missing = _from_walkthrough(repo, package, rev)
    assert missing.returncode != 0 and "J1-S2" in missing.stderr
    assert _state(package)["evidenceIndex"] == {}
    _walkthrough_files(repo)
    broken = _from_walkthrough(repo, package, rev, "--skip", "J1-S1")  # S2 承接 S1：链不能断
    assert broken.returncode != 0 and "J1-S1" in broken.stderr
    (repo / "output/qa/run-9/J1-S2-after.png").unlink()
    skipped = _from_walkthrough(repo, package, rev, "--skip", "J1-S2")
    assert skipped.returncode == 0, skipped.stderr
    assert [r["kind"] for r in json.loads(skipped.stdout.splitlines()[0])["records"]] == ["run-setup", "journey-step"]


def test_from_walkthrough_unknown_journey_and_missing_run(tmp_path: Path) -> None:
    repo, package, rev = _init_v36(tmp_path)
    assert _cli(repo, package, "evidence", "from-walkthrough", "--journey", "J9", "--run", "run-9", "--rev", rev).returncode != 0
    _walkthrough_files(repo)
    assert _cli(repo, package, "evidence", "from-walkthrough", "--journey", "J9", "--run", "run-9", "--rev", rev).returncode != 0
    assert _cli(repo, package, "evidence", "from-walkthrough", "--journey", "J1", "--run", "nope", "--rev", rev).returncode != 0


def test_evidence_add_collects_screenshots_from_a_linked_worktree(tmp_path: Path) -> None:
    repo, package, rev = _init_v36(tmp_path)
    linked = tmp_path / "linked-wt"
    _git(repo, "worktree", "add", "--detach", str(linked), "HEAD")
    shot = linked / "output/qa/run-1/J1-S1.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"fixture image")
    record = _journey_record(rev, "J1-S1", artifact="output/qa/run-1/J1-S1.png", manual_by="张三")
    added = _cli(repo, package, "evidence", "add", input_value=record)
    assert added.returncode == 0, added.stderr
    assert (repo / "output/qa/run-1/J1-S1.png").read_bytes() == b"fixture image"
    assert not (linked / "output/qa/run-1").exists()


def test_test_files_are_not_runtime_changes(tmp_path: Path) -> None:
    from situation import runtime_changed_files

    repo, package, rev = _init_v36(tmp_path)
    for name in ("app/a.spec.ts", "app/b.test.tsx", "app/c.test-support.ts", "apps/api/d.integration.spec.ts", "docs/e.md"):
        _commit_file(repo, name, "x\n")
    head = _git(repo, "rev-parse", "HEAD")
    rel = package.relative_to(repo).as_posix()
    assert runtime_changed_files(repo, rel, rev, head) == []
    _commit_file(repo, "app/types/foo.test.d.ts", "x\n")  # *.test.* 任意扩展名链
    assert runtime_changed_files(repo, rel, rev, _git(repo, "rev-parse", "HEAD")) == []
    _commit_file(repo, "app/specs/runtime.ts", "x\n")  # 目录名含 spec 但不是 *.spec.*：仍是运行时
    assert runtime_changed_files(repo, rel, rev, _git(repo, "rev-parse", "HEAD")) == ["app/specs/runtime.ts"]


def test_gate_freeze_flags_runtime_commits_after_the_frozen_head(tmp_path: Path) -> None:
    repo, package, rev = _init_v36(tmp_path)
    frozen = json.loads(_cli(repo, package, "gate", "freeze").stdout.splitlines()[0])
    assert frozen["frozen"] and frozen["head"] == rev
    _commit_file(repo, "app/x.test.ts", "t\n")  # 测试文件不算漂移
    assert json.loads(_cli(repo, package, "gate", "freeze", "--check").stdout.splitlines()[0])["warning"] is None
    head = _commit_file(repo, "app/x.ts", "v = 1\n")
    checked = json.loads(_cli(repo, package, "gate", "freeze", "--check").stdout.splitlines()[0])
    assert checked["files"] == ["app/x.ts"] and "【重要】" in checked["warning"]

    record = _journey_record(head, "J1-S1")
    refused = _cli(repo, package, "evidence", "add", input_value=record)
    assert refused.returncode != 0 and "【重要】" in refused.stderr and "--freeze-reason" in refused.stderr
    assert _state(package)["evidenceIndex"] == {}
    allowed = _cli(repo, package, "evidence", "add", "--freeze-reason", "P0 修复", input_value=record)
    assert allowed.returncode == 0, allowed.stderr
    assert json.loads(allowed.stdout.splitlines()[0])["freezeDrift"]["reason"] == "P0 修复"

    carry = ("evidence", "carry-forward", "--key", "journey:run-1:J1-S1", "--to", head, "--reason", "r", "--judged-by", "me")
    assert _cli(repo, package, *carry).returncode != 0
    assert _cli(repo, package, *carry, "--freeze-reason", "P0 修复").returncode == 0
    again = _cli(repo, package, "gate", "freeze")  # 漂移后不能静默重置基准
    assert again.returncode != 0 and "--clear" in again.stderr
    assert json.loads(_cli(repo, package, "gate", "freeze", "--clear").stdout.splitlines()[0]) == {"frozen": False, "cleared": True}
    assert json.loads(_cli(repo, package, "gate", "freeze", "--check").stdout.splitlines()[0]) == {"frozen": False}


def _spec_with_partial_covers(repo: Path, package: Path) -> str:
    spec = package / "spec.md"
    text = spec.read_text(encoding="utf-8")
    spec.write_text(text.replace(STEP1_ENTRY, f"{STEP1_ENTRY} covers: app/billing"), encoding="utf-8")
    rev = _commit_path(repo, spec, "spec covers on step 1 only")
    records = [
        _journey_record(rev, "J1-S1", entry=f"{STEP1_ENTRY} covers: app/billing"),
        _journey_record(rev, "J1-S2", entry=STEP2_ENTRY),
    ]
    assert _cli(repo, package, "evidence", "add", input_value=records).returncode == 0
    return rev


def _impact(repo: Path, package: Path, head: str) -> dict:
    result = _cli(repo, package, "evidence", "impact", "--to", head, "--json", "--judged-by", "me")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_impact_lists_undecided_steps_instead_of_failing_the_whole_journey(tmp_path: Path) -> None:
    repo, package, _ = _init_v36(tmp_path)
    _spec_with_partial_covers(repo, package)
    head = _commit_file(repo, "lib/other/a.py", "x\n")
    result = _impact(repo, package, head)
    assert [u["key"] for u in result["undecided"]] == ["journey:run-1:J1-S2"]
    assert "operationEntry" in result["undecided"][0] and result["undecided"][0]["changedFiles"] == ["lib/other/a.py"]
    assert {u["key"] for u in result["carry"]} == {"journey:run-1:J1-S1", "run-setup:run-1"}
    assert result["rerun"] == []
    assert "--select key:journey:run-1:J1-S1" in result["carryCommand"] and "J1-S2" not in result["carryCommand"]
    assert "需主控逐步判" in _cli(repo, package, "evidence", "impact", "--to", head).stdout


def test_impact_any_step_hit_reruns_the_whole_run(tmp_path: Path) -> None:
    repo, package, _ = _init_v36(tmp_path)
    _spec_with_partial_covers(repo, package)
    head = _commit_file(repo, "app/billing/page.tsx", "x\n")
    result = _impact(repo, package, head)  # Gate 只认同一 run 走通全部步骤，不做步骤级补跑
    assert [u["key"] for u in result["rerun"]] == ["run:run-1"]
    assert result["undecided"] == [] and result["carry"] == []


def test_impact_test_only_changes_keep_every_unit_current(tmp_path: Path) -> None:
    repo, package, _ = _init_v36(tmp_path)
    _spec_with_partial_covers(repo, package)
    head = _commit_file(repo, "app/billing/page.spec.tsx", "x\n")
    result = _impact(repo, package, head)
    assert result["rerun"] == [] and result["undecided"] == [] and result["carry"] == []
