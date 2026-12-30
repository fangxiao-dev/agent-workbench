#!/usr/bin/env python3
"""Thin per-skill linker for agent hosts.

Creates a directory junction (Windows) or symlink (Unix/macOS) from
workbench skills/<name> into the host's skills directory, by default
~/.{host}/skills/<name>.

**Source precedence**: ``--from DIR`` > ``--dev`` (this working tree) >
the release checkout (default). The default exists because a junction into a
branch-switching working tree vanishes from every host the moment that tree
checks out a branch lacking the skill — the host then reports "skill not
found" while the content is intact on another branch. The release checkout
pins ``main``, which git refuses to check out anywhere else meanwhile.
When no release checkout is found the linker falls back to this tree but says
so on stderr and in ``source_kind``; it never falls back silently.

With --from DIR the source root is any directory (e.g. a plugin's skills/
folder) instead of skills/; only the link is created, the skill's own
dependencies are neither checked nor installed. A host may override its home
with an environment variable and may nest links in a subdirectory (see
HOST_HOME_ENV / HOST_SKILLS_SUBPATH).

Never overwrites a conflicting destination. If the host skills root is a
whole-tree reparse/symlink to this workbench's skills/, remove that link
and create a real directory before linking.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

WORKBENCH_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = WORKBENCH_ROOT / "skills"

# Hosts must install from a dedicated release checkout, never from a working
# tree that switches branches: a junction into a branch-switching worktree
# silently disappears from every host the moment someone checks out a branch
# that lacks the skill. The release worktree (the live directory hosts link
# into, also where skills get edited in place) pins RELEASE_BRANCH, and git
# refuses to check that branch out anywhere else while it is pinned.
RELEASE_BRANCH = "main"
RELEASE_ROOT_ENV = "WORKBENCH_RELEASE_ROOT"

HOST_NAMES = ("agents", "claude", "codex", "hermes")

# Hosts whose home directory is set by an environment variable instead of
# ~/.{host}. Falls back to ~/.{host} when the variable is unset or empty.
HOST_HOME_ENV = {"hermes": "HERMES_HOME"}

# Extra path segments under <host home>/skills for a host's links. Hermes
# groups skills by directory in its index, so workbench links land in their
# own "workbench" category and can be audited or swept in one pass.
HOST_SKILLS_SUBPATH = {"hermes": ("workbench",)}

EXIT_OK = 0
EXIT_USAGE = 1
EXIT_CONFLICT = 2

IS_WINDOWS = os.name == "nt"


def abspath_nofollow(path: Path) -> Path:
    """Absolute path without following a final-component junction/symlink."""
    expanded = path.expanduser()
    if not expanded.is_absolute():
        expanded = Path.cwd() / expanded
    # os.path.abspath does not follow the last component's reparse on Windows
    # the same way Path.resolve() does for an existing junction.
    return Path(os.path.abspath(os.path.normpath(str(expanded))))


def normalize_path_key(path: Path) -> str:
    """Stable path comparison across \\?\\ prefixes, case (Win), and separators."""
    text = str(path)
    if text.startswith("\\\\?\\"):
        text = text[4:]
    elif text.startswith("//?/"):
        text = text[4:]
    # realpath follows links — avoid for link identity. Use abspath + normcase.
    return os.path.normcase(os.path.abspath(os.path.normpath(text)))


def same_path(a: Path, b: Path) -> bool:
    return normalize_path_key(a) == normalize_path_key(b)


def resolve_release_root(workbench: Optional[Path] = None) -> Optional[Path]:
    """Locate the dedicated release checkout, or None when absent.

    Order: ``WORKBENCH_RELEASE_ROOT`` env var > the worktree that has
    ``RELEASE_BRANCH`` checked out. Returns the worktree root (not skills/).
    """
    env_value = (os.environ.get(RELEASE_ROOT_ENV) or "").strip()
    if env_value:
        candidate = abspath_nofollow(Path(env_value))
        return candidate if (candidate / "skills").is_dir() else None

    repo = workbench or WORKBENCH_ROOT
    try:
        result = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None

    current: Optional[Path] = None
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            current = abspath_nofollow(Path(line[len("worktree "):].strip()))
        elif line.startswith("branch ") and current is not None:
            branch = line[len("branch "):].strip()
            if branch == f"refs/heads/{RELEASE_BRANCH}":
                return current if (current / "skills").is_dir() else None
    return None


def sync_release(release_root: Path) -> Dict[str, Any]:
    """Fast-forward the release checkout to its upstream. Never rewrites work.

    A failure here is reported but does not block linking — an offline install
    from a slightly stale release tree beats no install at all.
    """
    info: Dict[str, Any] = {"synced": False, "message": None}
    try:
        fetch = subprocess.run(
            ["git", "fetch", "origin", RELEASE_BRANCH, "--quiet"],
            cwd=str(release_root), capture_output=True, text=True, timeout=120,
        )
        if fetch.returncode != 0:
            info["message"] = f"fetch failed: {(fetch.stderr or '').strip()[:160]}"
            return info
        # --ff-only: a diverged release tree is a problem to look at, not to
        # paper over with a merge commit nobody asked for.
        merge = subprocess.run(
            ["git", "merge", "--ff-only", f"origin/{RELEASE_BRANCH}"],
            cwd=str(release_root), capture_output=True, text=True, timeout=60,
        )
        if merge.returncode != 0:
            info["message"] = f"not fast-forwardable: {(merge.stderr or merge.stdout or '').strip()[:160]}"
            return info
    except (OSError, subprocess.SubprocessError) as exc:
        info["message"] = f"sync skipped: {exc}"
        return info
    info["synced"] = True
    return info


def host_skills_dir(host: str, *, home: Optional[Path] = None) -> Path:
    """Resolve a host's skills directory.

    Precedence for the host home: explicit *home* (test override) >
    HOST_HOME_ENV variable > ~/.{host}. HOST_SKILLS_SUBPATH is appended
    under the host's ``skills`` directory.
    """
    host = host.lower()
    if host not in HOST_NAMES:
        raise ValueError(f"unknown host: {host}")
    if home is not None:
        base = home / f".{host}"
    else:
        env_name = HOST_HOME_ENV.get(host)
        env_value = (os.environ.get(env_name) or "").strip() if env_name else ""
        base = Path(env_value) if env_value else Path.home() / f".{host}"
    return abspath_nofollow(base.joinpath("skills", *HOST_SKILLS_SUBPATH.get(host, ())))


def is_link(path: Path) -> bool:
    """True for symlink (Unix/macOS/Win) or directory junction (Windows)."""
    try:
        if path.is_symlink():
            return True
    except OSError:
        pass
    if not IS_WINDOWS:
        return False
    # Windows junctions are reparse points but often not pathlib symlinks.
    try:
        st = path.lstat()
    except OSError:
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & reparse)


def link_target(path: Path) -> Optional[Path]:
    """Best-effort absolute target of a junction/symlink."""
    if not is_link(path):
        return None
    try:
        target = path.readlink()
        if not target.is_absolute():
            target = path.parent / target
        return abspath_nofollow(target)
    except OSError:
        pass
    if IS_WINDOWS:
        try:
            # Last resort: resolve follows the reparse point.
            return abspath_nofollow(path.resolve())
        except OSError:
            return None
    return None


def remove_link(path: Path) -> None:
    """Remove a junction/symlink without deleting the target tree."""
    if IS_WINDOWS:
        # rmdir removes a directory junction; does not delete target contents.
        result = subprocess.run(
            ["cmd", "/c", "rmdir", str(path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            # Directory symlink may need unlink semantics.
            try:
                path.unlink()
                return
            except OSError as exc:
                detail = (result.stderr or result.stdout or str(exc)).strip()
                raise OSError(f"failed to remove link {path}: {detail}") from exc
        return
    # Unix/macOS: unlink the symlink node only.
    path.unlink()


def create_dir_link(source: Path, destination: Path) -> None:
    """Create host link: junction on Windows, directory symlink on Unix/macOS."""
    source = Path(os.path.abspath(str(source.resolve())))
    destination = abspath_nofollow(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or is_link(destination):
        raise FileExistsError(str(destination))

    if IS_WINDOWS:
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(destination), str(source)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise OSError(
                f"mklink /J failed: "
                f"{(result.stderr or result.stdout or str(result.returncode)).strip()}"
            )
        return

    # Relative targets break if the host cwd differs; always absolute on Unix.
    os.symlink(str(source), str(destination), target_is_directory=True)


def has_skill_md(directory: Path) -> bool:
    """True if *directory* contains a SKILL.md at the root or in any subdirectory.

    Walk does not follow directory symlinks/junctions. Only the exact filename
    ``SKILL.md`` counts (Agent Skills convention).
    """
    root = Path(directory)
    try:
        if not root.is_dir():
            return False
        for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
            if "SKILL.md" in filenames:
                skill_path = Path(dirpath) / "SKILL.md"
                try:
                    if skill_path.is_file():
                        return True
                except OSError:
                    continue
    except OSError:
        return False
    return False


def resolve_skill_source(skill: str, root: Optional[Path] = None) -> Path:
    """Resolve *skill* under *root* (default: workbench skills/).

    *root* may be any directory (e.g. a plugin's skills/ folder). Only the link
    is created later; nothing about the skill's own dependencies is checked.
    """
    raw = skill.strip().replace("\\", "/").lstrip("/")
    if not raw or ".." in Path(raw).parts:
        raise ValueError(f"invalid skill path: {skill}")
    root = (root or SKILLS_ROOT).resolve()
    source = (root / raw).resolve()
    try:
        source.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"skill escapes skills root: {skill}") from exc
    if not source.is_dir():
        raise FileNotFoundError(f"skill directory not found: {source}")
    if not has_skill_md(source):
        raise ValueError(
            f"not a valid skill target (no SKILL.md under tree): {source}"
        )
    return source


def list_all_skill_sources(root: Optional[Path] = None) -> List[Path]:
    """Top-level entries under *root* (default skills/) that are valid link targets.

    A directory is valid when some ``SKILL.md`` exists under it recursively
    (bundle roots with only nested skills qualify).
    """
    root = root or SKILLS_ROOT
    if not root.is_dir():
        return []
    entries: List[Path] = []
    for p in root.iterdir():
        if p.name.startswith("."):
            continue
        # Follow into real dirs; skip if entry itself is a stray file.
        try:
            if not p.is_dir():
                continue
            candidate = p.resolve() if not is_link(p) else abspath_nofollow(p)
            if has_skill_md(candidate):
                entries.append(candidate)
        except OSError:
            continue
    return sorted(entries, key=lambda p: p.name.lower())


def ensure_skills_root(
    skills_dir: Path,
    *,
    workbench_skills: Path,
) -> Dict[str, Any]:
    """Ensure skills_dir is a real directory; migrate whole-tree workbench link if needed."""
    workbench_skills = abspath_nofollow(Path(os.path.abspath(str(workbench_skills.resolve()))))
    skills_dir = abspath_nofollow(skills_dir)
    result: Dict[str, Any] = {
        "path": str(skills_dir),
        "action": "ok",
        "message": None,
        "platform": "windows" if IS_WINDOWS else "unix",
    }

    if not skills_dir.exists() and not is_link(skills_dir):
        skills_dir.mkdir(parents=True, exist_ok=True)
        result["action"] = "created"
        return result

    if is_link(skills_dir):
        target = link_target(skills_dir)
        if target is not None and same_path(target, workbench_skills):
            remove_link(skills_dir)
            if not skills_dir.exists() and not is_link(skills_dir):
                skills_dir.mkdir(parents=True, exist_ok=True)
            result["action"] = "migrated_whole_tree"
            result["message"] = f"removed whole-tree link to {workbench_skills}"
            return result
        result["action"] = "error"
        result["message"] = (
            f"{skills_dir} is a link to {target or 'unknown'}, "
            f"not this workbench skills root ({workbench_skills}); refusing to modify"
        )
        return result

    if not skills_dir.is_dir():
        result["action"] = "error"
        result["message"] = f"{skills_dir} exists and is not a directory"
        return result

    return result


def link_one(source: Path, destination: Path) -> Dict[str, Any]:
    source = Path(os.path.abspath(str(source.resolve())))
    destination = abspath_nofollow(destination)
    item: Dict[str, Any] = {
        "src": str(source),
        "dst": str(destination),
        "action": "linked",
        "message": None,
        "link_kind": "junction" if IS_WINDOWS else "symlink",
    }
    if not has_skill_md(source):
        item["action"] = "skipped"
        item["message"] = "no SKILL.md under source tree; not a valid skill target"
        return item
    if is_link(destination):
        target = link_target(destination)
        if target is not None and same_path(target, source):
            item["action"] = "skipped"
            item["message"] = "already linked"
            return item
        item["action"] = "conflict"
        item["message"] = f"destination is a link to {target or 'unknown'}"
        return item

    if destination.exists():
        item["action"] = "conflict"
        item["message"] = "destination already exists"
        return item

    try:
        create_dir_link(source, destination)
    except FileExistsError:
        item["action"] = "conflict"
        item["message"] = "destination already exists"
    except OSError as exc:
        item["action"] = "error"
        item["message"] = str(exc)
    return item


def link_skills_to_root(
    sources: Sequence[Path],
    skills_dir: Path,
    *,
    workbench_skills: Path,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    root_info = ensure_skills_root(skills_dir, workbench_skills=workbench_skills)
    if root_info["action"] == "error":
        return root_info, []

    # Use migrated/normalized path for destinations.
    root_path = Path(root_info["path"])
    results: List[Dict[str, Any]] = []
    for source in sources:
        dest = root_path / source.name
        results.append(link_one(source, dest))
    return root_info, results


def unlink_one(source: Path, destination: Path) -> Dict[str, Any]:
    """Remove a host skill link only; never deletes the workbench source tree."""
    source = Path(os.path.abspath(str(source.resolve())))
    destination = abspath_nofollow(destination)
    item: Dict[str, Any] = {
        "src": str(source),
        "dst": str(destination),
        "action": "unlinked",
        "message": None,
        "link_kind": "junction" if IS_WINDOWS else "symlink",
    }

    if not destination.exists() and not is_link(destination):
        item["action"] = "skipped"
        item["message"] = "not installed"
        return item

    if not is_link(destination):
        item["action"] = "conflict"
        item["message"] = (
            "destination is a real directory/file, not a link; "
            "refusing to delete (workbench source is never removed)"
        )
        return item

    target = link_target(destination)
    if target is not None and not same_path(target, source):
        item["action"] = "conflict"
        item["message"] = (
            f"destination is a link to {target}, not workbench source {source}; "
            "refusing to remove"
        )
        return item

    try:
        remove_link(destination)
    except OSError as exc:
        item["action"] = "error"
        item["message"] = str(exc)
        return item

    # Source must still exist; this path never deletes workbench content.
    item["message"] = "host link removed; workbench source kept"
    return item


def unlink_skills_from_root(
    sources: Sequence[Path],
    skills_dir: Path,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    skills_dir = abspath_nofollow(skills_dir)
    root_info: Dict[str, Any] = {
        "path": str(skills_dir),
        "action": "ok",
        "message": None,
        "platform": "windows" if IS_WINDOWS else "unix",
    }
    if is_link(skills_dir):
        root_info["action"] = "error"
        root_info["message"] = (
            f"{skills_dir} is still a whole-tree link; "
            "migrate to a real skills directory before unlinking individual skills"
        )
        return root_info, []
    if not skills_dir.exists():
        root_info["action"] = "ok"
        root_info["message"] = "skills dir missing; nothing to unlink"
        return root_info, [
            {
                "src": str(s),
                "dst": str(skills_dir / s.name),
                "action": "skipped",
                "message": "not installed",
                "link_kind": "junction" if IS_WINDOWS else "symlink",
            }
            for s in sources
        ]
    if not skills_dir.is_dir():
        root_info["action"] = "error"
        root_info["message"] = f"{skills_dir} is not a directory"
        return root_info, []

    results = [unlink_one(source, skills_dir / source.name) for source in sources]
    return root_info, results


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(
            "Link or unlink workbench skill directories in agent host skills/ "
            "(Windows junction, Unix/macOS symlink). Unlink never deletes workbench sources."
        ),
    )
    p.add_argument(
        "skill",
        nargs="?",
        help="Skill path under workbench skills/ (e.g. git-commit). Omit with --all or --migrate-only.",
    )
    p.add_argument(
        "--host",
        nargs="+",
        metavar="HOST",
        help=f"Host name(s): {', '.join(HOST_NAMES)}",
    )
    p.add_argument(
        "--to",
        metavar="DIR",
        help="Explicit host skills directory (instead of --host)",
    )
    p.add_argument(
        "--from",
        dest="source_root",
        metavar="DIR",
        help=(
            "Take skills from DIR instead of workbench skills/ (e.g. a plugin's "
            "skills/ folder). SKILL and --all are resolved under DIR. Only the "
            "link is created: DIR is not checked for dependencies, hooks, or "
            "sibling references, and a plugin's own install flow is bypassed."
        ),
    )
    p.add_argument(
        "--dev",
        action="store_true",
        help=(
            "Install from THIS working tree instead of the release checkout. "
            "For trying a skill you are still editing — the link breaks as soon "
            "as this tree switches to a branch without that skill."
        ),
    )
    p.add_argument(
        "--no-sync",
        action="store_true",
        help="Do not fast-forward the release checkout before linking",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help="Link/unlink every top-level directory under skills/ (or --from DIR)",
    )
    p.add_argument(
        "--unlink",
        "--uninstall",
        action="store_true",
        dest="unlink",
        help=(
            "Remove host skill link(s) only (junction/symlink). "
            "Never deletes workbench skills/ content."
        ),
    )
    p.add_argument(
        "--migrate-only",
        action="store_true",
        help="Only migrate whole-tree skills root to a real directory; do not link skills",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON summary only (still the same final object; suppresses human lines)",
    )
    p.add_argument(
        "--home",
        help=argparse.SUPPRESS,  # test override for Path.home()
    )
    return p


def eprint(*args: Any, **kwargs: Any) -> None:
    print(*args, file=sys.stderr, **kwargs)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    home = abspath_nofollow(Path(args.home)) if args.home else None

    if not args.host and not args.to:
        eprint("error: provide --host HOST [...] and/or --to DIR")
        return EXIT_USAGE
    if args.skill and args.all:
        eprint("error: pass either SKILL or --all, not both")
        return EXIT_USAGE
    if not args.skill and not args.all and not args.migrate_only:
        eprint("error: provide SKILL, --all, or --migrate-only")
        return EXIT_USAGE
    if args.migrate_only and (args.skill or args.all or args.unlink):
        eprint("error: --migrate-only cannot be combined with SKILL, --all, or --unlink")
        return EXIT_USAGE
    if args.unlink and not args.skill and not args.all:
        eprint("error: --unlink requires SKILL or --all")
        return EXIT_USAGE

    source_root = SKILLS_ROOT
    source_kind = "working-tree"
    release_info: Dict[str, Any] = {"root": None, "synced": False, "message": None}

    if args.source_root:
        if args.migrate_only:
            eprint("error: --from has no effect with --migrate-only")
            return EXIT_USAGE
        source_root = abspath_nofollow(Path(args.source_root))
        source_kind = "explicit"
        if not source_root.is_dir():
            eprint(f"error: --from directory not found: {source_root}")
            return EXIT_USAGE
    elif args.dev:
        # Explicitly opted into the unstable source; say so rather than pretend.
        source_kind = "working-tree (--dev)"
        if not args.json:
            eprint(
                "warning: --dev links into this working tree; the link breaks "
                "when it checks out a branch without that skill"
            )
    elif not args.migrate_only:
        release_root = resolve_release_root()
        if release_root is not None:
            if not args.no_sync and not args.unlink:
                release_info.update(sync_release(release_root))
                if release_info["message"] and not args.json:
                    eprint(f"warning: release sync: {release_info['message']}")
            release_info["root"] = str(release_root)
            source_root = release_root / "skills"
            source_kind = "release"
        elif not args.json:
            # Falling back is allowed, but never silently: a junction into a
            # branch-switching tree is exactly the failure this flag prevents.
            eprint(
                f"warning: no release checkout found (set {RELEASE_ROOT_ENV} or run: "
                f"git worktree add ../agent-workbench-release {RELEASE_BRANCH}); "
                "linking from this working tree instead"
            )
            source_kind = "working-tree (no release checkout)"

    targets: List[Tuple[str, Path]] = []
    if args.to:
        targets.append(("custom", abspath_nofollow(Path(args.to))))
    if args.host:
        for host in args.host:
            try:
                targets.append((host.lower(), host_skills_dir(host, home=home)))
            except ValueError as exc:
                eprint(f"error: {exc}")
                return EXIT_USAGE

    sources: List[Path] = []
    if not args.migrate_only:
        if args.all:
            sources = list_all_skill_sources(source_root)
            if not sources:
                eprint(f"error: no skill directories under {source_root}")
                return EXIT_USAGE
        else:
            try:
                sources = [resolve_skill_source(args.skill, source_root)]
            except (ValueError, FileNotFoundError) as exc:
                eprint(f"error: {exc}")
                return EXIT_USAGE

    summary: Dict[str, Any] = {
        "ok": True,
        "op": "unlink" if args.unlink else ("migrate" if args.migrate_only else "link"),
        "platform": "windows" if IS_WINDOWS else "unix",
        "link_kind": "junction" if IS_WINDOWS else "symlink",
        "workbench": str(WORKBENCH_ROOT),
        "skills_root": str(source_root),
        "source_kind": source_kind,
        "release": release_info,
        "hosts": [],
    }
    had_conflict = False
    had_error = False

    for label, skills_dir in targets:
        host_entry: Dict[str, Any] = {
            "host": label,
            "skills_dir": str(skills_dir),
            "root": None,
            "items": [],
        }
        if args.migrate_only:
            root_info = ensure_skills_root(skills_dir, workbench_skills=SKILLS_ROOT)
            host_entry["root"] = root_info
            if root_info["action"] == "error":
                had_error = True
                summary["ok"] = False
                if not args.json:
                    eprint(f"[{label}] ERROR {root_info['message']}")
            elif not args.json:
                print(f"[{label}] root {root_info['action']}: {root_info['path']}")
        elif args.unlink:
            root_info, items = unlink_skills_from_root(sources, skills_dir)
            host_entry["root"] = root_info
            host_entry["items"] = items
            if root_info["action"] == "error":
                had_error = True
                summary["ok"] = False
                if not args.json:
                    eprint(f"[{label}] ERROR {root_info['message']}")
            else:
                for item in items:
                    tag = item["action"].upper()
                    if item["action"] == "conflict":
                        had_conflict = True
                        summary["ok"] = False
                    elif item["action"] == "error":
                        had_error = True
                        summary["ok"] = False
                    if not args.json:
                        msg = f"  [{tag}] {Path(item['dst']).name}"
                        if item.get("message"):
                            msg += f" ({item['message']})"
                        print(msg)
        else:
            root_info, items = link_skills_to_root(
                sources, skills_dir, workbench_skills=SKILLS_ROOT
            )
            host_entry["root"] = root_info
            host_entry["items"] = items
            if root_info["action"] == "error":
                had_error = True
                summary["ok"] = False
                if not args.json:
                    eprint(f"[{label}] ERROR {root_info['message']}")
            else:
                if not args.json and root_info["action"] in {"created", "migrated_whole_tree"}:
                    print(f"[{label}] root {root_info['action']}: {root_info['path']}")
                for item in items:
                    tag = item["action"].upper()
                    if item["action"] == "conflict":
                        had_conflict = True
                        summary["ok"] = False
                    elif item["action"] == "error":
                        had_error = True
                        summary["ok"] = False
                    if not args.json:
                        msg = f"  [{tag}] {Path(item['dst']).name} -> {item['src']}"
                        if item.get("message"):
                            msg += f" ({item['message']})"
                        print(msg)
        summary["hosts"].append(host_entry)

    print(json.dumps(summary, ensure_ascii=False))

    if had_error:
        return EXIT_USAGE
    if had_conflict:
        return EXIT_CONFLICT
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
