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
sys.path.insert(0, str(ROOT / "plugin-marketplace/plugins/impl-package/scripts"))
import situation  # noqa: E402


def _fixture_dirs() -> list[Path]:
    return sorted(path for path in FIXTURES.iterdir() if path.is_dir())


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


def _render_text(package: Path, *arguments: str) -> str:
    completed = _run_render(package, *arguments)
    assert completed.returncode == 0, (
        f"render failed\nstdout={completed.stdout}\nstderr={completed.stderr}"
    )
    return completed.stdout.rstrip("\r\n")


def test_parse_ticket_accepts_canonical_english_metadata() -> None:
    text = (
        "Ticket ID: TKT-01\n"
        "Publication Status: Approved\n"
        "Attempt ID: initial\n\n"
        "## Coverage\n\n"
        "- Journey steps: J1-S1\n"
        "- Suites: S-fixture\n"
        "- Required review: none\n\n"
        "## Blocking Dependencies\n"
        "- implementation: TKT-00\n"
    )

    parsed = situation._parse_ticket("TKT-01", "tickets/01.md", text, "initial")

    assert parsed.valid
    assert parsed.dependencies == [("implementation", "TKT-00")]
    assert not situation._parse_ticket("TKT-01", "tickets/01.md", text.replace("- Suites: S-fixture\n", ""), "initial").valid


@pytest.mark.parametrize("package", _fixture_dirs(), ids=lambda path: path.name)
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


def test_rotated_trail_uses_current_file_only() -> None:
    package = ROOT / "tests/fixtures/situations/p0-handoff-target-corrected-rotated"

    rendered = json.loads(_render_text(package, "--json"))

    assert rendered["selected"] is None
    assert rendered["sources"]["trail"]["path"] == "execution/fixture-attempt/trail.jsonl"
    assert _primary_slugs(rendered) == []


def test_wrong_subject_return_does_not_close_an_in_flight_dispatch():
    rows = [
        {"kind": "dispatch", "dispatch_id": "A", "candidate_id": "A", "subject": "ticket:TKT-01", "mode": "verify", "resource_keys": [], "outcome": "RUNNING", "returned": False},
        {"kind": "worker-return", "of": "A", "return_id": "wrong", "subject": "ticket:TKT-02", "outcome": "DONE"},
        {"kind": "worker-return", "of": "A", "return_id": "partial", "subject": "ticket:TKT-01"},
        {"kind": "result", "of": "A", "subject": "ticket:TKT-01", "transition": "ticket-state", "outcome": "SATISFIED"},
    ]
    snapshot = _coverage_context(rows).snapshot
    assert situation._dispatch_returns(snapshot) == {}
    assert [item["dispatch_id"] for item in situation._open_dispatches(snapshot)] == ["A"]


def test_inflight_identity_distinguishes_independent_review_tracks():
    snapshot = _coverage_context([]).snapshot
    running = {"dispatch_id": "review-A", "candidate_id": "review-A", "subject": "ticket:TKT-01",
               "action_id": "dispatch-delta-review", "mode": "verify", "resource_keys": [],
               "review_phase": "initial", "review_track": "Track A"}
    candidate = {**running, "candidate_id": "review-B", "review_track": "Track B"}
    assert situation._dispatch_blockers(snapshot, candidate, [], [running]) == []
    candidate["review_track"] = "Track A"
    assert any("在途" in blocker["reason"] for blocker in situation._dispatch_blockers(snapshot, candidate, [], [running]))


def test_business_actions_are_runnable_without_registration():
    rendered = json.loads(_render_text(FIXTURES / "p1-multiple-ready", "--json"))
    action = next(item for item in rendered["runnable"] if item.get("action_id") == "select-ready-ticket")
    assert "candidate_snapshot" not in rendered
    assert "declaration_status" not in action
    assert "blockers" not in action


