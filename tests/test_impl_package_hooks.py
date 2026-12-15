from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "plugin-marketplace/plugins/impl-package/hooks/impl_package_hooks.py"
HOOK_CONFIG = ROOT / "plugin-marketplace/plugins/impl-package/hooks/codex-hooks.json"
CODEX_MANIFEST = ROOT / "plugin-marketplace/plugins/impl-package/.codex-plugin/plugin.json"
FIXTURE = ROOT / "tests/fixtures/situations/p1-no-trail"
PACKAGE_REL = Path("docs/implementations/hook-package")


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return result.stdout.strip()


def make_repo(root: Path, name: str = "repo", *, initialized: bool = False) -> tuple[Path, Path]:
    repo = root / name
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.email", "hooks@example.test")
    git(repo, "config", "user.name", "Hook tests")
    package = repo / (Path("docs/implementations/20261028-hook-package") if initialized else PACKAGE_REL)
    fixture = ROOT / "tests/fixtures/impl-package-journey" if initialized else FIXTURE
    shutil.copytree(fixture, package)
    if initialized:
        (package.parent / "retired.json").write_text('{"packages": []}\n', encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "hook fixture")
    if initialized:
        cli = HOOK.parents[1] / "scripts/impl_package_state.py"
        result = subprocess.run(
            [sys.executable, str(cli), "--package", str(package), "package", "init", "--attempt", "initial",
             "--plan", (package.relative_to(repo) / "plan.md").as_posix()],
            cwd=repo, capture_output=True, text=True, encoding="utf-8",
        )
        assert result.returncode == 0, result.stderr
    return repo, package


