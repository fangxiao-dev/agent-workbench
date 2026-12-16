"""Host lifecycle hooks for Impl-Package (Codex and Claude Code).

Protect machine-owned state, admit declared Claude Agent calls, record their
host receipts on the trail, and supply a read-only resume capsule. The semantic
CLI owns workflow facts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
STATE_CLI = PLUGIN_ROOT / "scripts" / "impl_package_state.py"
STATE_REL = PurePosixPath(".impl-package/state.json")
BINDING_VERSION = 1
CAPSULE_VERSION = 1
# Repository-level fallback: explicit session bindings take precedence when the
# host exposes a session id to agent-run commands.
DEFAULT_SESSION_ID = "default"
# A UTF-8 byte ceiling also fits the host's 1200-character/token context budget.
CAPSULE_CONTEXT_BUDGET = 1200
SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# Claude Code exposes state edits as Edit/Write with the target path in
# tool_input instead of an apply_patch command body.
FILE_EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "ApplyPatch")
PATCH_HEADER_RE = re.compile(
    r"^\*\*\* (?:Add File|Update File|Delete File|Move to):\s*(.+?)\s*$",
    re.MULTILINE,
)


class HookError(RuntimeError):
    """A bounded hook input, binding, or subprocess failure."""


def _json_dump(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _warning(message: str) -> dict[str, str]:
    return {"systemMessage": f"Impl-Package Hook warning: {message}"}


def _session_id(explicit: str | None = None) -> str:
    value = (
        explicit
        or os.environ.get("CODEX_SESSION_ID")
        or os.environ.get("CODEX_THREAD_ID")
        or os.environ.get("CLAUDE_CODE_SESSION_ID")
    )
    if not value:
        return DEFAULT_SESSION_ID
    if not SESSION_RE.fullmatch(value):
        raise HookError("a valid session id is required")
    return value


def _git(repo_or_child: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=repo_or_child,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "git command failed"
        raise HookError(detail)
    return completed.stdout.strip()


def _repo_root(cwd: Path) -> Path:
    return Path(_git(cwd, "rev-parse", "--show-toplevel")).resolve()


def _binding_path(repo_root: Path, session_id: str) -> Path:
    relative = _git(
        repo_root,
        "rev-parse",
        "--git-path",
        f"codex/impl-package-hooks/{session_id}.json",
    )
    candidate = Path(relative)
    if not candidate.is_absolute():
        candidate = repo_root / candidate
    candidate = candidate.resolve()
    git_dir = Path(_git(repo_root, "rev-parse", "--absolute-git-dir")).resolve()
    if not candidate.is_relative_to(git_dir):
        raise HookError("binding path escaped the current Git worktree metadata")
    return candidate


def _is_fixture_path(path: PurePosixPath) -> bool:
    parts = tuple(part.casefold() for part in path.parts)
    return any(parts[index : index + 2] == ("tests", "fixtures") for index in range(len(parts) - 1))


def _normalized_patch_path(raw: str) -> PurePosixPath:
    normalized = raw.strip().strip('"').replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return PurePosixPath(normalized)


def _protected_patch_paths(command: str) -> list[str]:
    blocked: list[str] = []
    for match in PATCH_HEADER_RE.finditer(command):
        path = _normalized_patch_path(match.group(1))
        folded = tuple(part.casefold() for part in path.parts)
        if len(folded) >= 2 and folded[-2:] == (".impl-package", "state.json") and not _is_fixture_path(path):
            blocked.append(path.as_posix())
    return sorted(set(blocked))


def _read_event() -> dict[str, Any]:
    try:
        payload = json.load(sys.stdin)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise HookError(f"invalid hook event JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise HookError("hook event must be a JSON object")
    return payload


def _activate(package_arg: str, explicit_session: str | None) -> int:
    session_id = _session_id(explicit_session)
    repo_root = _repo_root(Path.cwd())
    requested = Path(package_arg)
    package = (requested if requested.is_absolute() else repo_root / requested).resolve()
    if not package.is_relative_to(repo_root):
        raise HookError("package must stay inside the current Git worktree")
    relative = PurePosixPath(package.relative_to(repo_root).as_posix())
    if _is_fixture_path(relative):
        raise HookError("test fixtures cannot be activated as a live Impl-Package")
    state_path = package / STATE_REL.as_posix()
    if not state_path.is_file() or not state_path.resolve().is_relative_to(repo_root):
        raise HookError("package is missing .impl-package/state.json")

    binding_path = _binding_path(repo_root, session_id)
    binding_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": BINDING_VERSION,
        "session_id": session_id,
        "repo_root": str(repo_root),
        "package": relative.as_posix(),
    }
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=binding_path.parent,
            prefix=f".{binding_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
        os.replace(temporary_path, binding_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
    _json_dump({"status": "activated", "session_id": session_id, "package": relative.as_posix()})
    return 0


def _deactivate(explicit_session: str | None) -> int:
    session_id = _session_id(explicit_session)
    repo_root = _repo_root(Path.cwd())
    binding_path = _binding_path(repo_root, session_id)
    existed = binding_path.is_file()
    if existed:
        binding_path.unlink()
    _json_dump({"status": "deactivated" if existed else "not-bound", "session_id": session_id})
    return 0


def _protected_file_paths(raw_paths: list[str]) -> list[str]:
    blocked: list[str] = []
    for raw in raw_paths:
        path = _normalized_patch_path(raw)
        folded = tuple(part.casefold() for part in path.parts)
        if len(folded) >= 2 and folded[-2:] == (".impl-package", "state.json") and not _is_fixture_path(path):
            blocked.append(path.as_posix())
    return sorted(set(blocked))


def _pre_tool_use() -> int:
    try:
        event = _read_event()
        if event.get("hook_event_name") != "PreToolUse":
            return 0
        tool_name = event.get("tool_name")
        tool_input = event.get("tool_input")
        if tool_name in {"Agent", "Task"}:
            return _agent_pre_tool_use(event)
        if tool_name == "apply_patch":
            if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
                raise HookError("PreToolUse apply_patch event is missing tool_input.command")
            blocked = _protected_patch_paths(tool_input["command"])
        elif tool_name in FILE_EDIT_TOOLS:
            if not isinstance(tool_input, dict):
                raise HookError(f"PreToolUse {tool_name} event is missing tool_input")
            raw_paths: list[str] = []
            if isinstance(tool_input.get("file_path"), str):
                raw_paths.append(tool_input["file_path"])
            edits = tool_input.get("edits")
            if isinstance(edits, list):
                raw_paths.extend(
                    edit["file_path"]
                    for edit in edits
                    if isinstance(edit, dict) and isinstance(edit.get("file_path"), str)
                )
            if not raw_paths:
                raise HookError(f"PreToolUse {tool_name} event is missing tool_input.file_path")
            blocked = _protected_file_paths(raw_paths)
        else:
            return 0
        if not blocked:
            return 0
        _json_dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        "Impl-Package machine state must be changed through "
                        "scripts/impl_package_state.py, not apply_patch or direct file "
                        "edits. Blocked: "
                        + ", ".join(blocked)
                    ),
                }
            }
        )
        return 0
    except HookError as exc:
        _json_dump(_warning(str(exc)))
        return 0


def _load_binding(repo_root: Path, session_id: str, *, allow_default: bool = True) -> tuple[dict[str, Any] | None, str | None]:
    binding_path_ = _binding_path(repo_root, session_id)
    if allow_default and not binding_path_.is_file() and session_id != DEFAULT_SESSION_ID:
        # Hosts without session ids fall back to the repository-level binding.
        fallback = _binding_path(repo_root, DEFAULT_SESSION_ID)
        if fallback.is_file():
            binding_path_ = fallback
    if not binding_path_.is_file():
        return None, None
    try:
        payload = json.loads(binding_path_.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, f"could not read the active package binding: {exc}"
    expected = {"version", "session_id", "repo_root", "package"}
    if not isinstance(payload, dict) or set(payload) != expected:
        return None, "the active package binding has an invalid shape"
    if payload.get("version") != BINDING_VERSION:
        return None, None
    bound_session = payload.get("session_id")
    if bound_session != session_id and bound_session != DEFAULT_SESSION_ID:
        return None, None
    if not isinstance(payload.get("repo_root"), str) or Path(payload["repo_root"]).resolve() != repo_root:
        return None, None
    package_value = payload.get("package")
    if not isinstance(package_value, str):
        return None, "the active package binding has an invalid package path"
    package_rel = PurePosixPath(package_value)
    if package_rel.is_absolute() or ".." in package_rel.parts or _is_fixture_path(package_rel):
        return None, "the active package binding points outside the supported package scope"
    package = (repo_root / Path(*package_rel.parts)).resolve()
    state_path = package / STATE_REL.as_posix()
    if (
        not package.is_relative_to(repo_root)
        or not state_path.is_file()
        or not state_path.resolve().is_relative_to(repo_root)
    ):
        return None, "the activated package no longer exists in this worktree"
    return {**payload, "package_path": package}, None


def _dispatch_directory(repo: Path, session_id: str) -> Path:
    directory = _binding_path(repo, session_id).with_suffix(".dispatches")
    if directory.is_symlink():
        raise HookError("dispatch permit directory must not be a symlink")
    return directory


def _deny_agent(reason: str) -> int:
    _json_dump({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": f"Impl-Package dispatch blocked: {reason}",
    }})
    return 0


def _agent_pre_tool_use(event: dict[str, Any]) -> int:
    cwd = event.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        return _deny_agent("host event is missing cwd")
    try:
        repo = _repo_root(Path(cwd))
    except (HookError, OSError) as error:
        if "not a git repository" in str(error).lower():
            return 0  # No package can be bound outside a Git worktree.
        return _deny_agent(f"cannot resolve worktree: {error}")
    try:
        session_id = _session_id(event.get("session_id"))
        binding, warning = _load_binding(repo, session_id, allow_default=False)
        if warning:
            return _deny_agent(warning)
        if binding is None:
            return 0
        if session_id == DEFAULT_SESSION_ID:
            return _deny_agent("the host must provide a session id")
        tool_input = event.get("tool_input")
        if not isinstance(tool_input, dict):
            return _deny_agent("host event is missing Agent input")
        from dispatch_guard import admit

        prompt = tool_input.get("prompt")
        pending = _pending_path(
            _dispatch_directory(repo, session_id),
            event.get("tool_use_id"),
            prompt if isinstance(prompt, str) else "",
        )
        admit(pending, binding["package_path"], tool_input)
    except Exception as error:
        # A non-denying hook error would let the host start an unchecked Agent.
        return _deny_agent(str(error)[:500])
    return 0  # Preserve the host's normal permission decision.


def _pending_path(directory: Path, tool_use_id: Any, prompt: str) -> Path:
    if isinstance(tool_use_id, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", tool_use_id):
        key = tool_use_id
    else:
        key = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:32]
    return directory / f"{key}.json"


def _agent_receipt(event: dict[str, Any]) -> str | None:
    response = event.get("tool_response")
    texts: list[str] = []
    if isinstance(response, dict):
        for key in ("agentId", "agent_id", "id"):
            value = response.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for key in ("result", "content", "text", "output"):
            value = response.get(key)
            if isinstance(value, str):
                texts.append(value)
    elif isinstance(response, str):
        texts.append(response)
    for text in texts:
        match = re.search(r"""agentId["']?\s*[:=]\s*["']?([A-Za-z0-9._-]+)""", text)
        if match:
            return match.group(1)
    for key in ("agent_id", "agentId"):
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _post_tool_use() -> int:
    try:
        event = _read_event()
        if event.get("hook_event_name") != "PostToolUse" or event.get("tool_name") not in {"Agent", "Task"}:
            return 0
        cwd = event.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            raise HookError("host event is missing cwd")
        try:
            repo = _repo_root(Path(cwd))
        except (HookError, OSError) as error:
            if "not a git repository" in str(error).lower():
                return 0
            raise
        session_id = _session_id(event.get("session_id"))
        binding, warning = _load_binding(repo, session_id, allow_default=False)
        if warning:
            raise HookError(warning)
        if binding is None:
            return 0
        if session_id == DEFAULT_SESSION_ID:
            raise HookError("the host must provide a session id")
        tool_input = event.get("tool_input")
        prompt = tool_input.get("prompt") if isinstance(tool_input, dict) else ""
        pending = _pending_path(
            _dispatch_directory(repo, session_id),
            event.get("tool_use_id"),
            prompt if isinstance(prompt, str) else "",
        )
        from dispatch_guard import finish

        finish(pending, binding["package_path"], _agent_receipt(event))
        return 0
    except Exception as error:
        _json_dump(_warning(f"post-tool-use dispatch recording failed: {str(error)[:500]}"))
        return 0


def _render_status(package: Path) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(STATE_CLI),
                "status",
                "--package",
                str(package),
                "--json",
            ],
            cwd=package,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HookError(f"impl_package_state.py status could not run: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "status failed"
        raise HookError(detail[:500])
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise HookError("impl_package_state.py status returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise HookError("impl_package_state.py status returned a non-object result")
    return payload


def _resume_capsule(binding: dict[str, Any], rendered: dict[str, Any]) -> str:
    blocking = rendered.get("blocking") if isinstance(rendered.get("blocking"), list) else []
    next_item = rendered.get("next") if isinstance(rendered.get("next"), dict) else None
    stages = rendered.get("stages") if isinstance(rendered.get("stages"), list) else []
    in_flight = rendered.get("inFlight") if isinstance(rendered.get("inFlight"), list) else []
    pending_returns = rendered.get("uncovered_returns") or rendered.get("pending_returns")
    pending_returns = pending_returns if isinstance(pending_returns, list) else []
    reminders = rendered.get("reminders") if isinstance(rendered.get("reminders"), list) else []
    state_missing = any(isinstance(item, dict) and item.get("id") == "state-missing" for item in blocking)
    trail_status = rendered.get("trailStatus") or rendered.get("trail_status")
    trail_error = rendered.get("trailError") or rendered.get("trail_error")
    trail_unknown = trail_status == "undetermined" or bool(trail_error)
    stages_line = "stages: " + ";".join(
        f"{stage.get('id')}={stage.get('status')}" for stage in stages if isinstance(stage, dict)
    )

    def summary_capsule() -> str:
        summary = [
            f"Impl-Package Resume Capsule v{CAPSULE_VERSION}",
            f"package: {binding['package']}",
            f"attempt: {rendered.get('attempt') or '?'}",
            f"head: {rendered.get('head') or '?'}",
            f"state-valid: {str(not state_missing).lower()}",
            f"blocking: {len(blocking)}",
        ]
        for item in blocking:
            summary.append("  " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))
        if next_item:
            summary.append(f"next: {next_item.get('id')} {next_item.get('command')}")
        summary.append(stages_line)
        summary.append("projection-complete: false")
        if trail_unknown:
            summary.extend([
                f"trail-status: {trail_status or 'undetermined'}",
                f"trail-error: {trail_error or 'trail 无法读取'}",
                "inFlight: unknown",
                "pendingReturns: unknown",
                f"reminders: {len(reminders)} (summary only)",
            ])
        else:
            summary.extend([
                f"inFlight: {len(in_flight)} (summary only)",
                f"pendingReturns: {len(pending_returns)} (summary only)",
                f"reminders: {len(reminders)} (summary only)",
            ])
        summary.extend([
            "Read the FULL status before decisions or writes: python <plugin-root>/scripts/impl_package_state.py status --package <package-above> --json",
            "Resolve plugin-root from the loaded dev-with-track Skill.",
            "This capsule is navigation context only; it is not Evidence, Acceptance, Gate, or closure.",
        ])
        return "\n".join(summary)

    if trail_unknown:
        text = summary_capsule()
        if len(text.encode("utf-8")) > CAPSULE_CONTEXT_BUDGET:
            raise HookError("resume metadata exceeds the context budget; run the full dev-with-track Restore before decisions or writes")
        return text

    lines = [
        f"Impl-Package Resume Capsule v{CAPSULE_VERSION}",
        f"package: {binding['package']}",
        f"attempt: {rendered.get('attempt') or '?'}",
        f"head: {rendered.get('head') or '?'}",
        f"state-valid: {str(not state_missing).lower()}",
        f"blocking: {len(blocking)}",
    ]
    for item in blocking:
        lines.append("  " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    lines.append("next: " + (json.dumps(next_item, ensure_ascii=False, separators=(",", ":")) if next_item else "none"))
    for item in reminders:
        lines.append("reminder: " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    lines.append(stages_line)
    lines.append(f"inFlight: {len(in_flight)}")
    for item in in_flight:
        lines.append("  " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    lines.append(f"pendingReturns: {len(pending_returns)}")
    for item in pending_returns:
        lines.append("  " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    lines.extend([
        "This capsule is navigation context only; it is not Evidence, Acceptance, Gate, or closure.",
        "Consume successful CLI updates without full restore; trail append dispatch checks current global blocking itself.",
    ])
    text = "\n".join(lines)
    if len(text.encode("utf-8")) <= CAPSULE_CONTEXT_BUDGET:
        return text
    # Never let the transport silently clip a tail of blocking, next, or in-flight work.
    text = summary_capsule()
    if len(text.encode("utf-8")) > CAPSULE_CONTEXT_BUDGET:
        raise HookError("resume metadata exceeds the context budget; run the full dev-with-track Restore before decisions or writes")
    return text


def _session_start() -> int:
    try:
        event = _read_event()
        if event.get("hook_event_name") != "SessionStart":
            return 0
        if event.get("source") not in {"startup", "resume", "clear", "compact"}:
            return 0
        event_session = event.get("session_id")
        if not isinstance(event_session, str) or not SESSION_RE.fullmatch(event_session):
            raise HookError("SessionStart event is missing a valid session_id")
        session_id = event_session
        cwd_value = event.get("cwd")
        if not isinstance(cwd_value, str) or not cwd_value:
            raise HookError("SessionStart event is missing cwd")
        repo_root = _repo_root(Path(cwd_value))
        binding, warning = _load_binding(repo_root, session_id)
        if warning:
            _json_dump(_warning(warning))
            return 0
        if binding is None:
            return 0
        rendered = _render_status(binding["package_path"])
        _json_dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": _resume_capsule(binding, rendered),
                }
            }
        )
        return 0
    except HookError as exc:
        _json_dump(_warning(str(exc)))
        return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Host lifecycle hooks for Impl-Package")
    subparsers = parser.add_subparsers(dest="command", required=True)
    activate = subparsers.add_parser("activate", help="bind one package to the current session")
    activate.add_argument("--package", required=True)
    activate.add_argument("--session-id")
    deactivate = subparsers.add_parser("deactivate", help="remove the current session binding")
    deactivate.add_argument("--session-id")
    subparsers.add_parser("pre-tool-use", help="run the PreToolUse state and dispatch guard")
    subparsers.add_parser("post-tool-use", help="record a launched Claude Agent dispatch from its host receipt")
    subparsers.add_parser("session-start", help="run the SessionStart resume hook")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "activate":
            return _activate(args.package, args.session_id)
        if args.command == "deactivate":
            return _deactivate(args.session_id)
        if args.command == "pre-tool-use":
            return _pre_tool_use()
        if args.command == "post-tool-use":
            return _post_tool_use()
        if args.command == "session-start":
            return _session_start()
    except HookError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    raise AssertionError(f"unhandled command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