def test_historical_registration_is_readable_but_not_projected():
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        package = Path(temporary) / "package"
        shutil.copytree(FIXTURES / "p1-multiple-ready", package)
        trail = package / "execution/fixture-attempt/trail.jsonl"
        trail.parent.mkdir(parents=True, exist_ok=True)
        with trail.open("a", encoding="utf-8") as stream:
            stream.write("\n" + json.dumps({"kind": "fact", "subject": "attempt", "seq": 100,
                "key": "dispatch.candidates", "value": {"candidates": [{"candidate_id": "old-only-work"}], "available_slots": 0}}) + "\n")
        rendered = json.loads(_render_text(package, "--json"))
        assert "candidate_snapshot" not in rendered
        assert not any(item.get("candidate_id") == "old-only-work" for group in ("runnable", "withheld") for item in rendered[group])
        assert any(item.get("action_id") == "select-ready-ticket" for item in rendered["runnable"])
        assert not any("未知 fact key" in warning for warning in rendered.get("warnings", []))


def test_pending_delta_review_survives_rotation_without_capacity_gate() -> None:
    source = FIXTURES / "p1-multiple-ready"
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        package = Path(temporary) / source.name
        shutil.copytree(source, package)
        delta = {"base": "a" * 40, "head": "b" * 40}
        archive_rows = [
            {"v": 1, "seq": 1, "subject": "ticket:TKT-01", "kind": "dispatch", "dispatch_id": "dispatch-A", "candidate_id": "A", "mode": "implement", "chosen": "implement", "resource_keys": [], "receipt": "worker-A", "worker": "worker-A", "outcome": "RUNNING", "returned": False},
            {"v": 1, "seq": 2, "subject": "ticket:TKT-01", "kind": "worker-return", "of": "dispatch-A", "return_id": "return-A", "outcome": "DONE", "code_delta": delta, "consumption_id": "consume-A"},
            {"v": 1, "seq": 3, "ts": "2026-09-08T10:00:01Z", "subject": "ticket:TKT-01", "kind": "fact", "key": "review.dispatch_pending", "value": {"return_id": "return-A", "code_delta": delta, "consumption_id": "consume-A", "reason": "capacity", "capacity": 0}},
        ]
        active_rows = [
            {"v": 1, "seq": 4, "subject": "ticket:TKT-01", "kind": "dispatch", "dispatch_id": "review-wrong", "candidate_id": "review-A", "mode": "verify", "chosen": "dispatch-delta-review", "resource_keys": [], "receipt": "reviewer-wrong", "worker": "reviewer-wrong", "outcome": "RUNNING", "returned": False, "reviews": "return-A", "code_delta": {"base": "c" * 40, "head": "d" * 40}, "consumption_id": "consume-A"},
        ]
        directory = package / "execution/fixture-attempt"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "trail.001.jsonl").write_text("\n".join(json.dumps(row) for row in archive_rows) + "\n", encoding="utf-8")
        trail = directory / "trail.jsonl"
        trail.write_text("\n".join(json.dumps(row) for row in active_rows) + "\n", encoding="utf-8")

        waiting = json.loads(_render_text(package, "--json"))
        assert any(item.get("return_id") == "return-A" for item in waiting["runnable"])

        active_rows.append({**active_rows[0], "seq": 5, "dispatch_id": "review-correct", "candidate_id": "review-correct", "code_delta": delta})
        trail.write_text("\n".join(json.dumps(row) for row in active_rows) + "\n", encoding="utf-8")
        dispatched = json.loads(_render_text(package, "--json"))
        assert not any(item.get("return_id") == "return-A" for item in dispatched["runnable"])
        assert any(item.get("dispatch_id") == "review-correct" for item in dispatched["in_flight"])


