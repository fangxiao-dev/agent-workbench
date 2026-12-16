from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "plugin-marketplace/plugins/impl-package/hooks/impl_package_hooks.py"
HOOK_CONFIG = ROOT / "plugin-marketplace/plugins/impl-package/hooks/codex-hooks.json"
CODEX_MANIFEST = ROOT / "plugin-marketplace/plugins/impl-package/.codex-plugin/plugin.json"
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"
PACKAGE_REL = Path("docs/implementations") / FIXTURE.name
CLI = ROOT / "plugin-marketplace/plugins/impl-package/scripts/impl_package_state.py"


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


def make_repo(root: Path, name: str = "repo") -> tuple[Path, Path]:
    repo = root / name
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.email", "hooks@example.test")
    git(repo, "config", "user.name", "Hook tests")
    package = repo / PACKAGE_REL
    package.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(FIXTURE, package)
    plan_path = package / "plan.yaml"
    plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    plan["bundleReview"]["ownerApproval"] = {"status": "approved", "statement": "Owner approved"}
    plan_path.write_text(yaml.safe_dump(plan, allow_unicode=True, sort_keys=False), encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "hook fixture")
    initialized = subprocess.run(
        [sys.executable, str(CLI), "--package", str(package), "--no-situation", "package", "init",
         "--attempt", "initial", "--plan", f"{PACKAGE_REL.as_posix()}/plan.yaml"],
        cwd=repo, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert initialized.returncode == 0, initialized.stderr or initialized.stdout
    git(repo, "add", ".")
    git(repo, "commit", "-m", "hook state")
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


def test_capsule_includes_blocking_next_stages_and_in_flight() -> None:
    import runpy

    hook = runpy.run_path(str(HOOK))
    rendered = {
        "attempt": "initial",
        "head": "a" * 40,
        "blocking": [{"id": "state-missing", "reason": "bad state", "fix": "package validate"}],
        "next": {"id": "state-missing", "subject": "package", "command": "package validate",
                 "skill": "impl_package_state.py", "important": True, "reason": "bad state"},
        "stages": [{"id": "intake", "status": "attention", "reason": "bad state"}],
        "inFlight": [{"dispatch_id": "D", "subject": "ticket:T", "worker": "w"}],
        "pending_returns": [{"return_id": "R", "subject": "ticket:T"}],
        "reminders": [{"id": "walking-skeleton-overdue", "subject": "attempt", "text": "walk first"}],
        "warnings": [],
    }
    text = hook["_resume_capsule"]({"package": "fixture"}, rendered)
    assert all(value in text for value in (
        "Impl-Package Resume Capsule v1", "attempt: initial", "state-valid: false",
        "blocking: 1", "state-missing", "package validate", "intake=attention",
        "inFlight: 1", "dispatch_id", "pendingReturns: 1", "return_id",
        "walking-skeleton-overdue", "walk first",
    ))
    assert len(text.encode("utf-8")) <= hook["CAPSULE_CONTEXT_BUDGET"]


def test_large_capsule_requires_full_status_before_decisions():
    import runpy

    hook = runpy.run_path(str(HOOK))
    rendered = {
        "attempt": "initial",
        "head": "b" * 40,
        "blocking": [],
        "next": {"id": "no-carrier", "subject": "ticket:T", "command": "$dispatcher mode=investigate",
                 "skill": "Dispatcher", "important": False, "reason": "no carrier"},
        "stages": [{"id": "tickets", "status": "active", "reason": "in progress"}],
        "inFlight": [
            {"dispatch_id": f"dispatch-{index}", "subject": "ticket:T", "worker": f"worker-{index}",
             "resource_keys": ["worktree:a"]}
            for index in range(30)
        ],
        "pending_returns": [],
        "reminders": [],
    }
    text = hook["_resume_capsule"]({"package": "docs/implementations/example"}, rendered)
    assert len(text.encode("utf-8")) <= hook["CAPSULE_CONTEXT_BUDGET"] <= 1200
    assert "projection-complete: false" in text
    assert "inFlight: 30 (summary only)" in text
    assert "pendingReturns: 0 (summary only)" in text
    assert "FULL status before decisions or writes" in text
    assert "impl_package_state.py status --package <package-above> --json" in text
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
    assert "defer" not in context
    assert "state-valid: true" in context


def test_resume_capsule_reports_trail_errors_as_unknown(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    execution = package / "execution" / "initial"
    execution.mkdir(parents=True, exist_ok=True)
    (execution / "trail.jsonl").write_text(
        '{"kind":"checkpoint","subject":"attempt","seq":1}\n{"kind":"dispatch"\n',
        encoding="utf-8",
    )
    assert_json_success(activate(repo, package, "trail-corrupt"))

    context = capsule_text(session_start(repo, "trail-corrupt"))

    assert "inFlight: unknown" in context
    assert "pendingReturns: unknown" in context
    assert "projection-complete: false" in context
    assert "trail-error:" in context
    assert "trail.jsonl" in context and "第 2 行" in context
    assert "impl_package_state.py status --package <package-above> --json" in context
    assert len(context.encode("utf-8")) <= 1200


def test_session_start_reports_status_failure_as_warning_without_blocking_the_session(
    tmp_path: Path, monkeypatch, capsys
):
    import importlib.util
    import io

    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package))
    spec = importlib.util.spec_from_file_location("impl_package_hooks_status_failure", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.STATE_CLI = tmp_path / "missing-status-cli.py"
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(session_event(repo, "hook-session"))))
    assert module._session_start() == 0
    output = json.loads(capsys.readouterr().out)
    assert set(output) == {"systemMessage"}
    assert output["systemMessage"].startswith("Impl-Package Hook warning:")
    assert "status" in output["systemMessage"]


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
        apply_patch("tests/fixtures/example/.impl-package/state.json", "Update File"),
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
            {"file_path": "tests/fixtures/example/.impl-package/state.json"},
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


