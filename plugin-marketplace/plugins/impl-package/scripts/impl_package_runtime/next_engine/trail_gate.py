"""Trail, gate, and findings input parsing."""

from __future__ import annotations

import json
import re
from typing import Any

from .config import FACT_KEYS, LEGACY_FACT_KEYS
from .inputs import _canonical_fact_key
from .models import FileView, FindingInfo, FindingsView, GateView, StateView, TrailFact, TrailView

def _parse_trail(view: FileView) -> TrailView:
    if not view.present:
        return TrailView(False, [], None)
    if view.error:
        return TrailView(True, [], view.error)
    assert view.text is not None
    rows: list[dict[str, Any]] = []
    facts: list[TrailFact] = []
    errors: list[str] = []
    unknown_fact_keys: set[str] = set()

    def location(number: int) -> str:
        if 0 <= number - 1 < len(view.line_sources):
            source, source_line = view.line_sources[number - 1]
            return f"{source} 第 {source_line} 行"
        return f"{view.relative_path or 'trail.jsonl'} 第 {number} 行"

    def add_fact(
        row: dict[str, Any],
        row_index: int,
        key: Any,
        value: Any,
        ts: Any,
    ) -> None:
        canonical = _canonical_fact_key(key)
        if canonical is None:
            errors.append(f"{location(row_index)} fact 缺少非空 key")
            return
        if canonical not in FACT_KEYS | LEGACY_FACT_KEYS:
            unknown_fact_keys.add(str(key))
            return
        if ts is not None and not isinstance(ts, str):
            errors.append(f"{location(row_index)} fact ts 不是字符串")
            ts = None
        facts.append(
            TrailFact(
                key=canonical,
                value=value,
                subject=row.get("subject") if isinstance(row.get("subject"), str) else None,
                ts=ts.strip() if isinstance(ts, str) and ts.strip() else None,
                seq=row.get("seq"),
                row_index=row_index,
            )
        )

    for number, line in enumerate(view.text.splitlines(), 1):
        if not line.strip():
            continue
        where = location(number)
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{where} 不是合法 JSON：{exc.msg}")
            continue
        if isinstance(value, dict):
            rows.append(value)
            kind = str(value.get("kind", "")).lower()
            if kind == "escape":
                # Escape is a structured event, not a fact. Keep the row
                # available to event consumers without requiring its fields.
                continue
            legacy_ts = value.get("ts", value.get("timestamp"))
            legacy_facts = value.get("facts")
            if legacy_facts is not None:
                if not isinstance(legacy_facts, dict):
                    errors.append(f"{where} facts 不是 object")
                else:
                    for key, fact_value in legacy_facts.items():
                        add_fact(value, number, key, fact_value, legacy_ts)
            if kind == "fact" and legacy_facts is None:
                required = [name for name in ("key", "value", "ts") if name not in value]
                if required:
                    errors.append(
                        f"{where} kind=fact 缺少字段：{', '.join(required)}"
                    )
                elif not isinstance(value.get("ts"), str) or not value["ts"].strip():
                    errors.append(f"{where} kind=fact 的 ts 必须是非空字符串")
                else:
                    add_fact(value, number, value.get("key"), value.get("value"), value.get("ts"))
            elif kind == "fact" and any(name in value for name in ("key", "value", "ts")):
                errors.append(f"{where} kind=fact 不得同时使用 facts 与 key/value/ts")
        else:
            errors.append(f"{where} 不是 object")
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


def _gate_from_state(state: StateView) -> GateView:
    """GateView from state.attemptHistory[current Attempt].gate; no gate file is read."""
    if not state.valid or not isinstance(state.raw, dict):
        return GateView(False, None, None, state.attempt_id)
    gate = state.raw.get("currentGate")
    if not isinstance(gate, dict):
        history = state.raw.get("attemptHistory")
        if isinstance(history, list):
            row = next(
                (item for item in history if isinstance(item, dict) and item.get("id") == state.attempt_id),
                None,
            )
            gate = row.get("gate") if isinstance(row, dict) else None
    if not isinstance(gate, dict):
        return GateView(False, None, None, state.attempt_id)
    verdict = gate.get("verdict")
    if not isinstance(verdict, str) or not verdict.strip():
        return GateView(True, None, None, state.attempt_id, error="state Gate 记录缺少 verdict")
    comparison = gate.get("comparisonCommit")
    return GateView(
        True,
        verdict.lower(),
        comparison if isinstance(comparison, str) else None,
        state.attempt_id,
    )


def _parse_finding(finding: dict[str, Any]) -> FindingInfo:
    track = finding.get("reviewTrack")
    if isinstance(track, str) and track.startswith("Track "):
        track = track.split(" ", 1)[1]
    return FindingInfo(
        identifier=str(finding.get("id", "")),
        block=str(finding.get("summary", "")),
        status=None,
        track=track if isinstance(track, str) else None,
        source=finding.get("promotion") if isinstance(finding.get("promotion"), str) else None,
        source_recheck_pending=bool(finding.get("sourceRecheckPending", False)),
        grading_pending=bool(finding.get("gradingPending", False)),
        triage_pending=bool(finding.get("triagePending", False)),
    )


def _parse_findings(model: Any) -> FindingsView:
    """FindingsView from execution-findings.yaml in the PackageModel."""
    data = getattr(model, "execution_findings", None)
    if not isinstance(data, dict):
        return FindingsView(False, "", [])
    findings = [
        _parse_finding(finding)
        for finding in data.get("findings", [])
        if isinstance(finding, dict) and isinstance(finding.get("id"), str)
    ]
    return FindingsView(True, "", findings)