def test_cli_written_trail_rows_are_renderable() -> None:
    source = FIXTURES / "p1-no-trail"
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        package = Path(temporary) / source.name
        shutil.copytree(source, package)
        trail = package / "execution/fixture-attempt/trail.jsonl"
        trail.parent.mkdir(parents=True)
        trail.write_text(
            "\n".join(
                json.dumps(row, separators=(",", ":"))
                for row in (
                    {"v": 1, "seq": 1, "subject": "attempt", "kind": "checkpoint", "checkpoint": True},
                    {"v": 1, "seq": 2, "subject": "ticket:TKT-01", "kind": "result", "transition": "ticket-state", "from": "PENDING", "to": "SATISFIED", "outcome": "SATISFIED"},
                )
            )
            + "\n",
            encoding="utf-8",
        )

        rendered = json.loads(_render_text(package, "--json"))

        assert rendered["sources"]["trail"]["path"] == "execution/fixture-attempt/trail.jsonl"
        assert "error" not in rendered
        assert "attempt.record.trail-rotation-due" not in {row["slug"] for row in rendered["matches"]}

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


def test_human_render_collapses_undetermined() -> None:
    package = ROOT / "tests/fixtures/situations/p1-no-trail"

    full = _render_text(package)
    assert full.endswith("无法判定 3 行")
    assert "package.record.projection-drift" not in full
    assert "digest" not in full

    explained = _render_text(package, "--explain-undetermined")
    assert "无法判定 3 行: package.record.projection-drift (package)" in explained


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

def test_projection_drift_requires_structured_validation_result() -> None:
    package = ROOT / "tests/fixtures/situations/p1-no-trail"

    rendered = json.loads(
        _render_text(
            package,
            "--validation-result",
            '{"projection_drift":true}',
            "--json",
        )
    )

    assert _primary_slugs(rendered) == ["package.record.projection-drift"]
    assert rendered["when_values"]["package.validate.projection_drift"][0]["value"] is True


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


def _coverage_context(
    rows: list[dict],
    *,
    head: str | None = "current-head",
    ticket_state: str = "SATISFIED",
    diff_names: dict[str, list[str] | None] | None = None,
    state_valid: bool = True,
    gate_verdict: str | None = None,
    gate_attempt: str | None = "fixture-attempt",
    gate_text: str = "",
    attempt_id: str = "fixture-attempt",
    reports: dict[str, str] | None = None,
) -> situation.FactContext:
    diff_names = diff_names or {}
    reader = SimpleNamespace(
        package_rel=None,
        diff_names=lambda base: diff_names.get(base),
        read=lambda path: situation.FileView(path, (reports or {}).get(path)),
    )
    state = situation.StateView(
        raw={"tickets": {"TKT-01": {"state": ticket_state}}} if state_valid else None,
        valid=state_valid,
        error=None if state_valid else "state.json 无法判定",
        attempt_id=attempt_id,
        ticket_ids=["TKT-01"],
    )
    snapshot = situation.Snapshot(
        package=Path("."),
        reader=reader,
        state=state,
        tickets={},
        trail=situation._parse_trail(situation.FileView("trail.jsonl", "\n".join(json.dumps(row) for row in rows))),
        gate=situation.GateView(gate_verdict is not None, gate_verdict, None, gate_attempt, gate_text),
        findings=situation.FindingsView(False, "", []),
        intake=situation.IntakeView(False, None),
        validation_result=None,
        compaction_pressure=None,
        head=head,
    )
    return situation.FactContext(snapshot, "attempt", attempt_id)


def _terminal_dispatch(track: str, *, head: str = "current-head", recheck: bool = False) -> dict:
    return {
        "subject": "attempt",
        "kind": "dispatch",
        "review_phase": "terminal-final",
        "review_track": track,
        "review_recheck": recheck,
        "head": head,
    }


def test_terminal_coverage_is_unknown_before_near_terminal_gate() -> None:
    context = _coverage_context([], state_valid=False)

    fact = situation._when_attempt_terminal_coverage_complete(context)

    assert fact.known is False


def test_gate_terminal_is_false_when_verdict_belongs_to_a_prior_attempt() -> None:
    # E1: an old initial/defer patch's terminal `gate.md` must not be read as
    # terminal for a newer, still-active Attempt (mirrors engine.py `_lifecycle`,
    # which already checks `gate["attempt"] == attempt`).
    context = _coverage_context(
        [],
        gate_verdict="pass",
        gate_attempt="old-attempt",
        attempt_id="current-attempt",
    )

    fact = situation._when_gate_terminal(context)

    assert fact.known is True
    assert fact.value is False


