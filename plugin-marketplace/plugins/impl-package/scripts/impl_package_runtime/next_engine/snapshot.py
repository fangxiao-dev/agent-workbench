"""Snapshot construction from a package reader."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

from .config import (
    ACTIVE_TRAIL_NAME,
    _unknown_fact_key_notice,
)
from impl_package_runtime.admission import _event_kind
from impl_package_runtime.evidence_facts import _git_result
from .inputs import _state_from_model, _state_ticket_errors, _tickets_from_model
from .models import (
    CompactionPressureResult,
    FileView,
    FindingsView,
    GateView,
    IntakeView,
    Snapshot,
    StateView,
    TrailView,
)
from .package import PackageReader
from .trail_gate import _gate_from_state, _parse_findings, _parse_trail

def _active_trail_relative_path(attempt_id: str) -> str:
    """Return the active trail path; archived rows are loaded beside it."""
    return f"execution/{attempt_id}/{ACTIVE_TRAIL_NAME}"


def _read_attempt_trail(reader: PackageReader, attempt_id: str) -> FileView:
    active = _active_trail_relative_path(attempt_id)
    if reader.commit is None:
        directory = reader.package / "execution" / attempt_id
        archives = sorted(directory.glob("trail.[0-9][0-9][0-9].jsonl")) if directory.is_dir() else []
        relatives = [path.relative_to(reader.package).as_posix() for path in archives]
    else:
        assert reader.repo is not None and reader.package_rel is not None
        prefix = (reader.package_rel / "execution" / attempt_id).as_posix().rstrip("/") + "/"
        code, output, _ = _git_result(reader.repo, "ls-tree", "-r", "--name-only", reader.commit, "--", prefix)
        relatives = []
        if code == 0:
            for line in output.splitlines():
                path = PurePosixPath(line.strip())
                if re.fullmatch(r"trail\.\d{3}\.jsonl", path.name):
                    relatives.append(path.relative_to(reader.package_rel).as_posix())
            relatives.sort()
    relatives.append(active)
    views = [reader.read(relative) for relative in relatives]
    errors = [f"{relative}: {view.error}" for relative, view in zip(relatives, views) if view.error]
    lines: list[str] = []
    line_sources: list[tuple[str, int]] = []
    for relative, view in zip(relatives, views):
        if view.text is None:
            continue
        for number, line in enumerate(view.text.splitlines(), 1):
            if relative == active:
                lines.append(line)
                line_sources.append((relative, number))
                continue
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                lines.append(line)
                line_sources.append((relative, number))
                continue
            if isinstance(row, dict) and (
                _event_kind(row) in {"dispatch", "worker-return"}
                or (
                    _event_kind(row) == "fact"
                    and row.get("key") == "review.dispatch_pending"
                )
            ):
                lines.append(line)
                line_sources.append((relative, number))
    text = ("\n".join(lines) + ("\n" if lines else "")) if lines else None
    return FileView(
        active,
        text,
        "; ".join(errors) if errors else None,
        line_sources=line_sources,
    )


def _intake_candidates() -> tuple[str, ...]:
    return (
        ".impl-package/intake.jsonl",
        ".impl-package/intake-queue.jsonl",
        ".impl-package/intake.json",
        "execution/intake.jsonl",
        "execution/intake-queue.jsonl",
        "execution/intake.json",
        "intake.jsonl",
        "intake.json",
    )


def _intake_directory_candidates() -> tuple[str, ...]:
    return (
        ".impl-package/intake",
        ".impl-package/intake-queue",
        "execution/intake",
        "execution/intake-queue",
        "intake",
        "intake-queue",
    )


def _parse_intake(reader: PackageReader) -> IntakeView:
    for relative in _intake_candidates():
        view = reader.read(relative)
        if not view.present:
            continue
        if view.error:
            return IntakeView(True, None, relative, view.error)
        assert view.text is not None
        if not view.text.strip():
            return IntakeView(True, False, relative)
        try:
            value = json.loads(view.text)
            if isinstance(value, list):
                return IntakeView(True, bool(value), relative)
            if isinstance(value, dict):
                items = value.get("items", value.get("queue"))
                if isinstance(items, list):
                    return IntakeView(True, bool(items), relative)
        except json.JSONDecodeError:
            pass
        return IntakeView(True, bool([line for line in view.text.splitlines() if line.strip()]), relative)
    for relative in _intake_directory_candidates():
        entries = reader.directory_has_entries(relative)
        if entries is not None:
            return IntakeView(True, entries, relative)
    return IntakeView(False, None)


def _build_snapshot(
    reader: PackageReader,
    compaction_pressure: CompactionPressureResult | None = None,
) -> Snapshot:
    warnings = list(reader.warnings)
    model: Any = None
    model_error: str | None = None
    try:
        model = reader.load_model()
    except Exception as exc:
        model_error = f"package model 加载失败：{exc}"
    if model is None:
        state = StateView(None, False, model_error, None, [])
        tickets = {}
        gate = GateView(False, None, None, error=model_error)
        findings = FindingsView(False, "", [], error=model_error)
        if model_error:
            warnings.append(model_error)
    else:
        state = _state_from_model(model)
        tickets = _tickets_from_model(model)
        state_errors = _state_ticket_errors(state, tickets)
        if state_errors:
            state.valid = False
            state.error = "; ".join(state_errors)
            warnings.extend(state_errors)
        gate = _gate_from_state(state)
        if gate.error:
            warnings.append(gate.error)
        findings = _parse_findings(model)
        if findings.error:
            warnings.append(findings.error)

    attempt_id = state.attempt_id
    trail = TrailView(False, [])
    if attempt_id:
        trail = _parse_trail(_read_attempt_trail(reader, attempt_id))
        if trail.error:
            warnings.append(trail.error)
        if trail.unknown_fact_keys:
            warnings.append(_unknown_fact_key_notice(trail.unknown_fact_keys))
    intake = _parse_intake(reader)
    if intake.error:
        warnings.append(intake.error)
    return Snapshot(
        package=reader.package,
        reader=reader,
        state=state,
        tickets=tickets,
        trail=trail,
        gate=gate,
        findings=findings,
        intake=intake,
        compaction_pressure=compaction_pressure,
        head=reader.head(),
        warnings=warnings,
        model=model,
    )