def agent_pre_event(
    repo: Path,
    session_id: str,
    prompt: str,
    *,
    tool_name: str = "Agent",
    tool_use_id: str = "toolu-1",
    subagent_type: str = "general-purpose",
) -> dict[str, object]:
    return {
        "session_id": session_id,
        "cwd": str(repo.resolve()),
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_use_id": tool_use_id,
        "tool_input": {"prompt": prompt, "subagent_type": subagent_type},
        "permission_mode": "default",
    }


def agent_post_event(
    repo: Path,
    session_id: str,
    prompt: str,
    *,
    tool_name: str = "Agent",
    tool_use_id: str = "toolu-1",
    tool_response: object | None = None,
) -> dict[str, object]:
    return {
        "session_id": session_id,
        "cwd": str(repo.resolve()),
        "hook_event_name": "PostToolUse",
        "tool_name": tool_name,
        "tool_use_id": tool_use_id,
        "tool_input": {"prompt": prompt, "subagent_type": "general-purpose"},
        "tool_response": tool_response,
        "permission_mode": "default",
    }


def agent_decision(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    hook_output = assert_json_success(result)["hookSpecificOutput"]
    assert isinstance(hook_output, dict)
    assert hook_output["hookEventName"] == "PreToolUse"
    return hook_output


def trail_rows(package: Path) -> list[dict[str, object]]:
    path = package / "execution" / "initial" / "trail.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def lease_files(package: Path) -> list[Path]:
    directory = package / "execution" / "initial" / "leases"
    return sorted(directory.glob("*.json")) if directory.is_dir() else []


def test_agent_declared_dispatch_is_admitted_and_recorded_after_post(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    prompt = "impl-dispatch: candidate=c-1 subject=ticket:aci-01 mode=investigate\nRead the requirements."

    pre = run_hook(repo, "pre-tool-use", payload=agent_pre_event(repo, "dispatch-session", prompt))
    assert pre.returncode == 0
    assert pre.stdout == ""
    assert pre.stderr == ""
    assert trail_rows(package) == []

    post = run_hook(
        repo,
        "post-tool-use",
        payload=agent_post_event(repo, "dispatch-session", prompt, tool_response={"agentId": "agent-123"}),
    )
    assert post.returncode == 0
    assert post.stdout == ""
    assert post.stderr == ""

    dispatch = next(row for row in trail_rows(package) if row.get("kind") == "dispatch")
    assert dispatch["subject"] == "ticket:aci-01"
    assert dispatch["candidate_id"] == "c-1"
    assert dispatch["mode"] == "investigate"
    assert dispatch["chosen"] == "investigate"
    assert dispatch["worker"] == "general-purpose"
    assert dispatch["receipt"] == "agent-123"
    assert dispatch["outcome"] == "RUNNING"
    assert dispatch["returned"] is False
    assert str(dispatch["dispatch_id"]).startswith("claude-")
    pending_dir = binding_path(repo, "dispatch-session").with_suffix(".dispatches")
    assert list(pending_dir.glob("*.json")) == []


def test_agent_dispatch_without_declaration_is_denied_with_format_hint(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))

    result = run_hook(
        repo,
        "pre-tool-use",
        payload=agent_pre_event(repo, "dispatch-session", "Read the requirements."),
    )
    hook_output = agent_decision(result)
    assert hook_output["permissionDecision"] == "deny"
    reason = hook_output["permissionDecisionReason"]
    assert isinstance(reason, str)
    assert "impl-dispatch:" in reason
    assert "candidate=" in reason
    assert trail_rows(package) == []


def test_agent_dispatch_denies_mode_and_subject_mismatch(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))

    wrong_subject = run_hook(
        repo,
        "pre-tool-use",
        payload=agent_pre_event(
            repo, "dispatch-session",
            "impl-dispatch: candidate=c-1 subject=attempt mode=implement\nDo the work.",
        ),
    )
    hook_output = agent_decision(wrong_subject)
    assert hook_output["permissionDecision"] == "deny"
    assert "implementation/fix subject must identify its owning ticket" in str(hook_output["permissionDecisionReason"])

    wrong_mode = run_hook(
        repo,
        "pre-tool-use",
        payload=agent_pre_event(
            repo, "dispatch-session",
            "impl-dispatch: candidate=c-1 subject=ticket:aci-01 mode=review\nReview the work.",
        ),
    )
    hook_output = agent_decision(wrong_mode)
    assert hook_output["permissionDecision"] == "deny"
    assert "investigate|implement|fix|verify" in str(hook_output["permissionDecisionReason"])
    assert trail_rows(package) == []


