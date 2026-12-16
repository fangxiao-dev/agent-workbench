"""`gate freeze`: record the frozen HEAD, then flag runtime commits made after it.

终审闭合后冻结 HEAD；之后再改运行时代码会让全部走查与套件证据失效。冻结记录写在
`<package>/.impl-package/gate-freeze.json`（不进 state.json，不影响 Gate 校验）；
`evidence add` / `evidence carry-forward` 遇到冻结头之后的运行时提交时，要求 `--freeze-reason`。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .evidence_facts import runtime_changed_files

from .state_core import (
    STATE_PATH,
    StateError,
    _is_ancestor,
    _load_json,
    _repo_root,
    _run_git,
    _utc_timestamp,
    _validate_commit,
    _write_json,
)

FREEZE_PATH = Path(".impl-package/gate-freeze.json")
_MAX_LISTED = 8


def _attempt_id(package: Path) -> str | None:
    state_path = package / STATE_PATH
    attempt = _load_json(state_path).get("attempt") if state_path.is_file() else None
    return attempt.get("id") if isinstance(attempt, dict) else None


def _read_freeze(package: Path) -> dict[str, Any] | None:
    """The freeze record of the current Attempt; a record left by an earlier Attempt does not apply."""
    path = package / FREEZE_PATH
    if not path.is_file():
        return None
    data = _load_json(path)
    if not isinstance(data.get("head"), str):
        raise StateError(f"{FREEZE_PATH.as_posix()} is invalid: missing head")
    return data if data.get("attempt") == _attempt_id(package) else None


def freeze_drift(package: Path) -> dict[str, Any] | None:
    """None when no freeze is recorded; else the frozen head and the runtime files changed since (frozen..HEAD)."""
    freeze = _read_freeze(package)
    if freeze is None:
        return None
    repo = _repo_root(package)
    package_rel = package.resolve().relative_to(repo).as_posix()
    head = _run_git(repo, "rev-parse", "HEAD")
    files = runtime_changed_files(repo, package_rel, freeze["head"], head)
    if files is None or not _is_ancestor(repo, freeze["head"], head):  # 冻结头不在当前历史里（被改写）：按漂移处理
        files = (files or []) + ["<冻结头不在当前历史中>"]
    return {"head": freeze["head"], "frozenAt": freeze.get("frozenAt"), "current": head, "files": files}


def freeze_warning(drift: dict[str, Any]) -> str:
    shown = ", ".join(drift["files"][:_MAX_LISTED]) + (" 等" if len(drift["files"]) > _MAX_LISTED else "")
    return (
        f"【重要】冻结头 {drift['head'][:9]} 之后有 {len(drift['files'])} 个运行时文件被改（{shown}）；"
        "冻结后只修 P0/P1 与真实回归，P2 记入 Gate 已知项。确需继续，请加 --freeze-reason <原因>"
    )


def require_freeze_reason(package: Path, freeze_reason: str | None) -> dict[str, Any] | None:
    """Raise unless a freeze drift is acknowledged with a reason; returns the drift (for the caller's output)."""
    drift = freeze_drift(package)
    if drift is None or not drift["files"]:
        return None
    if not (freeze_reason and freeze_reason.strip()):
        raise StateError(freeze_warning(drift))
    return {**drift, "reason": freeze_reason.strip()}


def command_gate_freeze(package: Path, head: str | None, check: bool, clear: bool) -> dict[str, Any]:
    path = package / FREEZE_PATH
    if check:
        drift = freeze_drift(package)
        if drift is None:
            return {"frozen": False}
        return {"frozen": True, **drift, "warning": freeze_warning(drift) if drift["files"] else None}
    if clear:
        existed = path.is_file()
        if existed:
            path.unlink()
        return {"frozen": False, "cleared": existed}
    existing = _read_freeze(package)
    if existing:
        raise StateError(
            f"already frozen at {existing['head'][:9]}；移动冻结头须先 `gate freeze --clear` 并说明原因，避免漂移后静默重置基准"
        )
    repo = _repo_root(package)
    resolved = _validate_commit(repo, head or _run_git(repo, "rev-parse", "HEAD"))
    record = {"head": resolved, "attempt": _attempt_id(package), "frozenAt": _utc_timestamp()}
    _write_json(path, record)
    return {"frozen": True, **record}
