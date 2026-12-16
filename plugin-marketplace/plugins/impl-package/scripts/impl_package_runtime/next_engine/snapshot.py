"""Snapshot construction from the validated 3.7 package model, trail and Git HEAD."""

from __future__ import annotations

import json
from typing import Any

from impl_package_runtime.admission import _event_kind
from .config import ACTIVE_TRAIL_NAME, FACT_KEYS, LEGACY_FACT_KEYS, _unknown_fact_key_notice
from .models import (
    GateView,
    Snapshot,
    StateView,
    TrailFact,
    TrailView,
)
from .package import PackageReader


def _canonical_fact_key(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _read_trail(reader: PackageReader, attempt_id: str) -> TrailView:
    active = f"execution/{attempt_id}/{ACTIVE_TRAIL_NAME}"
    directory = reader.package / "execution" / attempt_id
    archives = sorted(directory.glob("trail.[0-9][0-9][0-9].jsonl")) if directory.is_dir() else []
    relatives = [path.relative_to(reader.package).as_posix() for path in archives] + [active]
    rows: list[dict[str, Any]] = []
    facts: list[TrailFact] = []
    errors: list[str] = []
    read_errors: list[str] = []
    unknown_fact_keys: set[str] = set()
    present = False

    def add_fact(key: Any, value: Any, ts: Any, subject: str | None, seq: Any, where: str) -> None:
        canonical = _canonical_fact_key(key)
        if canonical is None:
            errors.append(f"{where} fact 缺少非空 key")
            return
        if canonical not in FACT_KEYS | LEGACY_FACT_KEYS:
            unknown_fact_keys.add(str(key))
            return
        if ts is not None and not isinstance(ts, str):
            errors.append(f"{where} fact ts 不是字符串")
            ts = None
        facts.append(TrailFact(
            key=canonical,
            value=value,
            subject=subject,
            ts=ts.strip() if isinstance(ts, str) and ts.strip() else None,
            seq=seq,
            row_index=len(rows),
        ))

    for relative in relatives:
        view = reader.read(relative)
        if view.error:
            read_errors.append(f"{relative}: {view.error}")
            present = True
            continue
        if view.text is None:
            continue
        present = True
        for number, line in enumerate(view.text.splitlines(), 1):
            if not line.strip():
                continue
            where = f"{relative} 第 {number} 行"
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"{where} 不是合法 JSON：{exc.msg}")
                continue
            if relative != active:
                if not isinstance(value, dict):
                    continue
                if not (
                    _event_kind(value) in {"dispatch", "worker-return"}
                    or (_event_kind(value) == "fact" and value.get("key") == "review.dispatch_pending")
                ):
                    continue
            if not isinstance(value, dict):
                errors.append(f"{where} 不是 object")
                continue
            rows.append(value)
            if str(value.get("kind", "")).lower() == "fact":
                required = [name for name in ("key", "value", "ts") if name not in value]
                if required:
                    errors.append(f"{where} kind=fact 缺少字段：{', '.join(required)}")
                elif not isinstance(value.get("ts"), str) or not value["ts"].strip():
                    errors.append(f"{where} kind=fact 的 ts 必须是非空字符串")
                else:
                    subject = value.get("subject") if isinstance(value.get("subject"), str) else None
                    add_fact(value.get("key"), value.get("value"), value.get("ts"), subject, value.get("seq"), where)
    if read_errors:
        return TrailView(True, [], "; ".join(read_errors))
    if not present:
        return TrailView(False, [], None)
    # An unknown key is ignored and reported, never fatal: the trail is append-only, so
    # refusing to render would leave the package permanently unnavigable over one row
    # that cannot be taken back.
    return TrailView(
        True,
        rows,
        "; ".join(errors) if errors else None,
        facts=facts,
        unknown_fact_keys=tuple(sorted(unknown_fact_keys)),
    )


def _gate_view(model: Any, attempt_id: str | None, model_error: str | None) -> GateView:
    if model is None:
        return GateView(False, None, None, error=model_error)
    state = getattr(model, "state", None)
    gate = state.get("currentGate") if isinstance(state, dict) else None
    if not isinstance(gate, dict):
        return GateView(False, None, None, attempt_id)
    verdict = gate.get("verdict")
    if not isinstance(verdict, str) or not verdict.strip():
        return GateView(True, None, None, attempt_id, error="state Gate 记录缺少 verdict")
    comparison = gate.get("comparisonCommit")
    return GateView(True, verdict.lower(), comparison if isinstance(comparison, str) else None, attempt_id)


def _finding_ids(model: Any) -> list[str]:
    data = getattr(model, "execution_findings", None)
    if not isinstance(data, dict):
        return []
    return [
        finding["id"]
        for finding in data.get("findings", [])
        if isinstance(finding, dict) and isinstance(finding.get("id"), str)
    ]


def _build_snapshot(reader: PackageReader) -> Snapshot:
    warnings = list(reader.warnings)
    model: Any = None
    model_error: str | None = None
    try:
        model = reader.load_model()
    except Exception as exc:
        model_error = f"package model 加载失败：{exc}"
    if model is None:
        state = StateView(None, False, model_error, None, [])
        tickets: dict[str, list[tuple[str, str]]] = {}
        gate = _gate_view(None, None, model_error)
        findings: list[str] = []
        if model_error:
            warnings.append(model_error)
    else:
        raw_state = model.state
        if not isinstance(raw_state, dict):
            state = StateView(None, False, "state.json 不存在", None, [])
        else:
            attempt = raw_state.get("attempt")
            attempt_id = attempt["id"] if isinstance(attempt, dict) and isinstance(attempt.get("id"), str) else None
            ticket_ids = sorted(str(identifier) for identifier in raw_state.get("tickets", {}))
            state = StateView(raw_state, True, None, attempt_id, ticket_ids)
        tickets = {identifier: list(dependencies) for identifier, dependencies in model.dependencies.items()}
        gate = _gate_view(model, state.attempt_id, None)
        findings = _finding_ids(model)
        if gate.error:
            warnings.append(gate.error)

    trail = TrailView(False, [])
    if state.attempt_id:
        trail = _read_trail(reader, state.attempt_id)
        if trail.error:
            warnings.append(trail.error)
        if trail.unknown_fact_keys:
            warnings.append(_unknown_fact_key_notice(trail.unknown_fact_keys))
    return Snapshot(
        package=reader.package,
        reader=reader,
        state=state,
        tickets=tickets,
        trail=trail,
        gate=gate,
        findings=findings,
        head=reader.head(),
        warnings=warnings,
        model=model,
    )