def test_gate_terminal_is_true_when_verdict_belongs_to_the_current_attempt() -> None:
    context = _coverage_context(
        [],
        gate_verdict="pass",
        gate_attempt="current-attempt",
        attempt_id="current-attempt",
    )

    fact = situation._when_gate_terminal(context)

    assert fact.known is True
    assert fact.value is True


def test_gate_without_attempt_is_unknown_for_all_current_gate_facts() -> None:
    context = _coverage_context([], gate_verdict="pass", gate_attempt=None)
    context.snapshot.gate = situation._parse_gate(
        situation.FileView("gate.md", "# Gate\n- Verdict: pass\n## Durable Deltas\n- old.md\n")
    )
    assert context.snapshot.gate.error == "gate.md 缺少 Attempt"
    assert context.snapshot.gate.verdict is None
    assert situation._when_gate_terminal(context).known is False


def _terminal_summary(*, safety=False, architecture=True, old_tracks=(), tracks=None):
    results = []
    reports = {}
    if tracks is None:
        tracks = ("Track A", "Track B", "Track C") if architecture else ("Track A", "Track C")
    selected = (*tracks, *(("Track D",) if safety else ()))
    for track in selected:
        reviewed_head = "old-head" if track in old_tracks else "current-head"
        artifact = f"execution/{track}.md"
        reports[artifact] = f"verdict: PASS\nreviewed-head: {reviewed_head}\nreview-run: run-1\nreview-track: {track}\n"
        result = {"track": track, "verdict": "PASS", "reviewedHead": reviewed_head, "artifact": artifact}
        if track in old_tracks:
            result.update(reused=True, reuseEvidence="execution/reuse.md")
            reports["execution/reuse.md"] = "run-1: old-head -> current-head; inputs unchanged"
        results.append(result)
    row = {"subject": "attempt", "kind": "fact", "ts": "2026-09-05T12:00:00Z", "key": "review.terminal_summary", "value": {
        "reviewRunId": "run-1", "comparisonHead": "current-head", "safetyApplicable": safety,
        "architectureApplicable": architecture, "results": results,
    }}
    return row, reports


def test_terminal_coverage_accepts_a_b_c_results_without_safety():
    row, reports = _terminal_summary()
    assert [result["track"] for result in row["value"]["results"]] == ["Track A", "Track B", "Track C"]
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is True


def test_terminal_coverage_requires_track_b_only_when_applicable():
    row, reports = _terminal_summary(tracks=("Track A", "Track C"))
    fact = situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports))
    assert fact.value is False
    assert "Track B" in fact.reason
    row, reports = _terminal_summary(architecture=False, tracks=("Track A", "Track C"))
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is True


def test_terminal_coverage_requires_architecture_applicability_field():
    row, reports = _terminal_summary()
    del row["value"]["architectureApplicable"]
    fact = situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports))
    assert fact.value is False
    assert "architectureApplicable" in fact.reason

def test_terminal_coverage_requires_applicable_safety_result():
    row, reports = _terminal_summary(safety=True)
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is True
    row["value"]["results"].pop()
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False


def test_terminal_coverage_does_not_accept_dispatch_or_legacy_boolean():
    rows = [_terminal_dispatch(track) for track in situation.REVIEW_TRACK_VALUES]
    rows.append({"subject": "attempt", "kind": "fact", "ts": "2026-09-05T12:00:00Z", "key": "attempt.terminal_coverage_complete", "value": True})
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context(rows)).value is False


def test_terminal_coverage_accepts_c_safety_reuse_with_same_run_evidence():
    row, reports = _terminal_summary(safety=True, old_tracks=("Track B", "Track C", "Track D"))
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is True
    del reports["execution/reuse.md"]
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False


def test_terminal_coverage_rejects_old_a_and_changed_comparison_head():
    row, reports = _terminal_summary(old_tracks=("Track A",))
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False
    row, reports = _terminal_summary()
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], head="new-head", reports=reports)).value is False


