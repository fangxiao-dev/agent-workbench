"""Attempt archive, trail ledger store, lifecycle/gate lookup and execution-record files."""

from __future__ import annotations

import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .state_core import (
    ACTIVE_TRAIL_NAME,
    ATTEMPT_ARCHIVE_PATH,
    ATTEMPT_ID_RE,
    EXECUTION_PATH,
    Lifecycle,
    STATE_PATH,
    RETIRED_DISPATCH_FIELDS,
    StateError,
    TERMINAL_VERDICTS,
    TICKET_STATES,
    TRAIL_ARCHIVE_RE,
    TRAIL_COMMON_FIELDS,
    _load_json,
    _read,
    _repo_root,
    _run_git,
    _validate_commit,
    _write_json,
    _write_text,
)


def _attempt_archive_path(package: Path, attempt: str) -> Path:
    if ATTEMPT_ID_RE.fullmatch(attempt) is None:
        raise StateError(f"invalid Attempt ID: {attempt!r}")
    return package / ATTEMPT_ARCHIVE_PATH / f"{attempt}.json"


def _ticket_snapshot(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        raise StateError("Attempt Ticket snapshot must be an object")
    snapshot: dict[str, dict[str, Any]] = {}
    for ticket_id, row in value.items():
        if not isinstance(ticket_id, str) or not ticket_id or not isinstance(row, dict):
            raise StateError("Attempt Ticket snapshot contains an invalid Ticket")
        if row.get("state") not in TICKET_STATES:
            raise StateError(f"Attempt Ticket snapshot has invalid state for {ticket_id}")
        snapshot[ticket_id] = json.loads(json.dumps(row, ensure_ascii=False))
    return snapshot


def _write_attempt_archive(package: Path, attempt: str, tickets: Any) -> bool:
    payload = {"attempt": attempt, "tickets": _ticket_snapshot(tickets)}
    path = _attempt_archive_path(package, attempt)
    if path.is_file():
        if _load_json(path) != payload:
            raise StateError(f"attempt archive conflict: {attempt}")
        return False
    _write_json(path, payload)
    return True


def _trail_path(package: Path, attempt: str) -> Path:
    return package / EXECUTION_PATH / attempt / ACTIVE_TRAIL_NAME


def _trail_identity(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in {"seq", "ts"}}


@contextmanager
def _trail_append_lock(path: Path):
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        locked = False
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            locked = True
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            locked = True
        try:
            yield
        finally:
            if locked:
                if os.name == "nt":
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _trail_next_seq(path: Path) -> int:
    maximum = 0
    sources = [path]
    if path.parent.is_dir():
        sources.extend(
            candidate
            for candidate in path.parent.iterdir()
            if candidate.is_file() and TRAIL_ARCHIVE_RE.fullmatch(candidate.name)
        )
    for source in sources:
        if not source.exists():
            continue
        for line in source.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and isinstance(row.get("seq"), int) and not isinstance(row.get("seq"), bool):
                maximum = max(maximum, row["seq"])
    return maximum + 1


def _append_trail(package: Path, attempt: str, event: dict[str, Any]) -> bool:
    path = _trail_path(package, attempt)
    with _trail_append_lock(path):
        repo = _repo_root(package)
        head = _run_git(repo, "rev-parse", "HEAD")
        row = {
            "v": 1,
            "seq": _trail_next_seq(path),
            "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            **event,
            "head": head,
        }
        if path.exists():
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                if not line.strip():
                    continue
                try:
                    previous = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(previous, dict) and _trail_identity(previous) == _trail_identity(row):
                    return False
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return True


def _best_effort_trail(package: Path, attempt: str, event: dict[str, Any]) -> None:
    try:
        _append_trail(package, attempt, event)
    except Exception as exc:  # trail is observational; state remains authoritative
        print(
            f"warning: state mutation committed but trail append failed ({event.get('kind', 'event')}): {exc}",
            file=sys.stderr,
        )


def _best_effort_result(package: Path, attempt: str, event: dict[str, Any]) -> None:
    try:
        event = {"kind": "result", **event}
        if any(row.get("kind") == "result" and _same_event(row, event) for row in _active_trail_rows(package, attempt)):
            return
        _append_trail(package, attempt, event)
    except Exception as exc:  # trail is observational; state remains authoritative
        print(f"warning: state mutation committed but trail append failed (result): {exc}", file=sys.stderr)


def _next_trail_archive(path: Path) -> Path:
    maximum = 0
    if path.parent.is_dir():
        for candidate in path.parent.iterdir():
            match = TRAIL_ARCHIVE_RE.fullmatch(candidate.name)
            if match and candidate.is_file():
                maximum = max(maximum, int(match.group(1)))
    if maximum >= 999:
        raise StateError("trail archive sequence exhausted at trail.999.jsonl")
    return path.with_name(f"trail.{maximum + 1:03d}.jsonl")


def _rotate_trail(package: Path, attempt: str) -> Path | None:
    path = _trail_path(package, attempt)
    with _trail_append_lock(path):
        if not path.exists():
            _write_text(path, "")
            return None
        if not path.is_file():
            raise StateError(f"active trail is not a file: {path}")
        archive = _next_trail_archive(path)
        if archive.exists():
            raise StateError(f"trail archive already exists: {archive}")
        path.replace(archive)
        _write_text(path, "")
        return archive


def _best_effort_trail_rotation(package: Path, attempt: str) -> None:
    try:
        _rotate_trail(package, attempt)
    except Exception as exc:  # state is authoritative; rotation is observational
        print(
            f"warning: state mutation committed but trail rotation failed: {exc}",
            file=sys.stderr,
        )


def _valid_successor(package: Path, successor: Any, identifier: str, attempt: str, ticket_ids: set[str]) -> bool:
    """Successor is a same-Attempt Ticket ID, or `<attempt>/<ticket>` naming another Attempt's Ticket."""
    if not isinstance(successor, str):
        return False
    if "/" not in successor:
        return successor in ticket_ids and successor != identifier
    other, _, ticket = successor.partition("/")
    if other == attempt:
        return ticket in ticket_ids and ticket != identifier
    if ATTEMPT_ID_RE.fullmatch(other) is None or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ticket) is None:
        return False
    # The other Attempt may not exist yet (successor planned in the next Attempt); only check when its tickets are readable.
    archive = _attempt_archive_path(package, other)
    if archive.is_file():
        try:
            return ticket in _load_json(archive).get("tickets", {})
        except (StateError, AttributeError):
            return False
    return True


