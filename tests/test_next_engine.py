"""Next-step engine: 5 rules, dispatch admission, terminal coverage and CLI status."""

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
CLI = SCRIPTS / "impl_package_state.py"
DEV_LOOP = ROOT / "skills/dev-loop/scripts/dev_loop.py"
HOOK = SCRIPTS.parent / "hooks" / "impl_package_hooks.py"
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"
sys.path.insert(0, str(SCRIPTS))

from impl_package_runtime import admission, gate_facts  # noqa: E402
from impl_package_runtime import engine as runtime_engine  # noqa: E402
from impl_package_runtime.next_engine import engine as next_engine  # noqa: E402
from impl_package_runtime.next_engine import rules  # noqa: E402
from impl_package_runtime.next_engine.package import PackageReader  # noqa: E402
from impl_package_runtime.next_engine.snapshot import _build_snapshot  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=False)
    assert result.returncode == 0, result.stderr or result.stdout
    return result.stdout.strip()


def _make_package(tmp_path: Path, *, tickets: dict | None = None, trail: list[dict] | None = None,
                  gate: dict | None = None, state_tickets: dict | None = None,
                  empty_surfaces: bool = False) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    package = repo / "docs" / "implementations" / FIXTURE.name
    package.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(FIXTURE, package)
    if empty_surfaces:
        package_path = package / "package.yaml"
        package_data = yaml.safe_load(package_path.read_text(encoding="utf-8"))
        for category in ("apiOperations", "persistenceModels", "crossModuleSeams", "publicReadModels"):
            package_data["assessment"]["surfaces"][category] = []
        design = package_data["assessment"]["contractDesign"]
        design["disposition"] = "not-required"
        design["reason"] = "全部精确语义已在 spec.md 完整承担"
        design["specSections"] = ["§3"]
        package_path.write_text(
            yaml.safe_dump(package_data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        (package / "contract-design.yaml").unlink()
        ticket_path = package / "tickets" / "01-dismissal-and-rows.yaml"
        ticket = yaml.safe_load(ticket_path.read_text(encoding="utf-8"))
        ticket["contractReferences"] = [
            reference for reference in ticket["contractReferences"]
            if reference["file"] != "contract-design.yaml"
        ]
        ticket_path.write_text(
            yaml.safe_dump(ticket, allow_unicode=True, sort_keys=False), encoding="utf-8")
    plan_path = package / "plan.yaml"
    plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    plan["bundleReview"]["ownerApproval"] = {"status": "approved", "statement": "Owner approved"}
    plan_path.write_text(yaml.safe_dump(plan, allow_unicode=True, sort_keys=False), encoding="utf-8")
    if tickets:
        for name, dependencies in tickets.items():
            if dependencies is None:
                continue
            path = package / "tickets" / name
            text = path.read_text(encoding="utf-8")
            assert "blockingDependencies: []" in text
            lines = "\n".join(f"  - kind: implementation\n    ticketId: {target}" for target in dependencies)
            path.write_text(text.replace("blockingDependencies: []", f"blockingDependencies:\n{lines}"), encoding="utf-8")
    _git(repo, "init")
    _git(repo, "config", "user.email", "next-engine@example.test")
    _git(repo, "config", "user.name", "next engine tests")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fixture")
    head = _git(repo, "rev-parse", "HEAD")
    runtime_engine.command_init(package, "initial", f"docs/implementations/{FIXTURE.name}/plan.yaml")
    if state_tickets is not None or gate is not None:
        state_path = package / ".impl-package" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state_tickets is not None:
            state["tickets"] = state_tickets
        if gate is not None:
            state["attemptHistory"][0]["gate"] = {
                "verdict": gate, "comparisonCommit": head, "reason": "fixture",
                "evidence": [], "durableDeltas": [], "noDurableDeltaReason": "fixture",
            }
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if trail:
        execution = package / "execution" / "initial"
        execution.mkdir(parents=True, exist_ok=True)
        (execution / "trail.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in trail), encoding="utf-8")
    return package


def _snapshot(package: Path):
    return _build_snapshot(PackageReader(package))


def _dispatch_event(**overrides) -> dict:
    event = {
        "kind": "dispatch", "subject": "ticket:aci-01", "dispatch_id": "d-new",
        "candidate_id": "c-new", "resource_keys": [], "receipt": "worker-new",
        "worker": "worker-new", "outcome": "RUNNING", "returned": False,
        "chosen": "implement", "mode": "implement",
    }
    event.update(overrides)
    return event


# -- 5 rules ---------------------------------------------------------------


def test_rule_state_missing_is_global_blocking_and_fail_closed(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    (package / ".impl-package" / "state.json").unlink()

    view = next_engine.status_view(package)

    assert [item["id"] for item in view["blocking"]] == ["state-missing"]
    reason = view["blocking"][0]["reason"]
    assert "fail-closed" in reason
    assert "package validate" in view["blocking"][0]["fix"]
    assert "package init" in view["blocking"][0]["fix"]
    assert view["next"]["id"] == "state-missing"
    assert view["next"]["command"] == view["blocking"][0]["fix"]
    assert view["alternatives"] == []
    assert next(stage for stage in view["stages"] if stage["id"] == "intake")["status"] == "attention"


def test_rule_state_missing_on_unreadable_package_path_fails_closed(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"

    view = next_engine.status_view(missing)

    assert [item["id"] for item in view["blocking"]] == ["state-missing"]
    assert view["next"]["id"] == "state-missing"
    assert any(stage["status"] == "attention" for stage in view["stages"])
    assert view["warnings"]


@pytest.mark.parametrize("verdict", ["pass", "fail", "defer"])
def test_rule_terminal_frozen_blocks_terminal_gate_attempts(tmp_path: Path, verdict: str) -> None:
    package = _make_package(tmp_path, gate=verdict)

    view = next_engine.status_view(package)

    assert [item["id"] for item in view["blocking"]] == ["terminal-frozen"]
    assert "terminal Gate" in view["blocking"][0]["reason"]
    assert "patch Attempt" in view["blocking"][0]["reason"]
    assert view["next"]["id"] == "terminal-frozen"
    assert view["next"]["command"] == rules.TERMINAL_FROZEN_FIX
    assert view["alternatives"] == []


def test_rule_terminal_frozen_ignores_non_terminal_blocked_gate(tmp_path: Path) -> None:
    package = _make_package(tmp_path, gate="blocked")

    view = next_engine.status_view(package)

    assert view["blocking"] == []


def test_rule_multiple_ready_tickets_puts_first_in_next_and_rest_in_alternatives(tmp_path: Path) -> None:
    package = _make_package(tmp_path)

    view = next_engine.status_view(package)

    assert view["next"]["id"] == "multiple-ready-tickets"
    assert view["next"]["subject"] == "ticket:aci-01"
    assert "mode=implement" in view["next"]["command"]
    assert view["next"]["skill"] == "$dispatcher"
    assert [item["subject"] for item in view["alternatives"] if item["id"] == "multiple-ready-tickets"] == ["ticket:aci-02"]
    assert rules.multiple_ready_tickets(_snapshot(package))[0]["subject"] == "ticket:aci-01"


def test_rule_multiple_ready_tickets_stays_silent_for_one_ready_ticket(tmp_path: Path) -> None:
    package = _make_package(tmp_path, tickets={"02-done-page-entry-and-seed.yaml": ["aci-01"]})

    view = next_engine.status_view(package)

    assert view["next"]["id"] != "multiple-ready-tickets"
    assert all(item["id"] != "multiple-ready-tickets" for item in view["alternatives"])


def test_rule_no_carrier_fires_for_pending_ticket_with_clear_context(tmp_path: Path) -> None:
    package = _make_package(
        tmp_path,
        state_tickets={"aci-01": {"state": "PENDING"}, "aci-02": {"state": "BLOCKED", "evidence": "spec.md"}},
        trail=[{"kind": "checkpoint", "subject": "attempt", "seq": 1}],
    )

    view = next_engine.status_view(package)

    assert view["next"]["id"] == "no-carrier"
    assert view["next"]["subject"] == "ticket:aci-01"
    assert "mode=investigate" in view["next"]["command"]
    actions = rules.no_carrier(_snapshot(package))
    assert [(item["id"], item["subject"]) for item in actions] == [("no-carrier", "ticket:aci-01")]


def test_rule_no_carrier_stays_silent_when_carrier_present_or_context_polluted(tmp_path: Path) -> None:
    present = _make_package(
        tmp_path / "present",
        state_tickets={"aci-01": {"state": "PENDING"}, "aci-02": {"state": "BLOCKED", "evidence": "spec.md"}},
        trail=[{"kind": "dispatch", "subject": "ticket:aci-01", "chosen": "dispatch-investigate",
                "dispatch_id": "d1", "candidate_id": "c1", "mode": "investigate", "resource_keys": [],
                "receipt": "r1", "outcome": "RUNNING", "returned": False, "worker": "w1"}],
    )
    assert rules.no_carrier(_snapshot(present)) == []

    polluted = _make_package(
        tmp_path / "polluted",
        state_tickets={"aci-01": {"state": "PENDING"}, "aci-02": {"state": "BLOCKED", "evidence": "spec.md"}},
        trail=[
            {"kind": "checkpoint", "subject": "attempt", "seq": 1},
            {"kind": "fact", "subject": "attempt", "key": "review.dispatch_pending",
             "value": {"return_id": "r1", "code_delta": {"base": "a" * 40, "head": "b" * 40},
                       "consumption_id": "c1", "reason": "wait"},
             "ts": "2026-12-16T00:00:00Z", "seq": 2},
        ],
    )
    assert rules.no_carrier(_snapshot(polluted)) == []


def test_rule_walking_skeleton_overdue_is_a_reminder(tmp_path: Path) -> None:
    repo_holder = tmp_path
    package = _make_package(repo_holder)
    head = _git(repo_holder / "repo", "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"]["aci-02"] = {"state": "SATISFIED", "acceptance": {"revision": head}}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    snapshot = _snapshot(package)
    reminder = rules.walking_skeleton_overdue(snapshot)
    assert reminder is not None
    assert reminder["id"] == "walking-skeleton-overdue"
    assert reminder["subject"] == "attempt"
    assert "J4-S1" in reminder["text"]
    view = next_engine.status_view(package)
    assert [item["id"] for item in view["reminders"]] == ["walking-skeleton-overdue"]
    assert [stage["id"] for stage in view["stages"]] == ["intake", "tickets", "final-review", "final-verify", "gate", "closeout"]


# -- dispatch admission hard boundaries -----------------------------------


def test_dispatch_admission_rejects_retired_action_mode_mismatches(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    for chosen, expected_mode in sorted(admission.RETIRED_ACTION_MODES.items()):
        wrong_mode = "verify" if expected_mode == "implement" else "implement"
        blockers = admission.dispatch_admission(
            package, _dispatch_event(chosen=chosen, mode=wrong_mode),
        )
        assert any(blocker.get("type") == "authorization" and "mode" in blocker.get("reason", "")
                   for blocker in blockers), (chosen, blockers)
        accepted = admission.dispatch_admission(
            package, _dispatch_event(chosen=chosen, mode=expected_mode),
        )
        assert not any(blocker.get("type") == "authorization" and "mode" in blocker.get("reason", "")
                       for blocker in accepted), (chosen, accepted)


def test_dispatch_admission_rejects_bad_subject_and_non_pending_ticket(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    subject_blockers = admission.dispatch_admission(
        package, _dispatch_event(subject="attempt", chosen="implement", mode="implement"),
    )
    assert any(blocker.get("type") == "authorization" and "owning ticket" in blocker.get("reason", "")
               for blocker in subject_blockers)
    unknown_blockers = admission.dispatch_admission(
        package, _dispatch_event(subject="ticket:missing", chosen="implement", mode="implement"),
    )
    assert any(blocker.get("type") == "authorization" for blocker in unknown_blockers)

    blocked = _make_package(
        tmp_path / "blocked",
        state_tickets={"aci-01": {"state": "BLOCKED", "evidence": "spec.md"},
                       "aci-02": {"state": "BLOCKED", "evidence": "spec.md"}},
    )
    blockers = admission.dispatch_admission(blocked, _dispatch_event())
    assert any(blocker.get("type") == "foundation" and "不是 PENDING" in blocker.get("reason", "")
               for blocker in blockers)


def test_dispatch_admission_rejects_unreleased_implementation_dependency(tmp_path: Path) -> None:
    package = _make_package(tmp_path, tickets={"02-done-page-entry-and-seed.yaml": ["aci-01"]})
    blockers = admission.dispatch_admission(
        package, _dispatch_event(subject="ticket:aci-02", chosen="implement", mode="implement"),
    )
    assert any(blocker.get("type") == "foundation"
               and blocker.get("kind") == "implementation-dependency"
               and "implementation dependency" in blocker.get("reason", "")
               for blocker in blockers)


def test_dispatch_admission_rejects_in_flight_and_duplicate_done_work(tmp_path: Path) -> None:
    running = {
        "kind": "dispatch", "subject": "ticket:aci-01", "dispatch_id": "d1",
        "candidate_id": "c1", "mode": "implement", "chosen": "implement",
        "resource_keys": ["worktree:a"], "receipt": "r1", "outcome": "RUNNING",
        "returned": False, "worker": "w1", "seq": 1,
    }
    package = _make_package(tmp_path / "running", trail=[running])
    blockers = admission.dispatch_admission(
        package, _dispatch_event(dispatch_id="d2", candidate_id="c1", resource_keys=["worktree:a"]),
    )
    assert any(blocker.get("type") == "resource" and "在途" in blocker.get("reason", "")
               for blocker in blockers)

    done_package = _make_package(tmp_path / "done", trail=[
        running,
        {"kind": "worker-return", "subject": "ticket:aci-01", "of": "d1", "return_id": "ret-1",
         "outcome": "DONE", "seq": 2},
    ])
    done_blockers = admission.dispatch_admission(
        done_package, _dispatch_event(dispatch_id="d2", candidate_id="c1", resource_keys=["worktree:a"]),
    )
    assert any(blocker.get("type") == "foundation" and "DONE" in blocker.get("reason", "")
               for blocker in done_blockers)


def test_dispatch_admission_carries_global_blocking(tmp_path: Path) -> None:
    missing = _make_package(tmp_path / "missing")
    (missing / ".impl-package" / "state.json").unlink()
    blockers = admission.dispatch_admission(missing, _dispatch_event())
    assert any(blocker.get("type") == "foundation" and "state.json" in blocker.get("reason", "")
               for blocker in blockers)

    frozen = _make_package(tmp_path / "frozen", gate="pass")
    frozen_blockers = admission.dispatch_admission(frozen, _dispatch_event())
    assert any(blocker.get("type") == "foundation" and "terminal Gate" in blocker.get("reason", "")
               for blocker in frozen_blockers)


# -- terminal coverage conditional tracks ---------------------------------


def _terminal_fact(head: str, *, safety: bool = False, architecture: bool = False,
                   results: list[dict] | None = None) -> dict:
    if results is None:
        results = [
            {"track": "Track A", "verdict": "PASS", "reviewedHead": head, "artifact": "review-home:a.md"},
            {"track": "Track C", "verdict": "PASS", "reviewedHead": head, "artifact": "review-home:c.md"},
        ]
    return {
        "kind": "fact", "subject": "attempt", "key": "review.terminal_summary", "seq": 1,
        "ts": "2026-12-16T00:00:00Z",
        "value": {"reviewRunId": "run-1", "comparisonHead": head,
                  "safetyApplicable": safety, "architectureApplicable": architecture,
                  "results": results},
    }


def _all_satisfied(head: str) -> dict:
    return {
        "aci-01": {"state": "SATISFIED", "acceptance": {"revision": head}},
        "aci-02": {"state": "SATISFIED", "acceptance": {"revision": head}},
    }


@pytest.mark.parametrize(
    ("safety", "architecture", "results", "expected_known", "expected_value", "hint"),
    [
        (False, True, [
            {"track": "Track A", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:a.md"},
            {"track": "Track C", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:c.md"},
        ], True, False, "Track B"),
        (False, True, [
            {"track": "Track A", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:a.md"},
            {"track": "Track C", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:c.md"},
            {"track": "Track B", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:b.md"},
        ], True, True, ""),
        (True, True, [
            {"track": "Track A", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:a.md"},
            {"track": "Track C", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:c.md"},
            {"track": "Track B", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:b.md"},
        ], True, False, "Track D"),
        (True, True, [
            {"track": "Track A", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:a.md"},
            {"track": "Track C", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:c.md"},
            {"track": "Track B", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:b.md"},
            {"track": "Track D", "verdict": "PASS", "reviewedHead": "HEAD", "artifact": "review-home:d.md"},
        ], True, True, ""),
    ],
)
def test_terminal_coverage_conditional_tracks(tmp_path: Path, safety: bool, architecture: bool,
                                              results: list[dict] | None, expected_known: bool,
                                              expected_value: bool | None, hint: str,
                                              request) -> None:
    package = _make_package(tmp_path)
    repo = package.parents[2]
    head = _git(repo, "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if results is not None:
        results = [{**row, "reviewedHead": head if row["reviewedHead"] == "HEAD" else row["reviewedHead"]}
                   for row in results]
    execution = package / "execution" / "initial"
    execution.mkdir(parents=True, exist_ok=True)
    (execution / "trail.jsonl").write_text(
        json.dumps(_terminal_fact(head, safety=safety, architecture=architecture, results=results)) + "\n",
        encoding="utf-8",
    )
    fact = gate_facts.terminal_coverage_fact(package)
    assert fact.known is expected_known, fact
    if expected_value is not None:
        assert fact.value is expected_value, fact
    if hint:
        assert hint in (fact.reason or ""), fact


def _write_terminal_summary(package: Path, fact_row: dict) -> None:
    execution = package / "execution" / "initial"
    execution.mkdir(parents=True, exist_ok=True)
    (execution / "trail.jsonl").write_text(json.dumps(fact_row) + "\n", encoding="utf-8")


def test_terminal_coverage_rejects_architecture_false_when_surfaces_non_empty(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    head = _git(package.parents[2], "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_terminal_summary(package, _terminal_fact(head, safety=False, architecture=False))

    fact = gate_facts.terminal_coverage_fact(package)

    assert fact.known is True
    assert fact.value is False
    assert "surfaces 非空，Track B 必须适用" in (fact.reason or "")


def test_terminal_coverage_allows_architecture_false_when_surfaces_empty(tmp_path: Path) -> None:
    package = _make_package(tmp_path, empty_surfaces=True)
    head = _git(package.parents[2], "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_terminal_summary(package, _terminal_fact(head, safety=False, architecture=False))

    fact = gate_facts.terminal_coverage_fact(package)

    assert fact.known is True
    assert fact.value is True


def test_terminal_coverage_requires_boolean_conditional_fields(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    repo = package.parents[2]
    head = _git(repo, "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    fact_row = _terminal_fact(head)
    del fact_row["value"]["architectureApplicable"]
    execution = package / "execution" / "initial"
    execution.mkdir(parents=True, exist_ok=True)
    (execution / "trail.jsonl").write_text(json.dumps(fact_row) + "\n", encoding="utf-8")

    fact = gate_facts.terminal_coverage_fact(package)

    assert fact.known is True and fact.value is False
    assert "architectureApplicable" in (fact.reason or "")


# -- CLI status and dev-loop integration ----------------------------------


def test_status_cli_matches_dev_loop_status_and_output_shape(tmp_path: Path) -> None:
    package = _make_package(tmp_path)

    direct = subprocess.run(
        [sys.executable, str(CLI), "status", "--package", str(package), "--json"],
        text=True, capture_output=True, encoding="utf-8", check=False,
    )
    assert direct.returncode == 0, direct.stderr
    payload = json.loads(direct.stdout)
    assert payload["formatVersion"] == "3.7"
    assert payload["package"] == f"docs/implementations/{FIXTURE.name}"
    for key in ("formatVersion", "package", "attempt", "head", "blocking", "stages",
                "next", "alternatives", "reminders", "tickets", "inFlight", "agents", "reviews", "warnings"):
        assert key in payload
    assert set(payload["next"]) == {"id", "subject", "command", "skill", "important", "reason"}
    assert all(set(item) == {"id", "reason", "fix"} for item in payload["blocking"])
    assert all(set(stage) >= {"id", "status", "reason"} for stage in payload["stages"])

    via_flag_order = subprocess.run(
        [sys.executable, str(CLI), "--package", str(package), "status", "--json"],
        text=True, capture_output=True, encoding="utf-8", check=False,
    )
    assert via_flag_order.returncode == 0, via_flag_order.stderr
    assert json.loads(via_flag_order.stdout)["next"] == payload["next"]

    via_dev_loop = subprocess.run(
        [sys.executable, str(DEV_LOOP), "status", "--package", str(package), "--json"],
        text=True, capture_output=True, encoding="utf-8", check=False,
    )
    assert via_dev_loop.returncode == 0, via_dev_loop.stderr
    dev_payload = json.loads(via_dev_loop.stdout)
    for key in ("formatVersion", "package", "attempt", "head", "blocking", "stages",
                "next", "alternatives", "reminders"):
        assert dev_payload[key] == payload[key], key


def test_command_footer_calls_engine_without_subprocess(tmp_path: Path) -> None:
    from impl_package_runtime import command_groups

    package = _make_package(tmp_path)
    footer = command_groups._situation_footer(package)
    assert footer is not None
    assert "[处境]" in footer
    assert "blocking:" in footer
    assert "multiple-ready-tickets" in footer


def test_status_is_read_only(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    before = sorted(path.relative_to(package).as_posix() for path in package.rglob("*"))
    next_engine.status_view(package)
    assert sorted(path.relative_to(package).as_posix() for path in package.rglob("*")) == before


def _write_corrupt_trail(package: Path) -> None:
    execution = package / "execution" / "initial"
    execution.mkdir(parents=True, exist_ok=True)
    (execution / "trail.jsonl").write_text(
        '{"kind":"checkpoint","subject":"attempt","seq":1}\n{"kind":"dispatch"\n',
        encoding="utf-8",
    )


def test_trail_append_rejects_corrupt_trail_with_file_and_line(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    _write_corrupt_trail(package)
    trail_path = package / "execution" / "initial" / "trail.jsonl"
    before = trail_path.read_text(encoding="utf-8")
    event = {
        "kind": "dispatch", "subject": "ticket:aci-01", "dispatch_id": "d-corrupt",
        "candidate_id": "c-corrupt", "resource_keys": [], "receipt": "worker-corrupt",
        "worker": "worker-corrupt", "outcome": "RUNNING", "returned": False,
        "chosen": "implement", "mode": "implement",
    }

    result = subprocess.run(
        [sys.executable, str(CLI), "--package", str(package), "--no-situation", "trail", "append"],
        input=json.dumps(event), text=True, capture_output=True, encoding="utf-8", check=False,
    )

    assert result.returncode != 0
    output = result.stderr + result.stdout
    assert "trail.jsonl" in output
    assert "第 2 行" in output
    assert "修复" in output
    assert trail_path.read_text(encoding="utf-8") == before
    blockers = admission.dispatch_admission(package, event)
    assert any(blocker.get("type") == "foundation"
               and "trail.jsonl" in blocker.get("reason", "")
               and "第 2 行" in blocker.get("reason", "")
               and "修复" in blocker.get("reason", "")
               for blocker in blockers)


def test_hook_dispatch_preflight_rejects_corrupt_trail(tmp_path: Path) -> None:
    package = _make_package(tmp_path)
    repo = package.parents[2]
    _write_corrupt_trail(package)
    activation = subprocess.run(
        [sys.executable, str(HOOK), "activate", "--package",
         package.relative_to(repo).as_posix(), "--session-id", "corrupt-trail-session"],
        cwd=repo, text=True, capture_output=True, encoding="utf-8", check=False,
    )
    assert activation.returncode == 0, activation.stderr or activation.stdout
    event = {
        "session_id": "corrupt-trail-session", "cwd": str(repo.resolve()),
        "hook_event_name": "PreToolUse", "tool_name": "Agent", "tool_use_id": "toolu-corrupt",
        "tool_input": {
            "subagent_type": "general-purpose",
            "prompt": "impl-dispatch: candidate=c-hook-corrupt subject=ticket:aci-01 mode=investigate\nRead the requirements.",
        },
        "permission_mode": "default",
    }
    result = subprocess.run(
        [sys.executable, str(HOOK), "pre-tool-use"],
        cwd=repo, input=json.dumps(event, ensure_ascii=False), text=True,
        capture_output=True, encoding="utf-8", check=False,
    )

    assert result.returncode == 0
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    reason = output["permissionDecisionReason"]
    assert "trail.jsonl" in reason
    assert "第 2 行" in reason
    assert "修复" in reason


# -- terminal coverage deltaReviews chain ---------------------------------


def _delta_review(source: str, target: str, **overrides) -> dict:
    row = {
        "from": source, "to": target, "artifact": "review-home:delta-review.md",
        "verdict": "PASS", "reason": "修复 diff 已复核", "judgedBy": "parent",
    }
    row.update(overrides)
    return row


def _delta_package(tmp_path: Path, delta_reviews, *, extra_commits: int = 0):
    package = _make_package(tmp_path, empty_surfaces=True)
    repo = package.parents[2]
    base = _git(repo, "rev-parse", "HEAD")
    commits = [base]
    (repo / "src").mkdir(exist_ok=True)
    for index in range(1 + extra_commits):
        (repo / "src" / "app.py").write_text(f"v{index}\n", encoding="utf-8")
        _git(repo, "add", "src")
        _git(repo, "commit", "-m", f"runtime fix {index}")
        commits.append(_git(repo, "rev-parse", "HEAD"))
    head = commits[-1]
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    results = [
        {"track": "Track A", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:a.md"},
        {"track": "Track C", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:c.md"},
    ]
    fact = _terminal_fact(head, results=results)
    fact["value"]["deltaReviews"] = delta_reviews
    _write_terminal_summary(package, fact)
    return package, repo, commits


def test_terminal_coverage_accepts_complete_delta_review_chain(tmp_path: Path) -> None:
    # 两个 runtime 提交：base→fix1→fix2 首尾相接，覆盖到当前 HEAD
    package = _make_package(tmp_path, empty_surfaces=True)
    repo = package.parents[2]
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "runtime fix 1")
    fix1 = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "app.py").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "runtime fix 2")
    head = _git(repo, "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    results = [
        {"track": "Track A", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:a.md"},
        {"track": "Track C", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:c.md"},
    ]
    fact = _terminal_fact(head, results=results)
    fact["value"]["deltaReviews"] = [_delta_review(base, fix1), _delta_review(fix1, head)]
    _write_terminal_summary(package, fact)

    fact = gate_facts.terminal_coverage_fact(package)

    assert fact.known is True and fact.value is True, fact


def test_terminal_coverage_rejects_broken_delta_chain(tmp_path: Path) -> None:
    package, _repo, commits = _delta_package(tmp_path, [], extra_commits=1)
    base, fix1, head = commits
    fact = _terminal_fact(head, results=[
        {"track": "Track A", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:a.md"},
        {"track": "Track C", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:c.md"},
    ])
    # 只有 base→fix1，缺 fix1→head
    fact["value"]["deltaReviews"] = [_delta_review(base, fix1)]
    _write_terminal_summary(package, fact)

    result = gate_facts.terminal_coverage_fact(package)

    assert result.known is True and result.value is False, result
    assert "deltaReviews" in (result.reason or "")


@pytest.mark.parametrize(
    ("delta_override", "needle"),
    [
        ({"verdict": "FAIL"}, "verdict"),
        ({"reason": ""}, "reason"),
        ({"judgedBy": " "}, "judgedBy"),
        ({"artifact": "../outside.md"}, "artifact"),
    ],
)
def test_terminal_coverage_rejects_invalid_delta_review(tmp_path: Path, delta_override: dict, needle: str) -> None:
    package = _make_package(tmp_path, empty_surfaces=True)
    repo = package.parents[2]
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "runtime fix")
    head = _git(repo, "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    results = [
        {"track": "Track A", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:a.md"},
        {"track": "Track C", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:c.md"},
    ]
    fact = _terminal_fact(head, results=results)
    fact["value"]["deltaReviews"] = [_delta_review(base, head, **delta_override)]
    _write_terminal_summary(package, fact)

    result = gate_facts.terminal_coverage_fact(package)

    assert result.known is True and result.value is False, result
    assert needle in (result.reason or "")


def test_terminal_coverage_rejects_delta_to_not_ancestor_of_head(tmp_path: Path) -> None:
    package = _make_package(tmp_path, empty_surfaces=True)
    repo = package.parents[2]
    base = _git(repo, "rev-parse", "HEAD")
    current_branch = _git(repo, "branch", "--show-current")
    _git(repo, "checkout", "-b", "side")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "side.py").write_text("side\n", encoding="utf-8")
    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "side commit")
    side = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", current_branch)
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "src")
    _git(repo, "commit", "-m", "runtime fix")
    head = _git(repo, "rev-parse", "HEAD")
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["tickets"] = _all_satisfied(head)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    results = [
        {"track": "Track A", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:a.md"},
        {"track": "Track C", "verdict": "PASS", "reviewedHead": base, "artifact": "review-home:c.md"},
    ]
    fact = _terminal_fact(head, results=results)
    fact["value"]["deltaReviews"] = [_delta_review(base, side)]
    _write_terminal_summary(package, fact)

    result = gate_facts.terminal_coverage_fact(package)

    assert result.known is True and result.value is False, result
    assert "deltaReviews" in (result.reason or "")


def test_owner_summary_lists_delta_reviews(tmp_path: Path) -> None:
    package = _make_package(tmp_path, empty_surfaces=True)
    execution = package / "execution" / "initial"
    execution.mkdir(parents=True, exist_ok=True)
    fact = _terminal_fact("a" * 40)
    fact["value"]["deltaReviews"] = [_delta_review("a" * 40, "b" * 40)]
    (execution / "trail.jsonl").write_text(json.dumps(fact, ensure_ascii=False) + "\n", encoding="utf-8")
    from impl_package_runtime import cmd_gate

    status = {
        "journeys": [], "suites": [], "pendingAmendments": [], "unregisteredAmendments": [],
        "releaseRequired": False, "releaseValid": False,
    }
    summary = "".join(cmd_gate._owner_summary(
        status, "b" * 40, "pass", "ok", [],
        gate_facts.terminal_delta_reviews(package, "initial"),
    ))

    assert "- 终审增量复核：" in summary
    assert "aaaaaaa→bbbbbbb" in summary
    assert "修复 diff 已复核" in summary
    assert "parent判断" in summary
