"""Shared Git and typed-evidence facts reused by the runtime and Gate."""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from .state_core import COMMIT_RE, _run_git_result


class SituationError(RuntimeError):
    """A fatal CLI or package-location error."""


def _git_result(repo: Path, *arguments: str) -> tuple[int, str, str]:
    code, stdout, stderr = _run_git_result(repo, *arguments, encoding="utf-8", errors="replace")
    return code, stdout.strip(), stderr.strip()


# 版本漂移按实际判断：这些路径的改动不会改变运行行为，证据自动沿用。
NON_RUNTIME_PREFIXES = ("docs/", ".agents/", ".claude/")
NON_RUNTIME_SUFFIXES = (".md",)
# 测试文件默认非运行时：*.spec.* / *.test.* / *.test-support.*（含 *.integration.spec.ts）。
NON_RUNTIME_TEST_RE = re.compile(r"[^/]*\.(?:spec|test|test-support)\.[^/]+$")
# 额外的非运行时路径前缀，逗号分隔，例如 "ops/,scripts/dev/"；只做加法。
NON_RUNTIME_ENV = "IMPL_PACKAGE_NON_RUNTIME_PREFIXES"


def _non_runtime_prefixes() -> tuple[str, ...]:
    extra = tuple(p.strip() for p in os.environ.get(NON_RUNTIME_ENV, "").split(",") if p.strip())
    return NON_RUNTIME_PREFIXES + extra
CARRIED_FORWARD_FIELDS = {"to", "reason", "judgedBy"}


def carried_forward_error(value: Any) -> str | None:
    if (
        not isinstance(value, dict)
        or set(value) != CARRIED_FORWARD_FIELDS
        or not all(isinstance(item, str) and item.strip() for item in value.values())
    ):
        return "carriedForward 必须是含非空 to/reason/judgedBy 的对象"
    if COMMIT_RE.fullmatch(value["to"]) is None:
        return "carriedForward.to 不是 commit ID"
    return None


def runtime_changed_files(repo: Path, package_rel: str, start: str, end: str) -> list[str] | None:
    """Runtime paths changed by start..end outside the package; None when git fails (counts as runtime)."""
    code, out, _ = _git_result(
        repo, "diff", "--name-only", "--no-renames", "-z", start, end, "--", ".", f":!{package_rel}",
    )
    if code != 0:
        return None
    return [
        path for path in out.split("\0")
        if path and not (
            path.startswith(_non_runtime_prefixes())
            or path.endswith(NON_RUNTIME_SUFFIXES)
            or NON_RUNTIME_TEST_RE.search(path)
        )
    ]


def _runtime_diff(repo: Path, package_rel: str, start: str, end: str) -> bool:
    """Whether start..end changes any runtime path outside the package; git failure counts as runtime."""
    changed = runtime_changed_files(repo, package_rel, start, end)
    return changed is None or bool(changed)


def evidence_revision_coverage(
    record: dict[str, Any], comparison_commit: str, *, repo: Path, package: Path,
) -> str | None:
    """'same' | 'docs' (only non-runtime drift) | 'carried' (agent carry-forward) | None (stale)."""
    revision = record.get("revision")
    if not isinstance(revision, str) or not revision:
        return None
    if revision == comparison_commit:
        return "same"
    try:
        package_rel = package.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return None
    if not _runtime_diff(repo, package_rel, revision, comparison_commit):
        return "docs"
    carried = record.get("carriedForward")
    if carried is None or carried_forward_error(carried) is not None:
        return None
    target = carried["to"]
    if target != comparison_commit:
        code, _, _ = _git_result(repo, "merge-base", "--is-ancestor", target, comparison_commit)
        if code != 0 or _runtime_diff(repo, package_rel, target, comparison_commit):
            return None
    return "carried"


REVIEW_HOME_PREFIX = "review-home:"


def review_home_relative(value: Any) -> PurePosixPath | None:
    """Syntax-only check for `review-home:<relative>`; the artifact need not exist on this machine."""
    if not isinstance(value, str):
        return None
    prefix, separator, relative = value.strip().partition(":")
    if prefix != "review-home" or not separator:
        return None
    text = relative.replace("\\", "/")
    posix, windows = PurePosixPath(text), PureWindowsPath(text)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or windows.root
        or ".." in posix.parts
        or any(":" in part for part in posix.parts)
        or not posix.parts
    ):
        return None
    return posix


def evidence_record_valid(
    record: dict[str, Any],
    comparison_commit: str,
    *,
    repo: Path,
    package: Path,
    expected_environment: str | None = None,
    attempt_active: bool = True,
) -> bool:
    """Whether typed acceptance evidence still supports the comparison point."""
    if record.get("conclusion") != "supporting" or record.get("invalidatedBy") is not None:
        return False
    if expected_environment is not None and record.get("environment") != expected_environment:
        return False
    package = package.resolve()
    repo = repo.resolve()
    if evidence_revision_coverage(record, comparison_commit, repo=repo, package=package) is None:
        return False
    if attempt_active:
        artifact = record.get("artifact")
        if not isinstance(artifact, str) or not artifact.strip():
            return False
        if artifact.strip().startswith(REVIEW_HOME_PREFIX):
            # Only review evidence may live outside the package; other kinds stay package-relative.
            return record.get("kind") == "review" and review_home_relative(artifact) is not None
        relative = PurePosixPath(artifact.replace("\\", "/").partition("#")[0])
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            return False
        base = evidence_artifact_base(package, relative)
        path = (base / Path(*relative.parts)).resolve()
        try:
            path.relative_to(base)
        except ValueError:
            return False
        if not path.is_file():
            return False
    return True


def _find_git_root(path: Path) -> Path | None:
    probe = path if path.is_dir() else path.parent
    while True:
        if probe.exists():
            code, output, _ = _git_result(probe, "rev-parse", "--show-toplevel")
            if code == 0 and output:
                return Path(output).resolve()
        if probe.parent == probe:
            return None
        probe = probe.parent


def evidence_artifact_base(package: Path, relative: PurePosixPath) -> Path:
    """Evidence under output/qa/ is git-ignored local output in the main worktree, not part of the package.

    The main worktree is the parent of the git common dir, so every linked worktree resolves to the same root.
    """
    if relative.parts[:2] == ("output", "qa") and len(relative.parts) > 2:
        code, common_dir, _ = _git_result(package, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if code == 0 and common_dir:
            return Path(common_dir).resolve().parent
    return package


def _safe_relative_path(base: Path, relative: str) -> Path:
    posix = PurePosixPath(relative.replace("\\", "/"))
    if posix.is_absolute() or ".." in posix.parts:
        raise SituationError(f"package-relative path escapes package: {relative}")
    path = (base / Path(*posix.parts)).resolve()
    try:
        path.relative_to(base.resolve())
    except ValueError as exc:
        raise SituationError(f"package-relative path escapes package: {relative}") from exc
    return path