def _gate_from_state(state: Any, attempt: str) -> dict[str, Any] | None:
    if not isinstance(state, dict):
        return None
    history = state.get("attemptHistory")
    if not isinstance(history, list):
        return None
    row = next((item for item in history if isinstance(item, dict) and item.get("id") == attempt), None)
    gate = row.get("gate") if isinstance(row, dict) else None
    return gate if isinstance(gate, dict) else None


def _lifecycle_from_state(state: Any, attempt: str) -> Lifecycle:
    gate = _gate_from_state(state, attempt)
    if gate and gate.get("verdict") in TERMINAL_VERDICTS:
        return Lifecycle(attempt, "frozen", gate)
    return Lifecycle(attempt, "active", gate)


def _lifecycle(package: Path, attempt: str, repo: Path | None = None) -> Lifecycle:
    del repo
    path = package / STATE_PATH
    state = _load_json(path) if path.is_file() else None
    return _lifecycle_from_state(state, attempt)


def _approve_ticket(package: Path, document: dict[str, Any]) -> None:
    """Publish a Draft Ticket YAML once; runtime state never projects into it."""
    if document.get("publicationStatus") == "approved":
        return
    path = package / document["path"]
    text = _read(path)
    updated, count = re.subn(
        r"(?m)^(publicationStatus:[ \t]*)(['\"]?)draft\2([ \t]*(?:#.*)?)$",
        lambda match: f"{match.group(1)}{match.group(2)}approved{match.group(2)}{match.group(3)}",
        text,
        count=1,
    )
    if count != 1:
        raise StateError(f"Ticket {document.get('id')} YAML is missing a top-level publicationStatus: draft line")
    _write_text(path, updated)
    document["publicationStatus"] = "approved"


def _execution_record_path(package: Path, attempt: str) -> Path:
    return package / EXECUTION_PATH / attempt / "execution-record.jsonl"


def _ensure_execution_record(package: Path, attempt: str) -> Path:
    path = _execution_record_path(package, attempt)
    if not path.exists():
        _write_text(path, "")
    return path


def _read_execution_records(package: Path, attempt: str, *, strict: bool = True) -> list[dict[str, Any]]:
    """Read and validate execution/<attempt>/execution-record.jsonl (schema + contiguous id/seq)."""
    from . import package_model

    path = _execution_record_path(package, attempt)
    if not path.is_file():
        return []
    label = f"execution/{attempt}/execution-record.jsonl"
    records: list[dict[str, Any]] = []
    problems: list[str] = []
    expected_seq = 1
    for lineno, line in enumerate(_read(path).splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(f"{label}:{lineno}: invalid JSON: {exc.msg}")
            expected_seq += 1
            continue
        messages = package_model.validate_schema(record, "execution-record.schema.json", label)
        if messages:
            problems.extend(f"{label}:{lineno}: {message.split(':', 1)[-1].strip()}" for message in messages)
            expected_seq += 1
            continue
        if record.get("id") != f"{attempt}-ER-{expected_seq}":
            problems.append(f"{label}:{lineno}: id: expected {attempt}-ER-{expected_seq}")
        if record.get("seq") != expected_seq:
            problems.append(f"{label}:{lineno}: seq: expected {expected_seq}")
        records.append(record)
        expected_seq += 1
    if strict and problems:
        raise StateError("invalid execution record:\n" + "\n".join(problems))
    return records


def _append_execution_record(package: Path, attempt: str, record: dict[str, Any]) -> None:
    path = _ensure_execution_record(package, attempt)
    payload = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def _trail_text_field(event: dict[str, Any], field: str, kind: str) -> None:
    value = event.get(field)
    if not isinstance(value, str) or not value.strip():
        raise StateError(f"trail {kind} requires a non-empty {field}")


def _active_trail_rows(package: Path, attempt: str) -> list[dict[str, Any]]:
    path = _trail_path(package, attempt)
    rows: list[dict[str, Any]] = []
    sources = sorted(path.parent.glob("trail.[0-9][0-9][0-9].jsonl")) if path.parent.is_dir() else []
    sources.append(path)
    for source in sources:
        if not source.is_file():
            continue
        for number, line in enumerate(source.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise StateError(
                    f"trail 记录损坏：{source} 第 {number} 行不是合法 JSON（{exc.msg}）；"
                    "请修复该行 JSON 或从版本备份恢复后重试，不要绕过 trail 检查直接派发"
                ) from exc
            if not isinstance(row, dict):
                raise StateError(
                    f"trail 记录损坏：{source} 第 {number} 行不是 JSON object；"
                    "请修复该行或从版本备份恢复后重试"
                )
            rows.append(row)
    return rows


def _same_event(existing: dict[str, Any], event: dict[str, Any]) -> bool:
    automatic = TRAIL_COMMON_FIELDS | RETIRED_DISPATCH_FIELDS
    return (
        {key: value for key, value in existing.items() if key not in automatic}
        == {key: value for key, value in event.items() if key not in automatic}
    )
