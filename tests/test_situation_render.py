from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "plugin-marketplace/plugins/impl-package/scripts/situation.py"
FIXTURES = ROOT / "tests/fixtures/situations"
# 3.6 scenario fixtures were removed with the 3.6 runtime; state-missing still applies.
FIXTURE_DIRS = (FIXTURES / "p0-state-missing",)
sys.path.insert(0, str(ROOT / "plugin-marketplace/plugins/impl-package/scripts"))
import situation  # noqa: E402


def _primary_slugs(result: dict) -> list[str]:
    selected = result.get("selected")
    if selected:
        return [selected["slug"]]
    return [item["slug"] for item in result.get("parallel_matches", [])]


def _invoke_render(package: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), "render", "--package", str(package), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _run_render(package: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return _invoke_render(package, *arguments)


@pytest.mark.parametrize("package", FIXTURE_DIRS, ids=lambda path: path.name)
def test_situation_render(package: Path) -> None:
    expected = json.loads((package / "expected.json").read_text(encoding="utf-8"))
    completed = _run_render(package, "--json")
    assert completed.returncode == 0, (
        f"{package.name}: render failed\nstdout={completed.stdout}\nstderr={completed.stderr}\n"
        f"source={expected['source']}\nscenario={expected['scenario']}"
    )
    try:
        rendered = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        pytest.fail(
            f"{package.name}: render did not return JSON: {exc}\n"
            f"stdout={completed.stdout}\nstderr={completed.stderr}"
        )

    primary = _primary_slugs(rendered)
    assert set(primary) == set(expected["expected_primary"]), (
        f"{package.name}: primary mismatch; expected={expected['expected_primary']} "
        f"actual={primary}; source={expected['source']}; scenario={expected['scenario']}"
    )
    assert rendered.get("highest_match_layer") == expected["expected_layer"], (
        f"{package.name}: layer mismatch; expected={expected['expected_layer']} "
        f"actual={rendered.get('highest_match_layer')}; scenario={expected['scenario']}"
    )

    # `unmatched` 只表示“一行都没命中”。它曾经按“有没有 P0”来填，导致每个
    # P1–P5 渲染都自称未匹配，而主控恰好只读 --json。
    if primary:
        assert rendered.get("unmatched") is None, (
            f"{package.name}: unmatched was populated while {primary} matched at "
            f"{rendered.get('highest_match_layer')}; scenario={expected['scenario']}"
        )

    secondary = [item["slug"] for item in rendered.get("other_matches", [])]
    assert secondary == expected.get("expected_secondary", []), (
        f"{package.name}: secondary mismatch; expected={expected.get('expected_secondary', [])} "
        f"actual={secondary}; scenario={expected['scenario']}"
    )

    suppressed = {item["slug"] for item in rendered.get("suppressed_matches", [])}
    missing_suppressed = set(expected.get("expected_suppressed", [])) - suppressed
    assert not missing_suppressed, (
        f"{package.name}: expected suppressed rows were not exercised: {sorted(missing_suppressed)}; "
        f"actual={sorted(suppressed)}; scenario={expected['scenario']}"
    )

    visible = set(primary + secondary)
    forbidden = visible.intersection(expected.get("must_not_hit", []))
    assert not forbidden, (
        f"{package.name}: must_not_hit appeared in active render: {sorted(forbidden)}; "
        f"source={expected['source']}; scenario={expected['scenario']}"
    )

    expected_undetermined_count = expected.get("expected_undetermined_count")
    if expected_undetermined_count is not None:
        assert len(rendered.get("undetermined", [])) == expected_undetermined_count, (
            f"{package.name}: undetermined count mismatch; "
            f"expected={expected_undetermined_count} "
            f"actual={len(rendered.get('undetermined', []))}; scenario={expected['scenario']}"
        )


def test_escape_event_and_legacy_escape_decision_are_read() -> None:
    new_escape = {
        "subject": "attempt",
        "kind": "escape",
        "deviation": "attempt.record.unmatched -> manual recovery",
        "reason": "当前处境表没有覆盖该恢复窗口",
        "of": "dispatch-01",
    }
    legacy_escape = {
        "subject": "attempt",
        "kind": "decision",
        "seq": 2,
        "chosen": "escape: 先按人工判断恢复",
    }
    parsed = situation._parse_trail(
        situation.FileView(
            "execution/initial/trail.jsonl",
            "\n".join(json.dumps(row) for row in (new_escape, legacy_escape)) + "\n",
        )
    )

    assert parsed.error is None
    assert parsed.unknown_fact_keys == ()
    assert parsed.rows == [new_escape, legacy_escape]


def test_render_is_read_only_and_exposes_no_digest() -> None:
    source = FIXTURES / "p1-multiple-ready"
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        package = Path(temporary) / source.name
        shutil.copytree(source, package)
        before = sorted(path.relative_to(package).as_posix() for path in package.rglob("*"))
        completed = _invoke_render(package, "--json")
        assert completed.returncode == 0, completed.stderr
        rendered = json.loads(completed.stdout)
        assert "digest" not in rendered and "unchanged" not in rendered
        assert sorted(path.relative_to(package).as_posix() for path in package.rglob("*")) == before
        assert not list(package.rglob("situation-digest.json"))
        for retired in ("--since", "--no-write-credential"):
            assert _invoke_render(package, retired, "x").returncode != 0


def test_t9_removes_declaration_only_fact_keys() -> None:
    removed_fact_keys = {
        "attempt.handoff_or_long_task",
        "attempt.integration_carrier_available",
        "attempt.integration_evidence_available",
        "attempt.manual_verification_owner",
        "attempt.manual_verification_result_present",
        "attempt.completion_claim_pending",
        "ticket.no_longer_needed",
        "ticket.review_required",
        "ticket.review_trigger",
        "ticket.post_fix_regression_pending",
        "evidence.sources_uniquely_decide",
        "git.comparison_head_fixed",
        "trail.bookkeeper_partial_write",
        "trail.handoff_in_flight",
        "trail.handoff_recovery_needed",
        "trail.handoff_target_corrected",
        "trail.checkpoint_refresh_needed",
        "trail.judgment_unfiled",
        "finding.closure_review_pending",
        "review.canonical_summary",
        "trail.anchor_mismatch",
        "ticket.blocker_maybe_resolved",
        "trail.checkpoint_projection_race",
        "trail.envelope_valid",
        "trail.reviewer_unavailable",
    }
    removed_parsers = {
        "attempt.in_flight",
        "attempt.session_resumed",
        "trail.checkpoint_projection_race",
        "trail.decision_without_result",
        "trail.has_investigate",
        "trail.incomplete_count",
    }
    assert removed_fact_keys.isdisjoint(situation.FACT_KEYS)
    assert removed_parsers.isdisjoint(situation.WHEN_PARSERS.keys())

@pytest.mark.parametrize(
    ("first", "second", "expected_status"),
    [
        (situation.Fact(False), situation.Fact.unknown("missing"), "false"),
        (situation.Fact.unknown("missing"), situation.Fact(False), "false"),
        (situation.Fact(True), situation.Fact.unknown("missing"), "unknown"),
        (situation.Fact(True), situation.Fact(True), "true"),
    ],
)
def test_evaluate_row_uses_false_dominance_for_and_conditions(
    monkeypatch: pytest.MonkeyPatch,
    first: situation.Fact,
    second: situation.Fact,
    expected_status: str,
) -> None:
    monkeypatch.setitem(situation.WHEN_PARSERS, "test.first", lambda _context: first)
    monkeypatch.setitem(situation.WHEN_PARSERS, "test.second", lambda _context: second)

    status, values, reasons = situation._evaluate_row(
        {"when": {"test.first": True, "test.second": True}},
        SimpleNamespace(),
    )

    assert status == expected_status
    assert list(values) == ["test.first", "test.second"]
    assert bool(reasons) is (expected_status == "unknown")


@pytest.mark.parametrize(
    ("chosen", "expected_mode"),
    sorted(situation.RETIRED_ACTION_MODES.items()),
)
def test_retired_action_mode_mismatch_is_rejected_by_dispatch_admission(chosen: str, expected_mode: str) -> None:
    package = FIXTURES / "p1-multiple-ready"
    base = {
        "kind": "dispatch", "subject": "ticket:TKT-01", "dispatch_id": "d1",
        "candidate_id": "c1", "resource_keys": [], "receipt": "worker-1",
        "worker": "worker-1", "outcome": "RUNNING", "returned": False,
    }
    wrong_mode = "verify" if expected_mode == "implement" else "implement"

    blockers = situation.dispatch_admission(package, {**base, "chosen": chosen, "mode": wrong_mode})

    assert any(blocker.get("type") == "authorization" and "mode" in blocker.get("reason", "")
               for blocker in blockers)
    accepted = situation.dispatch_admission(package, {**base, "chosen": chosen, "mode": expected_mode})
    assert not any(blocker.get("type") == "authorization" and "mode" in blocker.get("reason", "")
                   for blocker in accepted)


