#!/usr/bin/env python3
"""Create and update the canonical do-review ledger in the user temp folder."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath


LEDGER_NAME = re.compile(r"^\d{10}-[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{7}\.md$")
ATTEMPT_ID = re.compile(r"(?:initial|[A-Za-z0-9][A-Za-z0-9_-]{0,79})")
REVIEW_HOME_PREFIX = "review-home:"


class ReviewRunError(ValueError):
    """The requested immutable review run cannot be created safely."""


def review_home() -> Path:
    """Root for review artifacts outside the package. Every worktree of one repo resolves to one subdirectory."""
    override = os.environ.get("IMPL_PACKAGE_REVIEW_HOME")
    if override:
        candidate = Path(override)
        if candidate.is_absolute():
            return candidate.resolve()
        # Relative overrides would make the directory depend on the caller's cwd.
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return (base / "impl-package" / "reviews").resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "impl-package" / "reviews").resolve()
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".local" / "state"
    return (base / "impl-package" / "reviews").resolve()


def review_home_ref(path: Path) -> str:
    """`review-home:<relative>` keeps state and trail free of machine-specific absolute paths."""
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(review_home().resolve())
    except ValueError as error:
        raise ReviewRunError(f"path is outside the review home: {resolved}") from error
    return REVIEW_HOME_PREFIX + relative.as_posix()


def resolve_review_home_ref(value: str) -> Path | None:
    prefix, separator, relative = value.partition(":")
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
        raise ReviewRunError(f"review-home path must be relative without '..': {value!r}")
    return review_home() / Path(*posix.parts)


def _git_common_dir(repo: Path) -> Path:
    common = Path(git_output(repo, "rev-parse", "--git-common-dir"))
    return (common if common.is_absolute() else repo / common).resolve()


def _repo_identity(repo: Path) -> tuple[str, str]:
    """(main repo directory name, hash prefix): identical for every worktree of one repository."""
    common = _git_common_dir(repo)
    name = common.parent.name if common.name == ".git" else common.name
    return name, hashlib.sha256(str(common).encode("utf-8")).hexdigest()[:8]


def package_attempt_id(package: Path) -> tuple[Path, str]:
    root = package.resolve()
    if not root.is_dir():
        raise ReviewRunError(f"package path is not a directory: {root}")
    state_path = root / ".impl-package" / "state.json"
    resolved_state = state_path.resolve()
    try:
        resolved_state.relative_to(root)
    except ValueError as error:
        raise ReviewRunError("package state path escapes package") from error
    try:
        state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ReviewRunError(f"cannot read package current Attempt from {state_path}: {error}") from error
    attempt = state.get("attempt") if isinstance(state, dict) else None
    attempt_id = attempt.get("id") if isinstance(attempt, dict) else None
    if not isinstance(attempt_id, str) or ATTEMPT_ID.fullmatch(attempt_id) is None:
        raise ReviewRunError("package state must contain a valid current attempt id")
    return root, attempt_id


def package_review_directory(package: Path) -> tuple[Path, str, Path]:
    root, attempt_id = package_attempt_id(package)
    repo = resolve_repo_root(root)
    repo_name, repo_hash = _repo_identity(repo)
    relative = root.relative_to(repo).as_posix()
    package_hash = hashlib.sha256(relative.encode("utf-8")).hexdigest()[:8]
    directory = review_home() / f"{repo_name}-{repo_hash}" / f"{package_hash}-{root.name}" / attempt_id
    if not directory.resolve().is_relative_to(review_home().resolve()):
        raise ReviewRunError("package review directory escapes review home")
    return root, attempt_id, directory


TICKET_DIR_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")


def report_directory(package: Path, ticket: str) -> Path:
    """`review_home()/<repo>-<hash>/<packageId>/<ticket|package>/`: where review reports for one ticket live.

    Reuses `_repo_identity`, so every worktree of one repository resolves to the same directory.
    """
    if TICKET_DIR_NAME.fullmatch(ticket) is None:
        raise ReviewRunError(f"invalid ticket directory name: {ticket!r}")
    root = package.resolve()
    repo_name, repo_hash = _repo_identity(resolve_repo_root(root))
    directory = review_home() / f"{repo_name}-{repo_hash}" / root.name / ticket
    if not directory.resolve().is_relative_to(review_home().resolve()):
        raise ReviewRunError("report directory escapes review home")
    return directory


def _header_value(content: str, field: str) -> str | None:
    header = re.split(r"(?m)^## ", content, maxsplit=1)[0]
    match = re.search(rf"^- {re.escape(field)}: `(.*)`[ \t]*$", header, re.MULTILINE)
    return match.group(1).strip() if match else None


def ledger_header_value(path: Path, field: str) -> str | None:
    return _header_value(path.read_text(encoding="utf-8-sig"), field)


def ledger_package(path: Path) -> Path | None:
    value = ledger_header_value(path, "Package")
    return Path(value).expanduser().resolve() if value else None


def ledger_tickets(path: Path) -> list[str]:
    value = ledger_header_value(path, "Tickets") or ""
    return [ticket.strip() for ticket in value.split(",") if ticket.strip()]


def is_terminal_ledger(path: Path) -> bool:
    return path.is_file() and ledger_header_value(path, "Terminal") == "true"


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not slug:
        raise ValueError("slug must contain at least one ASCII letter or digit")
    return slug


def _ledger_candidate(value: str) -> Path:
    external = resolve_review_home_ref(value)
    return (external or Path(value)).resolve()


def validate_ledger_path(value: str, package: Path | None = None) -> Path:
    """Only the current package Attempt's external review directory is valid."""
    external = resolve_review_home_ref(value)
    candidate = external.resolve() if external is not None else _ledger_candidate(value)
    if package is None:
        if not candidate.is_relative_to(review_home()) or not LEDGER_NAME.fullmatch(candidate.name):
            raise ValueError(f"ledger path must be in the current package Attempt's review directory: {candidate}")
        owner = ledger_package(candidate)
        if owner is None:
            raise ValueError("ledger must record `- Package: `<path>``; recreate it or pass --package")
        package = owner
    try:
        directory = package_review_directory(package)[2]
    except ReviewRunError as error:
        raise ValueError(f"ledger package cannot be resolved: {error}") from error
    if candidate.parent != directory.resolve() or not LEDGER_NAME.fullmatch(candidate.name):
        raise ValueError(
            f"ledger path must be in the current package Attempt's review directory {directory}; "
            f"if this absolute path is from an earlier review run, the review root has changed (current review home: {review_home()})."
        )
    return candidate