def test_terminal_coverage_rejects_missing_failed_or_wrong_run_report():
    row, reports = _terminal_summary()
    report = reports["execution/Track C.md"]
    for invalid in ("", report.replace("PASS", "FAIL"), report.replace("run-1", "other-run"), report.replace("current-head", "other-head")):
        reports["execution/Track C.md"] = invalid
        assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False


def test_terminal_gate_does_not_substitute_for_review_results():
    for verdict in ("pass", "fail", "defer"):
        assert situation._when_attempt_terminal_coverage_complete(_coverage_context([], gate_verdict=verdict)).value is False


def test_terminal_coverage_requires_distinct_track_reports():
    row, reports = _terminal_summary()
    row["value"]["results"][1]["artifact"] = row["value"]["results"][0]["artifact"]
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False
    row, reports = _terminal_summary()
    reports["execution/Track C.md"] = reports["execution/Track A.md"]
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False


def test_terminal_coverage_accepts_review_home_artifacts_without_local_files():
    row, _reports = _terminal_summary()
    for result in row["value"]["results"]:
        result["artifact"] = f"review-home:repo-hash/pkg-hash/initial/{result['track']}.md"
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row])).value is True

    row["value"]["results"][0]["artifact"] = "review-home:../escape.md"
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row])).value is False

    row, _reports = _terminal_summary(old_tracks=("Track C",))
    for result in row["value"]["results"]:
        result["artifact"] = f"review-home:repo-hash/pkg-hash/initial/{result['track']}.md"
        if result["track"] == "Track C":
            result["reuseEvidence"] = "review-home:repo-hash/pkg-hash/initial/reuse.md"
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row])).value is True


def test_terminal_coverage_rejects_uncertain_duplicate_or_malformed_results():
    for value in ("UNCERTAIN", "FAIL"):
        row, reports = _terminal_summary()
        row["value"]["results"][0]["verdict"] = value
        assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False
    row, reports = _terminal_summary()
    row["value"]["results"].append(row["value"]["results"][0])
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False
    row["value"]["results"] = [{"track": []}]
    assert situation._when_attempt_terminal_coverage_complete(_coverage_context([row], reports=reports)).value is False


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


def test_hints_surface_dispatch_principles_at_decision_points() -> None:
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        package = Path(temporary) / "held"
        shutil.copytree(FIXTURES / "p1-all-edges-held", package)
        trail = package / "execution/fixture-attempt/trail.jsonl"
        trail.parent.mkdir(parents=True, exist_ok=True)
        trail.write_text(json.dumps({
            "subject": "attempt", "kind": "escape", "deviation": "fixture", "reason": "fixture",
        }) + "\n", encoding="utf-8")
        held = json.loads(_render_text(package, "--json"))
    assert situation.IMPLEMENTATION_EDGE_HINT in held["hints"]
    assert situation.IN_FLIGHT_HINT not in held["hints"]

    waiting = json.loads(_render_text(FIXTURES / "p1-worker-still-running", "--json"))
    assert waiting["in_flight"] and not waiting["runnable"]
    assert situation.IN_FLIGHT_HINT not in waiting["hints"]

    source = FIXTURES / "p1-multiple-ready"
    with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
        package = Path(temporary) / source.name
        shutil.copytree(source, package)
        trail = package / "execution/fixture-attempt/trail.jsonl"
        trail.parent.mkdir(parents=True, exist_ok=True)
        trail.write_text(json.dumps({
            "v": 1, "seq": 2, "subject": "ticket:TKT-01", "kind": "dispatch", "dispatch_id": "dispatch-A",
            "candidate_id": "A", "mode": "implement", "chosen": "implement", "resource_keys": ["worktree:A"],
            "receipt": "worker-A", "worker": "worker-A", "outcome": "RUNNING", "returned": False,
        }) + "\n", encoding="utf-8")
        running = json.loads(_render_text(package, "--json"))
        assert running["in_flight"] and running["runnable"]
        assert situation.IN_FLIGHT_HINT in running["hints"]
        human = _render_text(package)
        assert f"hint: {situation.IN_FLIGHT_HINT}" in human