def test_agent_dispatch_denies_draft_ticket(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    ticket = package / "tickets/01-dismissal-and-rows.yaml"
    ticket.write_text(
        ticket.read_text(encoding="utf-8").replace("publicationStatus: approved", "publicationStatus: draft", 1),
        encoding="utf-8",
    )

    result = run_hook(
        repo,
        "pre-tool-use",
        payload=agent_pre_event(
            repo, "dispatch-session",
            "impl-dispatch: candidate=c-1 subject=ticket:aci-01 mode=investigate\nRead the requirements.",
        ),
    )
    hook_output = agent_decision(result)
    assert hook_output["permissionDecision"] == "deny"
    reason = str(hook_output["permissionDecisionReason"])
    assert "requires approved Tickets" in reason
    assert "aci-01" in reason
    assert trail_rows(package) == []


def test_agent_dispatch_denies_global_blocking(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["attemptHistory"][0]["gate"] = {
        "verdict": "pass",
        "comparisonCommit": git(repo, "rev-parse", "HEAD"),
        "reason": "fixture",
        "evidence": [],
        "durableDeltas": [],
        "noDurableDeltaReason": "fixture",
    }
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    result = run_hook(
        repo,
        "pre-tool-use",
        payload=agent_pre_event(
            repo, "dispatch-session",
            "impl-dispatch: candidate=c-1 subject=ticket:aci-02 mode=investigate\nRead the requirements.",
        ),
    )
    hook_output = agent_decision(result)
    assert hook_output["permissionDecision"] == "deny"
    reason = str(hook_output["permissionDecisionReason"])
    assert "frozen" in reason or "terminal" in reason
    assert trail_rows(package) == []


def test_agent_dispatch_denies_corrupt_trail(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    execution = package / "execution" / "initial"
    execution.mkdir(parents=True, exist_ok=True)
    (execution / "trail.jsonl").write_text(
        '{"kind":"checkpoint","subject":"attempt","seq":1}\n{"kind":"dispatch"\n',
        encoding="utf-8",
    )

    result = run_hook(
        repo,
        "pre-tool-use",
        payload=agent_pre_event(
            repo, "dispatch-session",
            "impl-dispatch: candidate=c-1 subject=ticket:aci-01 mode=investigate\nRead the requirements.",
        ),
    )
    hook_output = agent_decision(result)
    assert hook_output["permissionDecision"] == "deny"
    reason = str(hook_output["permissionDecisionReason"])
    assert "trail.jsonl" in reason
    assert "第 2 行" in reason
    assert "修复" in reason


def test_agent_dispatch_acquires_declared_lease_and_records_it(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    prompt = (
        "impl-dispatch: candidate=c-1 subject=ticket:aci-01 mode=investigate resources=worktree:alpha\n"
        "Read the requirements."
    )

    pre = run_hook(repo, "pre-tool-use", payload=agent_pre_event(repo, "dispatch-session", prompt, tool_use_id="toolu-lease"))
    assert pre.returncode == 0
    assert pre.stdout == ""
    assert len(lease_files(package)) == 1

    post = run_hook(
        repo,
        "post-tool-use",
        payload=agent_post_event(
            repo, "dispatch-session", prompt, tool_use_id="toolu-lease",
            tool_response={"agent_id": "agent-lease"},
        ),
    )
    assert post.returncode == 0
    assert post.stdout == ""
    dispatch = next(row for row in trail_rows(package) if row.get("kind") == "dispatch")
    assert dispatch["resource_keys"] == ["worktree:alpha"]
    assert dispatch["lease_id"]
    assert dispatch["receipt"] == "agent-lease"
    assert len(lease_files(package)) == 1


def test_agent_dispatch_releases_declared_lease_when_post_fails(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    prompt = (
        "impl-dispatch: candidate=c-1 subject=ticket:aci-01 mode=investigate resources=worktree:alpha\n"
        "Read the requirements."
    )

    pre = run_hook(repo, "pre-tool-use", payload=agent_pre_event(repo, "dispatch-session", prompt, tool_use_id="toolu-failed"))
    assert pre.returncode == 0
    assert pre.stdout == ""
    assert len(lease_files(package)) == 1

    post = run_hook(
        repo,
        "post-tool-use",
        payload=agent_post_event(
            repo, "dispatch-session", prompt, tool_use_id="toolu-failed",
            tool_response={"error": "agent launch failed"},
        ),
    )
    assert post.returncode == 0
    warning = json.loads(post.stdout)
    assert "systemMessage" in warning
    assert "lease was released" in warning["systemMessage"]
    assert lease_files(package) == []
    assert trail_rows(package) == []


def test_agent_dispatch_unbound_session_passes_through(tmp_path: Path) -> None:
    repo, _ = make_repo(tmp_path)
    result = run_hook(
        repo,
        "pre-tool-use",
        payload=agent_pre_event(repo, "unbound-session", "No declaration and no binding."),
    )
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_agent_dispatch_override_field_skips_ordering_gate_and_records_escape(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    ticket = package / "tickets/01-dismissal-and-rows.yaml"
    ticket.write_text(
        ticket.read_text(encoding="utf-8").replace("publicationStatus: approved", "publicationStatus: draft", 1),
        encoding="utf-8",
    )
    prompt = (
        'impl-dispatch: candidate=c-1 subject=ticket:aci-01 mode=investigate '
        'override="draft ticket accepted for investigation"\nRead the requirements.'
    )
    pre = run_hook(
        repo, "pre-tool-use",
        payload=agent_pre_event(repo, "dispatch-session", prompt, tool_use_id="toolu-override"),
    )
    assert pre.returncode == 0
    assert pre.stdout == "", pre.stdout
    post = run_hook(
        repo, "post-tool-use",
        payload=agent_post_event(
            repo, "dispatch-session", prompt, tool_use_id="toolu-override",
            tool_response={"agentId": "agent-override"},
        ),
    )
    assert post.returncode == 0
    assert post.stdout == "", post.stdout
    rows = trail_rows(package)
    escape = next(row for row in rows if row.get("kind") == "escape")
    assert str(escape["deviation"]).startswith("dispatch:")
    assert escape["reason"] == "draft ticket accepted for investigation"
    dispatch = next(row for row in rows if row.get("kind") == "dispatch")
    assert dispatch["candidate_id"] == "c-1"
    assert dispatch["receipt"] == "agent-override"


def test_agent_dispatch_override_keeps_frozen_attempt_hard(tmp_path: Path) -> None:
    repo, package = make_repo(tmp_path)
    assert_json_success(activate(repo, package, "dispatch-session"))
    state_path = package / ".impl-package" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["attemptHistory"][0]["gate"] = {
        "verdict": "pass",
        "comparisonCommit": git(repo, "rev-parse", "HEAD"),
        "reason": "fixture",
        "evidence": [],
        "durableDeltas": [],
        "noDurableDeltaReason": "fixture",
    }
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    prompt = (
        'impl-dispatch: candidate=c-1 subject=ticket:aci-02 mode=investigate '
        'override="try to bypass frozen"\nRead the requirements.'
    )
    result = run_hook(
        repo, "pre-tool-use",
        payload=agent_pre_event(repo, "dispatch-session", prompt, tool_use_id="toolu-frozen-override"),
    )
    hook_output = agent_decision(result)
    assert hook_output["permissionDecision"] == "deny"
    reason = str(hook_output["permissionDecisionReason"])
    assert "frozen" in reason or "terminal" in reason
    assert trail_rows(package) == []