def run_git(repo: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=text,
        encoding="utf-8" if text else None,
        errors="replace" if text else None,
        check=False,
    )


def git_output(repo: Path, *args: str) -> str:
    result = run_git(repo, *args)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "git command failed"
        raise ReviewRunError(detail)
    return result.stdout.strip()


def resolve_repo_root(value: Path) -> Path:
    candidate = value.resolve()
    if not candidate.is_dir():
        raise ReviewRunError(f"repository path is not a directory: {candidate}")
    return Path(git_output(candidate, "rev-parse", "--show-toplevel")).resolve()


def resolve_commit(repo: Path, ref: str) -> str:
    return git_output(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")


def require_non_empty_diff(repo: Path, diff_range: str) -> None:
    result = run_git(repo, "diff", "--quiet", diff_range, "--")
    if result.returncode == 0:
        raise ReviewRunError(f"empty diff: {diff_range}")
    if result.returncode != 1:
        detail = result.stderr.strip() or result.stdout.strip() or "git diff failed"
        raise ReviewRunError(detail)


def normalize_source_path(repo: Path, value: str) -> str:
    candidate = Path(value)
    if candidate.is_absolute():
        absolute = candidate.resolve()
    else:
        absolute = Path(os.path.abspath(repo / candidate))
    try:
        relative = absolute.relative_to(repo)
    except ValueError as error:
        raise ReviewRunError(f"contract source escapes repository: {value}") from error
    git_path = relative.as_posix()
    if not git_path or git_path == ".":
        raise ReviewRunError(f"contract source does not map to a Git path: {value}")
    return git_path


def source_record(repo: Path, resolved_head: str, value: str) -> dict[str, str]:
    git_path = normalize_source_path(repo, value)
    tree = run_git(
        repo,
        "ls-tree",
        "-z",
        "--full-tree",
        resolved_head,
        "--",
        f":(literal){git_path}",
        text=False,
    )
    if tree.returncode != 0:
        detail = tree.stderr.decode("utf-8", errors="replace").strip() or "git ls-tree failed"
        raise ReviewRunError(detail)
    records = [record for record in tree.stdout.split(b"\0") if record]
    if len(records) != 1:
        raise ReviewRunError(f"contract source is not a Git blob in resolved head: {value}")
    metadata, separator, returned_path = records[0].partition(b"\t")
    if not separator:
        raise ReviewRunError(f"cannot resolve contract source in resolved head: {value}")
    fields = metadata.decode("ascii", errors="strict").split()
    if len(fields) != 3 or fields[1] != "blob" or returned_path.decode("utf-8", errors="strict") != git_path:
        raise ReviewRunError(f"contract source is not a Git blob in resolved head: {value}")
    object_id = fields[2]
    blob = run_git(repo, "cat-file", "blob", object_id, text=False)
    if blob.returncode != 0:
        detail = blob.stderr.decode("utf-8", errors="replace").strip() or "git cat-file failed"
        raise ReviewRunError(detail)
    try:
        blob.stdout.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise ReviewRunError(f"contract source is not valid UTF-8 in resolved head: {value}") from error
    return {
        "path": git_path,
        "git_object_id": object_id,
        "sha256": hashlib.sha256(blob.stdout).hexdigest(),
    }


def prepare_review_run(args: argparse.Namespace) -> dict[str, object]:
    repo = resolve_repo_root(args.repo_root or args.package)
    resolved_base = resolve_commit(repo, args.base)
    resolved_head = resolve_commit(repo, args.head)
    diff_range = f"{resolved_base}...{resolved_head}"
    require_non_empty_diff(repo, diff_range)
    sources = [source_record(repo, resolved_head, value) for value in args.source]
    return {
        "resolved_base_sha": resolved_base,
        "resolved_head_sha": resolved_head,
        "diff_range": diff_range,
        "contract_sources": sources,
    }


def create(args: argparse.Namespace) -> int:
    if args.package is None:
        raise ValueError("--package is required; review ledgers live in the package-external review directory")
    package = args.package.resolve()
    review_run = prepare_review_run(args)
    if not args.ticket:
        raise ValueError("--ticket is required; the ledger header records the tickets review evidence will cover")
    if args.topic is not None:
        if not args.topic.strip() or "`" in args.topic or len(("x" + args.topic + "x").splitlines()) != 1:
            raise ValueError("--topic must be non-empty and cannot contain newlines or backticks")
        if len(set(args.ticket)) < 2:
            raise ValueError("--topic requires at least two distinct --ticket values")
    slug = slugify(args.ticket[0])
    resolved_head = str(review_run["resolved_head_sha"])
    short_sha = resolved_head[:7]
    timestamp = args.timestamp or datetime.now().strftime("%y%m%d%H%M")
    if not re.fullmatch(r"\d{10}", timestamp):
        raise ValueError("timestamp must use YYMMDDHHMM")
    package, _attempt, directory = package_review_directory(package)
    package_line = f"- Package: `{package}`\n"
    path = directory / f"{timestamp}-{slug}-{short_sha}.md"
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing ledger: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path = validate_ledger_path(str(path), package)
    ledger_ref = review_home_ref(path)
    tickets = ", ".join(args.ticket or [])
    terminal_line = "- Terminal: `true`\n" if args.terminal else ""
    topic_line = f"- Topic: `{args.topic.strip()}`\n" if args.topic is not None else ""
    contract_sources = json.dumps(review_run["contract_sources"], ensure_ascii=False, indent=2)
    content = f"""# do-review canonical ledger

- Ledger path: `{ledger_ref}`
{package_line}- Tickets: `{tickets}`
{terminal_line}{topic_line}- Review slug: `{slug}`
- Created at (local): `{datetime.now().astimezone().isoformat(timespec='seconds')}`
- Resolved base SHA: `{review_run['resolved_base_sha']}`
- Resolved head SHA: `{resolved_head}`
- Diff range: `{review_run['diff_range']}`
- Mode: `{args.mode or 'Loop'}`
- Round cap: `{args.round_cap or '5'}`
- Review phase: `pending`
- Safety applicability / evidence / coverage: `pending`
- Architecture applicability / evidence / coverage: `pending`
- Owner: `main-session`
- Status: `in-progress`

## Immutable contract sources

```json
{contract_sources}
```

## Track lifecycle

| Track | State | Review group / rounds used | Converged by (fresh-group round) | Reactivation reason |
| --- | --- | --- | --- | --- |

- The main session initializes this table before Round 1. It is required only for `Loop` mode; `N rounds` and `Closure verification` keep every selected track active.

## Review rounds

| Round | Track verdicts | New accepted | Convergence note |
| --- | --- | --- | --- |

## Known findings ledger

| ID | Title | Severity | Classification | Source | Status | Evidence | Main-session decision |
| --- | --- | --- | --- | --- | --- | --- | --- |

## Verification and decisions

- Stop reason: `pending`
"""
    created = False
    try:
        with path.open("x", encoding="utf-8", newline="\n") as ledger:
            created = True
            ledger.write(content)
    except OSError:
        if created:
            path.unlink(missing_ok=True)
        raise
    output = {"ledgerPath": str(path), "ledgerRef": ledger_ref, **review_run,
              "state": "no-group", "next": _first_open_command(path, args.terminal, args.topic is not None), "alternatives": []}
    print(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _first_open_command(ledger: Path, terminal: bool, topic: bool = False) -> str:
    return " ".join([f'"{Path(sys.executable).as_posix()}"',
                     f'"{Path(__file__).with_name("review_rounds.py").as_posix()}"',
                     "open", "--ledger", f'"{ledger.as_posix()}"',
                     *(["--phase", "topic"] if topic else ["--phase", "terminal-final"] if terminal else []),
                     '--track', '"Track A"', *([] if topic else ['--track', '"Track C"'])])


def write(args: argparse.Namespace) -> int:
    path = validate_ledger_path(args.ledger, args.package)
    content = sys.stdin.read()
    if not content.strip():
        raise ValueError("refusing to write an empty ledger")
    original = path.read_text(encoding="utf-8-sig")
    for field in ("Topic", "Terminal"):
        if _header_value(original, field) != _header_value(content, field):
            raise ValueError(f"refusing to add, change, or remove the {field} header")
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content.rstrip() + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)
    if args.package and path.is_relative_to(args.package.resolve()):
        print(path.relative_to(args.package.resolve()).as_posix())
    else:
        print(path)
    return 0


def show(args: argparse.Namespace) -> int:
    path = validate_ledger_path(args.ledger, args.package)
    sys.stdout.write(path.read_text(encoding="utf-8"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    create_parser = subparsers.add_parser("create", help="create a new canonical ledger in the package review directory")
    create_parser.add_argument("--repo-root", type=Path, help="repository root; defaults to the package inside a repository")
    create_parser.add_argument("--package", type=Path, help="required: write under the package's derived external review directory")
    create_parser.add_argument("--ticket", action="append", default=[], help="owning Ticket ID; repeat as needed; the first one names the ledger")
    create_parser.add_argument("--base", required=True)
    create_parser.add_argument("--head", required=True)
    create_parser.add_argument(
        "--source",
        action="append",
        default=[],
        help="Contract source at resolved head, absolute or repository-relative; repeat as needed.",
    )
    kind = create_parser.add_mutually_exclusive_group()
    kind.add_argument("--terminal", action="store_true",
                      help="terminal review ledger: full-scope rounds default to terminal-final")
    kind.add_argument("--topic", help="cross-ticket topic; requires at least two tickets")
    create_parser.add_argument("--mode", help="defaults to Loop")
    create_parser.add_argument("--round-cap", help="defaults to 5")
    create_parser.add_argument("--timestamp", help="YYMMDDHHMM; intended for deterministic tests")
    create_parser.set_defaults(handler=create)

    write_parser = subparsers.add_parser("write", help="atomically replace an existing ledger from stdin")
    write_parser.add_argument("--package", type=Path, help="validate a package-local ledger path")
    write_parser.add_argument("--ledger", required=True)
    write_parser.set_defaults(handler=write)

    show_parser = subparsers.add_parser("show", help="read an existing ledger")
    show_parser.add_argument("--package", type=Path, help="validate a package-local ledger path")
    show_parser.add_argument("--ledger", required=True)
    show_parser.set_defaults(handler=show)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        print("改正：核对 --package/--base/--head/--source/--ticket 后重试", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