def run_hook(
    repo: Path,
    command: str,
    *arguments: str,
    payload: object | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    child_env = os.environ.copy()
    if env:
        child_env.update(env)
    return subprocess.run(
        [sys.executable, str(HOOK), command, *arguments],
        cwd=repo,
        input=None if payload is None else json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env,
        check=False,
    )


def session_event(repo: Path, session_id: str, source: str = "startup", *, cwd: Path | None = None) -> dict[str, object]:
    return {
        "session_id": session_id,
        "transcript_path": None,
        "cwd": str((cwd or repo).resolve()),
        "hook_event_name": "SessionStart",
        "source": source,
        "permission_mode": "default",
    }


def pre_tool_event(repo: Path, command: str, *, tool_name: str = "apply_patch") -> dict[str, object]:
    return {
        "session_id": "hook-test-session",
        "cwd": str(repo.resolve()),
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_use_id": "tool-1",
        "tool_input": {"command": command},
        "permission_mode": "default",
    }


def binding_path(repo: Path, session_id: str) -> Path:
    value = Path(git(repo, "rev-parse", "--git-path", f"codex/impl-package-hooks/{session_id}.json"))
    return (value if value.is_absolute() else repo / value).resolve()


def activate(repo: Path, package: Path, session_id: str = "hook-session") -> subprocess.CompletedProcess[str]:
    return run_hook(
        repo,
        "activate",
        "--package",
        package.relative_to(repo).as_posix(),
        "--session-id",
        session_id,
    )


def assert_json_success(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    assert result.returncode == 0, result.stderr or result.stdout
    assert result.stderr == ""
    parsed = json.loads(result.stdout)
    assert isinstance(parsed, dict)
    return parsed


def session_start(repo: Path, session_id: str, source: str = "startup", *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return run_hook(
        repo,
        "session-start",
        payload=session_event(repo, session_id, source, cwd=cwd),
    )


def capsule_text(result: subprocess.CompletedProcess[str]) -> str:
    output = assert_json_success(result)
    hook_output = output.get("hookSpecificOutput")
    assert isinstance(hook_output, dict)
    assert hook_output.get("hookEventName") == "SessionStart"
    context = hook_output.get("additionalContext")
    assert isinstance(context, str)
    assert "Impl-Package Resume Capsule v1" in context
    return context


def apply_patch(path: str, header: str = "Update File") -> str:
    return f"*** Begin Patch\n*** {header}: {path}\n@@\n+content\n*** End Patch\n"


def agent_event(repo: Path, prompt: str, *, session_id: str = "dispatch-session") -> dict[str, object]:
    return {
        **pre_tool_event(repo, "", tool_name="Agent"),
        "session_id": session_id,
        "tool_input": {"prompt": prompt, "subagent_type": "general-purpose"},
    }


def dispatch_intent(repo: Path, **updates: object) -> tuple[Path, Path, str]:
    intent = {
        "kind": "dispatch", "subject": "attempt", "worker": "researcher", "resource_keys": [],
        "dispatch_id": "d-hook-1", "candidate_id": "c-hook-1", "mode": "investigate", "chosen": "hook-research",
        **updates,
    }
    intent_path = repo / "dispatch-intent.json"
    intent_path.write_text(json.dumps(intent), encoding="utf-8")
    prompt_path = repo / "dispatch-prompt.md"
    text = "Read the approved requirements. Return a read-only summary."
    prompt_path.write_text(text, encoding="utf-8")
    return intent_path, prompt_path, text


def prepare_agent(repo: Path, intent_path: Path, prompt_path: Path) -> subprocess.CompletedProcess[str]:
    return run_hook(repo, "dispatch-prepare", "--session-id", "dispatch-session", "--intent", str(intent_path),
                    "--prompt", str(prompt_path), "--agent-type", "general-purpose")


def agent_guard(repo: Path, prompt: str, **kwargs: str) -> subprocess.CompletedProcess[str]:
    return run_hook(repo, "pre-tool-use", payload=agent_event(repo, prompt, **kwargs))


def agent_denial(result: subprocess.CompletedProcess[str]) -> str:
    output = assert_json_success(result)["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    return output["permissionDecisionReason"]


def test_bound_agent_requires_a_single_use_matching_permit_and_actual_receipt(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path, initialized=True)
    assert agent_guard(repo, "unbound agent").stdout == ""
    assert_json_success(activate(repo, package, "default"))
    assert agent_guard(repo, "legacy resume fallback is not a Claude Agent binding").stdout == ""
    assert_json_success(activate(repo, package, "dispatch-session"))
    intent, prompt, text = dispatch_intent(repo)
    assert "requires a dispatch permit" in agent_denial(agent_guard(repo, text))
    assert prepare_agent(repo, *dispatch_intent(repo, subject="ticket:missing")[:2]).returncode != 0
    intent, prompt, text = dispatch_intent(repo)
    ready = assert_json_success(prepare_agent(repo, intent, prompt))
    token = ready["permit"]
    with_prefix = f"{ready['prompt_prefix']}\n{text}"
    assert "differs" in agent_denial(agent_guard(repo, with_prefix + " Extra work."))
    assert_json_success(activate(repo, package, "other-session"))
    assert "missing or already used" in agent_denial(agent_guard(repo, with_prefix, session_id="other-session"))
    assert run_hook(repo, "dispatch-finish", "--session-id", "dispatch-session", "--permit", token,
                    "--receipt", "agent-123").returncode != 0
    assert agent_guard(repo, with_prefix).stdout == ""
    assert "already used" in agent_denial(agent_guard(repo, with_prefix))
    result = assert_json_success(run_hook(repo, "dispatch-finish", "--session-id", "dispatch-session",
                                          "--permit", token, "--receipt", "agent-123"))
    assert result["appended"] is True
    assert '"receipt":"agent-123"' in (package / result["path"]).read_text(encoding="utf-8").replace(" ", "")


def test_agent_permit_cannot_survive_head_drift_and_can_be_cancelled(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path, initialized=True)
    assert_json_success(activate(repo, package, "dispatch-session"))
    intent, prompt, text = dispatch_intent(repo)
    ready = assert_json_success(prepare_agent(repo, intent, prompt))
    git(repo, "commit", "--allow-empty", "-m", "advance head")
    assert "stale" in agent_denial(agent_guard(repo, f"{ready['prompt_prefix']}\n{text}"))
    cancelled = assert_json_success(run_hook(repo, "dispatch-finish", "--session-id", "dispatch-session",
                                             "--permit", ready["permit"], "--failed", "stale HEAD"))
    assert cancelled["status"] == "failed"
    assert prepare_agent(repo, intent, prompt).returncode == 0


def test_agent_hook_rechecks_current_ticket_even_without_head_change(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path, initialized=True)
    assert_json_success(activate(repo, package, "dispatch-session"))
    intent, prompt, text = dispatch_intent(repo, subject="ticket:TKT-02", mode="implement")
    ready = assert_json_success(prepare_agent(repo, intent, prompt))
    head = git(repo, "rev-parse", "HEAD")
    cli = HOOK.parents[1] / "scripts/impl_package_state.py"
    blocked = subprocess.run(
        [sys.executable, str(cli), "--package", str(package), "ticket", "block", "TKT-02",
         "--expect", "PENDING", "--evidence", (package.relative_to(repo) / "artifacts/evidence.md").as_posix()],
        cwd=repo, capture_output=True, text=True, encoding="utf-8",
    )
    assert blocked.returncode == 0, blocked.stderr
    assert git(repo, "rev-parse", "HEAD") == head
    denied = agent_denial(agent_guard(repo, f"{ready['prompt_prefix']}\n{text}"))
    assert "PENDING" in denied


@pytest.mark.parametrize("launched_before_gap", (False, True))
def test_agent_permit_does_not_bypass_a_new_plan_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launched_before_gap: bool,
) -> None:
    repo, package = make_repo(tmp_path, initialized=True)
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(tmp_path / "review-home"))
    git(repo, "add", ".")
    git(repo, "commit", "-m", "initialize attempt")
    assert_json_success(activate(repo, package, "dispatch-session"))
    intent, prompt, text = dispatch_intent(repo, subject="ticket:TKT-02", mode="fix")
    ready = assert_json_success(prepare_agent(repo, intent, prompt))
    with_prefix = f"{ready['prompt_prefix']}\n{text}"
    if launched_before_gap:
        assert agent_guard(repo, with_prefix).stdout == ""
    review_cli = HOOK.parents[1] / "skills/do-review/scripts/review_ledger.py"
    ledger_result = subprocess.run(
        [sys.executable, str(review_cli), "create", "--package", str(package), "--ticket", "TKT-02",
         "--base", "HEAD^", "--head", "HEAD"],
        cwd=repo, capture_output=True, text=True, encoding="utf-8",
    )
    ledger = Path(assert_json_success(ledger_result)["ledgerPath"])
    ledger.with_suffix(".rounds.json").write_text(json.dumps({
        "schemaVersion": 2, "rounds": [], "findings": [{
            "id": "F1", "group": "g1", "source": "plan-gap", "status": "open", "tickets": ["TKT-02"],
            "rootCut": {"decision": "shrink"},
        }],
    }), encoding="utf-8")
    refused = prepare_agent(repo, intent, prompt)
    assert refused.returncode != 0 and "root-cut finding F1" in refused.stderr
    plan_intent, plan_prompt, _ = dispatch_intent(
        repo, subject="ticket:TKT-02", mode="verify", dispatch_id="d-plan-review", candidate_id="c-plan-review",
        chosen="verify-revised-plan",
    )
    assert_json_success(prepare_agent(repo, plan_intent, plan_prompt))
    if launched_before_gap:
        finished = assert_json_success(run_hook(repo, "dispatch-finish", "--session-id", "dispatch-session",
                                                "--permit", ready["permit"], "--receipt", "agent-123"))
        assert finished["appended"] is True
    else:
        denied = agent_denial(agent_guard(repo, with_prefix))
        assert "root-cut finding F1" in denied


def test_codex_manifest_and_hook_config_expose_only_the_two_approved_events() -> None:
    manifest = json.loads(CODEX_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["hooks"] == "./hooks/codex-hooks.json"

    config = json.loads(HOOK_CONFIG.read_text(encoding="utf-8"))
    assert set(config["hooks"]) == {"PreToolUse", "SessionStart"}

    pre_tool = config["hooks"]["PreToolUse"][0]
    assert pre_tool["matcher"] == "^apply_patch$"
    pre_command = pre_tool["hooks"][0]
    assert pre_command["type"] == "command"
    assert "impl_package_hooks.py" in pre_command["command"]
    assert pre_command["command"].endswith('" pre-tool-use')
    assert "os.environ['PLUGIN_ROOT']" in pre_command["commandWindows"]
    assert pre_command["commandWindows"].endswith(' pre-tool-use')
    assert pre_command["timeout"] == 5

    session = config["hooks"]["SessionStart"][0]
    assert session["matcher"] == "^(startup|resume|compact)$"
    session_command = session["hooks"][0]
    assert "impl_package_hooks.py" in session_command["command"]
    assert session_command["command"].endswith('" session-start')
    assert "os.environ['PLUGIN_ROOT']" in session_command["commandWindows"]
    assert session_command["commandWindows"].endswith(' session-start')
    assert session_command["timeout"] == 10
    assert session_command["additionalContextLimit"] == 1200


def test_activate_writes_minimal_git_metadata_binding_and_deactivate_removes_it(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    session_id = "activate-session"

    activated = assert_json_success(activate(repo, package, session_id))
    assert activated == {
        "status": "activated",
        "session_id": session_id,
        "package": PACKAGE_REL.as_posix(),
    }

    path = binding_path(repo, session_id)
    assert path.is_file()
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "version": 1,
        "session_id": session_id,
        "repo_root": str(repo.resolve()),
        "package": PACKAGE_REL.as_posix(),
    }

    deactivated = assert_json_success(run_hook(repo, "deactivate", "--session-id", session_id))
    assert deactivated == {"status": "deactivated", "session_id": session_id}
    assert not path.exists()


def test_activate_accepts_codex_session_environment_and_isolates_sessions_and_worktrees(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    session_a = "same-session"
    session_b = "other-session"

    assert_json_success(
        run_hook(
            repo,
            "activate",
            "--package",
            PACKAGE_REL.as_posix(),
            env={"CODEX_SESSION_ID": session_a},
        )
    )
    assert_json_success(activate(repo, package, session_b))
    assert binding_path(repo, session_a).is_file()
    assert binding_path(repo, session_b).is_file()

    worktree = tmp_path / "worktree"
    git(repo, "worktree", "add", "--detach", str(worktree))
    worktree_package = worktree / PACKAGE_REL
    assert_json_success(activate(worktree, worktree_package, session_a))

    worktree_binding = binding_path(worktree, session_a)
    assert worktree_binding != binding_path(repo, session_a)
    assert json.loads(worktree_binding.read_text(encoding="utf-8"))["repo_root"] == str(worktree.resolve())
    assert json.loads(binding_path(repo, session_a).read_text(encoding="utf-8"))["repo_root"] == str(repo.resolve())

    # A binding from another session must not leak into a SessionStart event in
    # the linked worktree.
    assert session_start(repo, session_a).stdout
    assert session_start(worktree, session_b, cwd=worktree).stdout == ""


def test_activate_rejects_outside_missing_state_and_fixture_packages(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)

    outside = tmp_path / "outside"
    (outside / ".impl-package").mkdir(parents=True)
    (outside / ".impl-package" / "state.json").write_text("{}", encoding="utf-8")
    outside_result = run_hook(
        repo,
        "activate",
        "--package",
        str(outside),
        "--session-id",
        "outside-session",
    )
    assert outside_result.returncode != 0
    assert "inside the current Git worktree" in outside_result.stderr

    missing = repo / "docs/implementations/missing-package"
    missing.mkdir(parents=True)
    missing_result = run_hook(
        repo,
        "activate",
        "--package",
        missing.relative_to(repo).as_posix(),
        "--session-id",
        "missing-session",
    )
    assert missing_result.returncode != 0
    assert "missing .impl-package/state.json" in missing_result.stderr

    fixture = repo / "tests/fixtures/live-package"
    shutil.copytree(package, fixture)
    fixture_result = run_hook(
        repo,
        "activate",
        "--package",
        fixture.relative_to(repo).as_posix(),
        "--session-id",
        "fixture-session",
    )
    assert fixture_result.returncode != 0
    assert "fixtures" in fixture_result.stderr


def test_session_start_without_binding_or_with_mismatched_session_is_silent(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert session_start(repo, "unbound-session").returncode == 0
    assert session_start(repo, "unbound-session").stdout == ""
    assert session_start(repo, "unbound-session").stderr == ""

    assert_json_success(activate(repo, package, "bound-session"))
    mismatched = session_start(repo, "different-session")
    assert mismatched.returncode == 0
    assert mismatched.stdout == ""
    assert mismatched.stderr == ""

    # The explicit hook also remains silent for SessionStart sources outside the
    # supported set.
    assert session_start(repo, "bound-session", "unknown").stdout == ""


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact"])
def test_session_start_injects_read_only_resume_capsule_for_each_supported_source(tmp_path: Path, source: str) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package))
    credential = package / "execution" / "fixture-attempt" / "situation-digest.json"
    assert not credential.exists()

    context = capsule_text(session_start(repo, "hook-session", source))
    assert f"package: {PACKAGE_REL.as_posix()}" in context
    assert "attempt: fixture-attempt" in context
    assert re.search(r"head: [0-9a-f]{40}", context)
    assert "state-valid: true" in context
    assert "gate-verdict: blocked" in context
    assert "digest" not in context
    assert all(f"{key}:" in context for key in ("blocking", "runnable", "withheld", "in_flight"))
    assert re.search(r"warnings: \d+", context)
    assert re.search(r"undetermined: \d+", context)
    assert "not Evidence, Acceptance, Gate, or closure" in context
    assert "no-write-credential" not in context
    assert not credential.exists()


def test_capsule_preserves_all_candidates_and_legacy_fallback() -> None:
    import runpy

    capsule = runpy.run_path(str(HOOK))["_resume_capsule"]
    rendered = {
        "selected": {"slug": "legacy.cursor", "action_ids": ["old-wait"]},
        "blocking": [],
        "runnable": [{"candidate_id": "A", "protocol": "run A"},
                     {"candidate_id": "B", "protocol": "run B"}],
        "withheld": [{"candidate_id": "C", "type": "foundation", "reason": "contract pending"}],
        "in_flight": [{"dispatch_id": "D", "resource_keys": ["db:test"]}],
    }
    text = capsule({"package": "fixture"}, rendered)
    assert all(value in text for value in ("run A", "run B", "contract pending", "db:test"))
    assert "old-wait" not in text
    assert "candidate-snapshot" not in text
    legacy = capsule({"package": "fixture"}, {"selected": rendered["selected"]})
    assert "selected: legacy.cursor" in legacy


def test_large_capsule_requires_full_projection_before_decisions():
    import runpy

    hook = runpy.run_path(str(HOOK))
    rendered = {"blocking": [], "runnable": [
        {"candidate_id": f"candidate-{index}", "subject": "ticket:T", "protocol": "inspect this candidate and its current resource declarations"}
        for index in range(30)
    ], "withheld": [{"return_id": "last-code-return", "reason": "review slot unavailable"}], "in_flight": []}
    text = hook["_resume_capsule"]({"package": "docs/implementations/example"}, rendered)
    assert len(text.encode("utf-8")) <= hook["CAPSULE_CONTEXT_BUDGET"] <= 1200
    assert "projection-complete: false" in text
    assert "runnable: 30 (summary only)" in text
    assert "withheld: 1 (summary only)" in text
    assert "FULL projection before decisions or writes" in text
    assert "render --package <package-above> --json" in text
    assert "no-write-credential" not in text


@pytest.mark.parametrize("gate_attempt", [None, "old-attempt"])
def test_session_start_does_not_publish_an_unowned_gate_verdict(tmp_path: Path, gate_attempt: str | None) -> None:
    repo, package = make_repo(tmp_path)
    attempt_line = f"- Attempt: {gate_attempt}\n" if gate_attempt else ""
    (package / "gate.md").write_text(
        f"# Gate\n{attempt_line}- Verdict: defer\n- Comparison commit: {git(repo, 'rev-parse', 'HEAD')}\n",
        encoding="utf-8",
    )
    assert_json_success(activate(repo, package, "unowned-gate"))
    context = capsule_text(session_start(repo, "unowned-gate"))
    assert "gate-verdict: none" in context
    assert "gate-verdict: defer" not in context


def test_session_start_reports_render_failure_as_warning_without_blocking_the_session(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package))
    (package / "situations.yaml").write_text("unknown: true\n", encoding="utf-8")

    result = session_start(repo, "hook-session")
    output = assert_json_success(result)
    assert set(output) == {"systemMessage"}
    assert output["systemMessage"].startswith("Impl-Package Hook warning:")
    assert "situations.yaml" in output["systemMessage"]


@pytest.mark.parametrize("header", ["Add File", "Update File", "Delete File"])
@pytest.mark.parametrize("separator", ["/", "\\"])
def test_pre_tool_use_denies_apply_patch_state_add_update_delete_for_live_packages(
    tmp_path: Path,
    header: str,
    separator: str,
) -> None:
    repo, _ = make_repo(tmp_path)
    relative = separator.join(PACKAGE_REL.parts + (".impl-package", "state.json"))
    result = run_hook(repo, "pre-tool-use", payload=pre_tool_event(repo, apply_patch(relative, header)))

    output = assert_json_success(result)
    hook_output = output["hookSpecificOutput"]
    assert isinstance(hook_output, dict)
    assert hook_output["hookEventName"] == "PreToolUse"
    assert hook_output["permissionDecision"] == "deny"
    assert "impl_package_state.py" in hook_output["permissionDecisionReason"]
    assert relative.replace("\\", "/") in hook_output["permissionDecisionReason"]


def test_pre_tool_use_denies_apply_patch_move_to_live_state(tmp_path: Path) -> None:
    repo, _ = make_repo(tmp_path)
    target = PACKAGE_REL.as_posix() + "/.impl-package/state.json"
    command = (
        "*** Begin Patch\n"
        "*** Update File: docs/implementations/hook-package/state-backup.json\n"
        "*** Move to: " + target + "\n"
        "@@\n"
        "+content\n"
        "*** End Patch\n"
    )
    result = run_hook(repo, "pre-tool-use", payload=pre_tool_event(repo, command))
    output = assert_json_success(result)
    hook_output = output["hookSpecificOutput"]
    assert isinstance(hook_output, dict)
    assert hook_output["permissionDecision"] == "deny"
    assert target in hook_output["permissionDecisionReason"]


def test_pre_tool_use_allows_unrelated_body_mentions_fixture_state_and_other_tools(tmp_path: Path) -> None:
    repo, _ = make_repo(tmp_path)
    cases = [
        apply_patch("README.md") + "\n# docs mention .impl-package/state.json\n",
        apply_patch("tests/fixtures/situations/example/.impl-package/state.json", "Update File"),
        apply_patch("docs/implementations/hook-package/.impl-package/progress.md", "Update File"),
    ]
    for command in cases:
        result = run_hook(repo, "pre-tool-use", payload=pre_tool_event(repo, command))
        assert result.returncode == 0
        assert result.stdout == ""
        assert result.stderr == ""

    other_tool = run_hook(
        repo,
        "pre-tool-use",
        payload=pre_tool_event(repo, apply_patch(PACKAGE_REL.as_posix() + "/.impl-package/state.json"), tool_name="Bash"),
    )
    assert other_tool.returncode == 0
    assert other_tool.stdout == ""


@pytest.mark.parametrize(
    "payload",
    [
        "not-json",
        {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_input": {}},
        {"hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_input": {"command": 42}},
    ],
)
def test_pre_tool_use_malformed_events_fail_open_with_optional_warning(tmp_path: Path, payload: object) -> None:
    repo, _ = make_repo(tmp_path)
    if isinstance(payload, str):
        result = subprocess.run(
            [sys.executable, str(HOOK), "pre-tool-use"],
            cwd=repo,
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    else:
        result = run_hook(repo, "pre-tool-use", payload=payload)

    assert result.returncode == 0
    assert "permissionDecision" not in result.stdout
    if result.stdout:
        warning = json.loads(result.stdout)
        assert "systemMessage" in warning


def file_edit_pre_tool_event(repo: Path, tool_name: str, tool_input: dict[str, object]) -> dict[str, object]:
    return {
        "session_id": "hook-test-session",
        "cwd": str(repo.resolve()),
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_use_id": "tool-1",
        "tool_input": tool_input,
        "permission_mode": "default",
    }


NO_SESSION_ENV = {
    "CODEX_SESSION_ID": "",
    "CODEX_THREAD_ID": "",
    "CLAUDE_CODE_SESSION_ID": "",
}


def test_edit_and_write_tool_events_deny_state_paths(tmp_path: Path) -> None:
    repo, _ = make_repo(tmp_path)
    state_rel = PACKAGE_REL.as_posix() + "/.impl-package/state.json"
    denied_cases = [
        ("Edit", {"file_path": state_rel, "old_string": "a", "new_string": "b"}),
        ("Write", {"file_path": "./" + state_rel, "content": "x"}),
        ("MultiEdit", {"file_path": state_rel, "edits": [{"old_string": "a", "new_string": "b"}]}),
        (
            "Edit",
            {
                "file_path": "src/main.py",
                "edits": [{"file_path": state_rel, "old_string": "a", "new_string": "b"}],
            },
        ),
    ]
    for tool_name, tool_input in denied_cases:
        result = run_hook(
            repo, "pre-tool-use", payload=file_edit_pre_tool_event(repo, tool_name, tool_input)
        )
        output = assert_json_success(result)
        hook_output = output["hookSpecificOutput"]
        assert isinstance(hook_output, dict)
        assert hook_output["hookEventName"] == "PreToolUse"
        assert hook_output["permissionDecision"] == "deny"
        assert "impl_package_state.py" in hook_output["permissionDecisionReason"]
        assert state_rel in hook_output["permissionDecisionReason"]

    allowed = run_hook(
        repo,
        "pre-tool-use",
        payload=file_edit_pre_tool_event(
            repo,
            "Write",
            {"file_path": PACKAGE_REL.as_posix() + "/.impl-package/progress.md", "content": "x"},
        ),
    )
    assert allowed.returncode == 0
    assert allowed.stdout == ""
    assert allowed.stderr == ""

    fixture_result = run_hook(
        repo,
        "pre-tool-use",
        payload=file_edit_pre_tool_event(
            repo,
            "Edit",
            {"file_path": "tests/fixtures/situations/example/.impl-package/state.json"},
        ),
    )
    assert fixture_result.returncode == 0
    assert fixture_result.stdout == ""


def test_activate_uses_claude_code_session_environment(tmp_path: Path) -> None:
    repo, _ = make_repo(tmp_path)
    env = {**NO_SESSION_ENV, "CLAUDE_CODE_SESSION_ID": "claude-session"}
    activated = assert_json_success(run_hook(repo, "activate", "--package", PACKAGE_REL.as_posix(), env=env))
    assert activated["session_id"] == "claude-session"
    assert binding_path(repo, "claude-session").is_file()


def test_activate_falls_back_to_repository_default_binding_without_session_env(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)

    activated = assert_json_success(
        run_hook(repo, "activate", "--package", PACKAGE_REL.as_posix(), env=NO_SESSION_ENV)
    )
    assert activated == {
        "status": "activated",
        "session_id": "default",
        "package": PACKAGE_REL.as_posix(),
    }
    default_path = binding_path(repo, "default")
    assert default_path.is_file()
    assert json.loads(default_path.read_text(encoding="utf-8"))["session_id"] == "default"

    # Any session in the same repository resumes the capsule from a default binding.
    context = capsule_text(session_start(repo, "arbitrary-session"))
    assert PACKAGE_REL.as_posix() in context

    # Explicit session bindings keep taking precedence over the default binding.
    assert_json_success(activate(repo, package, "explicit-session"))
    assert binding_path(repo, "explicit-session").is_file()
    explicit_context = capsule_text(session_start(repo, "explicit-session"))
    assert explicit_context == capsule_text(session_start(repo, "explicit-session"))
    assert session_start(repo, "explicit-session").stdout

    deactivated = assert_json_success(run_hook(repo, "deactivate", env=NO_SESSION_ENV))
    assert deactivated == {"status": "deactivated", "session_id": "default"}
    assert not default_path.exists()
    assert binding_path(repo, "explicit-session").is_file()
