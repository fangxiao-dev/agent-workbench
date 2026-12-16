"""Package file reader for next-step snapshots."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from impl_package_runtime.evidence_facts import SituationError, _find_git_root, _git_result, _safe_relative_path
from .models import FileView


class PackageReader:
    """Read package files from the worktree."""

    def __init__(self, package: Path) -> None:
        self.package = package.expanduser().resolve()
        self.repo = _find_git_root(self.package)
        self.package_rel: PurePosixPath | None = None
        self.warnings: list[str] = []
        if not self.package.is_dir():
            raise SituationError(f"package directory does not exist: {self.package}")
        if self.repo is not None:
            try:
                self.package_rel = PurePosixPath(self.package.relative_to(self.repo).as_posix())
            except ValueError:
                self.package_rel = None

    def read(self, relative: str) -> FileView:
        path = _safe_relative_path(self.package, relative)
        if not path.is_file():
            return FileView(relative)
        try:
            return FileView(relative, path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError) as exc:
            return FileView(relative, error=f"cannot read {path}: {exc}")

    def load_model(self):
        """Load the validated 3.7 PackageModel."""
        from impl_package_runtime import package_model

        return package_model.load(self.package)

    def head(self) -> str | None:
        if self.repo is None:
            self.warnings.append("当前 package 不在 Git 仓库内，Git 相关 key 无法判定")
            return None
        code, output, error = _git_result(self.repo, "rev-parse", "HEAD")
        if code != 0 or not output:
            self.warnings.append(f"无法读取 Git HEAD：{error or output}")
            return None
        return output
