"""Host lifecycle hooks for Impl-Package (Codex and Claude Code).

Protect machine-owned state, admit pre-registered Claude Agent calls, and
supply a read-only resume capsule. The semantic CLI owns workflow facts.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SITUATION_CLI = PLUGIN_ROOT / "scripts" / "situation.py"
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

        admit(_dispatch_directory(repo, session_id), binding["package_path"], _git(repo, "rev-parse", "HEAD"), tool_input)
    except Exception as error:
        # A non-denying hook error would let the host start an unchecked Agent.
        session_hint = event.get("session_id")
        suffix = (
            f" (dispatch-prepare --session-id {session_hint})"
            if isinstance(session_hint, str) and SESSION_RE.fullmatch(session_hint)
            else ""
        )
        return _deny_agent(str(error)[:500] + suffix)
    return 0  # Preserve the host's normal permission decision.


def _dispatch_cli(args: argparse.Namespace) -> int:
    from dispatch_guard import StateError, finish, prepare

    session_id = _session_id(args.session_id)
    if session_id == DEFAULT_SESSION_ID:
        raise HookError("dispatch requires the host session id; pass --session-id if it is not exported")
    repo = _repo_root(Path.cwd())
    binding, warning = _load_binding(repo, session_id, allow_default=False)
    if binding is None:
        raise HookError(warning or f"activate the current package with --session-id {session_id} before preparing a dispatch")
    package = binding["package_path"]
    directory = _dispatch_directory(repo, session_id)
    try:
        if args.command == "dispatch-prepare":
            intent = _load_dispatch_intent(args.intent)
            result = prepare(directory, package, _git(repo, "rev-parse", "HEAD"), intent,
                             Path(args.prompt).read_text(encoding="utf-8-sig"), args.agent_type)
        else:
            result = finish(directory, package, args.permit, receipt=args.receipt,
                            failed=args.failed, owner_token=args.owner_token)
    except (StateError, OSError, ValueError, KeyError, TypeError) as error:
        raise HookError(str(error)) from error
    _json_dump(result)
    return 0


def _load_dispatch_intent(path: str) -> dict[str, Any]:
    intent = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(intent, dict):
        raise ValueError("dispatch intent must be a JSON object")
    return intent


def _render_situation(package: Path) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(SITUATION_CLI),
                "render",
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
        raise HookError(f"situation render could not run: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "situation render failed"
        raise HookError(detail[:500])
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise HookError("situation render returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise HookError("situation render returned a non-object result")
    return payload


def _action_ids(candidate: Any) -> list[str]:
    if not isinstance(candidate, dict):
        return []
    values = candidate.get("action_ids")
    if not isinstance(values, list):
        return []
    return [str(value) for value in values if isinstance(value, str) and value]


def _resume_capsule(binding: dict[str, Any], rendered: dict[str, Any]) -> str:
    selected = rendered.get("selected") if isinstance(rendered.get("selected"), dict) else None
    parallel = rendered.get("parallel_matches") if isinstance(rendered.get("parallel_matches"), list) else []
    sources = rendered.get("sources") if isinstance(rendered.get("sources"), dict) else {}
    state = sources.get("state") if isinstance(sources.get("state"), dict) else {}
    gate = sources.get("gate") if isinstance(sources.get("gate"), dict) else {}
    selected_slug = selected.get("slug") if selected else None
    selected_actions = _action_ids(selected)
    parallel_items = []
    for item in parallel:
        if not isinstance(item, dict) or not isinstance(item.get("slug"), str):
            continue
        actions = _action_ids(item)
        suffix = f"[{','.join(actions)}]" if actions else ""
        parallel_items.append(f"{item['slug']}{suffix}")

    lines = [
        f"Impl-Package Resume Capsule v{CAPSULE_VERSION}",
        f"package: {binding['package']}",
        f"attempt: {rendered.get('attempt') or '?'}",
        f"head: {rendered.get('head') or '?'}",
        f"state-valid: {str(bool(state.get('valid'))).lower()}",
        f"gate-verdict: {gate.get('verdict') or 'none'}",
        f"selected: {selected_slug or 'none'}",
        f"actions: {','.join(selected_actions) if selected_actions else 'none'}",
        f"parallel: {';'.join(parallel_items) if parallel_items else 'none'}",
        f"warnings: {len(rendered.get('warnings', [])) if isinstance(rendered.get('warnings'), list) else 0}",
        f"undetermined: {len(rendered.get('undetermined', [])) if isinstance(rendered.get('undetermined'), list) else 0}",
        "This capsule is navigation context only; it is not Evidence, Acceptance, Gate, or closure.",
        "Consume successful CLI updates without full restore; trail append dispatch checks current global blocking itself.",
    ]
    if "runnable" in rendered:
        # New projections carry every candidate; the legacy cursor is fallback only.
        lines = [line for line in lines if not line.startswith(("selected:", "actions:", "parallel:"))]
        lines.append("projection-complete: true")
        for partition in ("blocking", "runnable", "withheld", "in_flight"):
            items = rendered.get(partition, [])
            lines.append(f"{partition}:")
            if not items:
                lines.append("  none")
            for item in items:
                lines.append("  " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    text = "\n".join(lines)
    if len(text.encode("utf-8")) <= CAPSULE_CONTEXT_BUDGET:
        return text
    # Never let the transport silently clip a tail of runnable or pending work.
    summary = [line for line in lines if line.startswith((
        "Impl-Package Resume", "package:", "attempt:", "head:", "state-valid:",
        "gate-verdict:", "warnings:", "undetermined:",
    ))]
    summary.append("projection-complete: false")
    summary.extend(f"{key}: {len(rendered.get(key, []))} (summary only)" for key in ("blocking", "runnable", "withheld", "in_flight"))
    summary.extend([
        "Read the FULL projection before decisions or writes: python <plugin-root>/scripts/situation.py render --package <package-above> --json",
        "Resolve plugin-root from the loaded dev-with-track Skill.",
        "This capsule is navigation context only; it is not Evidence, Acceptance, Gate, or closure.",
    ])
    text = "\n".join(summary)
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
        rendered = _render_situation(binding["package_path"])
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
    prepare = subparsers.add_parser("dispatch-prepare", help="validate and pre-register one native Claude Agent call")
    prepare.add_argument("--session-id")
    prepare.add_argument("--intent", required=True, help="dispatch JSON file without receipt/outcome/returned")
    prepare.add_argument("--prompt", required=True, help="exact Agent prompt file without the permit prefix")
    prepare.add_argument("--agent-type", required=True, help="the exact Agent subagent_type")
    finish = subparsers.add_parser("dispatch-finish", help="record the host receipt or cancel an unsuccessful dispatch")
    finish.add_argument("--session-id")
    finish.add_argument("--permit", required=True)
    completion = finish.add_mutually_exclusive_group(required=True)
    completion.add_argument("--receipt", help="actual host dispatch receipt")
    completion.add_argument("--failed", help="actual host failure, or reason an unused permit was cancelled")
    finish.add_argument("--owner-token", help="lease owner token, only used when releasing a failed dispatch")
    subparsers.add_parser("pre-tool-use", help="run the PreToolUse state and dispatch guard")
    subparsers.add_parser("session-start", help="run the SessionStart resume hook")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "activate":
            return _activate(args.package, args.session_id)
        if args.command == "deactivate":
            return _deactivate(args.session_id)
        if args.command in {"dispatch-prepare", "dispatch-finish"}:
            return _dispatch_cli(args)
        if args.command == "pre-tool-use":
            return _pre_tool_use()
        if args.command == "session-start":
            return _session_start()
    except HookError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    raise AssertionError(f"unhandled command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
