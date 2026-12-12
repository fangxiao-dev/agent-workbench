"""Move a run's output/qa/<runId>/ from any linked worktree into the main worktree (where evidence artifacts resolve)."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path, PurePosixPath
from typing import Any

from .state_core import StateError, _run_git

_RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def main_worktree(package: Path) -> Path:
    return Path(_run_git(package, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve().parent


def collect_run(worktree: Path, main: Path, run_id: str) -> dict[str, Any]:
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id):
        raise StateError(f"--run must be a plain runId, got {run_id!r}")
    source = worktree / "output" / "qa" / run_id
    if not source.is_dir():
        raise StateError(f"nothing to collect: {source} does not exist")
    target = main / "output" / "qa" / run_id
    # 源与目标的真实路径都必须落在各自的 output/qa 之内（拒绝上级目录经 symlink / junction 指到别处）
    for path, root in ((source, worktree / "output" / "qa"), (target.parent, main / "output" / "qa")):
        if path.exists() and not path.resolve().is_relative_to(root.resolve()):
            raise StateError(f"{path} resolves outside {root}; refusing to move files through a link")
    entries = [Path(root) / name for root, dirs, names in os.walk(source) for name in (*dirs, *names)]
    # symlinks/junctions would be skipped by the walk but deleted with the source dir
    links = [str(p.relative_to(source)) for p in entries if p.resolve() != p.parent.resolve() / p.name]
    if links:
        raise StateError(f"output/qa/{run_id} contains links, replace them with real files first: {', '.join(links)}")
    files = sorted(p for p in entries if p.is_file())
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()  # noqa: E731
    conflicts = [str(path.relative_to(source)) for path in files
                 if (target / path.relative_to(source)).exists()
                 and digest(target / path.relative_to(source)) != digest(path)]
    if conflicts:  # check everything before moving anything
        raise StateError(f"main worktree already has different files under output/qa/{run_id}: {', '.join(conflicts)}")
    for path in files:
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():  # an identical file from an earlier interrupted run is kept
            partial = destination.with_name(destination.name + ".part")  # rename last, so a failed copy never leaves a half file
            shutil.copy2(path, partial)
            if digest(partial) != digest(path):
                partial.unlink()
                raise StateError(f"copy verification failed for {destination}")
            os.replace(partial, destination)
        path.unlink()
    shutil.rmtree(source)
    return {"runId": run_id, "moved": [str(path.relative_to(source)) for path in files], "target": target.as_posix()}


def linked_worktrees(package: Path) -> list[Path]:
    out = _run_git(package, "worktree", "list", "--porcelain")
    return [Path(line.split(" ", 1)[1]) for line in out.splitlines() if line.startswith("worktree ")]


def collect_missing_qa(package: Path, items: list[Any]) -> list[dict[str, Any]]:
    """For records whose output/qa/<run>/ artifact is absent from the main worktree, collect that run from the worktree holding it."""
    main = main_worktree(package)
    collected: list[dict[str, Any]] = []
    done: set[str] = set()
    for item in items:
        artifact = item.get("artifact") if isinstance(item, dict) else None
        if not isinstance(artifact, str):
            continue
        relative = PurePosixPath(artifact.replace("\\", "/").partition("#")[0])
        if relative.is_absolute() or ".." in relative.parts or relative.parts[:2] != ("output", "qa") or len(relative.parts) < 4:
            continue
        run_id = relative.parts[2]
        if run_id in done or (main / Path(*relative.parts)).exists() or not _RUN_ID_RE.fullmatch(run_id):
            continue
        holders = [wt for wt in linked_worktrees(package) if wt.resolve() != main.resolve() and (wt / Path(*relative.parts)).is_file()]
        if len(holders) > 1:
            raise StateError(f"{artifact} exists in several worktrees ({', '.join(str(h) for h in holders)}); run evidence collect-qa in the right one")
        if holders:
            done.add(run_id)
            collected.append({**collect_run(holders[0], main, run_id), "from": str(holders[0])})
    return collected
