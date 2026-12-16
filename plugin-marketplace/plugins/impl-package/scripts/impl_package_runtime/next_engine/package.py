"""Package file reader and shared live-package reference fact."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

from impl_package_runtime.evidence_facts import _find_git_root, _git_result, _safe_relative_path
from .models import FileView, SituationError

class PackageReader:
    """Read package files from the worktree or from one Git commit."""

    def __init__(self, package: Path, at: str | None) -> None:
        self.package = package.expanduser().resolve()
        self.at_input = at
        self.repo = _find_git_root(self.package)
        self.commit: str | None = None
        self.package_rel: PurePosixPath | None = None
        self.warnings: list[str] = []
        if at is not None:
            if self.repo is None:
                raise SituationError("--at requires <package> to be inside a Git repository")
            try:
                self.package_rel = PurePosixPath(self.package.relative_to(self.repo).as_posix())
            except ValueError as exc:
                raise SituationError("package is not inside the discovered Git repository") from exc
            code, output, error = _git_result(self.repo, "rev-parse", "--verify", f"{at}^{{commit}}")
            if code != 0 or not output:
                raise SituationError(f"cannot resolve --at commit {at!r}: {error or output}")
            self.commit = output
        elif not self.package.is_dir():
            raise SituationError(f"package directory does not exist: {self.package}")
        if self.repo is not None and self.package_rel is None:
            try:
                self.package_rel = PurePosixPath(self.package.relative_to(self.repo).as_posix())
            except ValueError:
                self.package_rel = None

    @property
    def at_label(self) -> str | None:
        return self.commit

    def read(self, relative: str) -> FileView:
        if self.commit is None:
            path = _safe_relative_path(self.package, relative)
            if not path.is_file():
                return FileView(relative)
            try:
                return FileView(relative, path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError) as exc:
                return FileView(relative, error=f"cannot read {path}: {exc}")

        assert self.repo is not None and self.package_rel is not None
        path = (self.package_rel / PurePosixPath(relative.replace("\\", "/"))).as_posix()
        code, output, error = _git_result(self.repo, "show", f"{self.commit}:{path}")
        if code != 0:
            return FileView(relative)
        return FileView(relative, output)

    def load_model(self):
        """Load the validated 3.7 PackageModel from the worktree or --at commit."""
        from impl_package_runtime import package_model

        return package_model.load(self.package, at=self.commit)

    def directory_has_entries(self, relative: str) -> bool | None:
        """Return whether an allowed package-relative queue directory is non-empty."""
        if self.commit is None:
            path = _safe_relative_path(self.package, relative)
            if not path.is_dir():
                return None
            try:
                return any(path.iterdir())
            except OSError as exc:
                self.warnings.append(f"无法读取 {path}: {exc}")
                return None
        assert self.repo is not None and self.package_rel is not None
        prefix = (self.package_rel / PurePosixPath(relative.replace("\\", "/"))).as_posix().rstrip("/") + "/"
        code, output, _ = _git_result(self.repo, "ls-tree", "-r", "--name-only", self.commit, "--", prefix)
        if code != 0:
            return None
        return bool(output.strip())

    def head(self) -> str | None:
        if self.commit is not None:
            return self.commit
        if self.repo is None:
            self.warnings.append("当前 package 不在 Git 仓库内，Git 相关 key 无法判定")
            return None
        code, output, error = _git_result(self.repo, "rev-parse", "HEAD")
        if code != 0 or not output:
            self.warnings.append(f"无法读取 Git HEAD：{error or output}")
            return None
        return output

    def resolve_commit(self, value: str) -> str | None:
        if self.repo is None:
            return None
        code, output, _ = _git_result(self.repo, "rev-parse", "--verify", f"{value}^{{commit}}")
        return output if code == 0 and output else None

    def diff_names(self, base: str) -> list[str] | None:
        if self.repo is None:
            return None
        right = self.commit or "HEAD"
        arguments = ["diff", "--name-only", f"{base}..{right}", "--"]
        if self.package_rel is not None:
            arguments.append(self.package_rel.as_posix())
        code, output, _ = _git_result(self.repo, *arguments)
        if code != 0:
            return None
        return [line.replace("\\", "/") for line in output.splitlines() if line.strip()]

