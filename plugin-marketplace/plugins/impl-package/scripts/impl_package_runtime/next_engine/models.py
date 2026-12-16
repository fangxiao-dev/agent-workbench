"""Data models, errors, and fact helpers for the next-step engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from impl_package_runtime.evidence_facts import SituationError


@dataclass(frozen=True)
class Fact:
    value: Any = None
    known: bool = True
    reason: str | None = None
    ts: str | None = None
    seq: Any = None

    @classmethod
    def unknown(cls, reason: str) -> "Fact":
        return cls(value=None, known=False, reason=reason)

    def as_json(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "value": self.value,
            "status": "known" if self.known else "unknown",
        }
        if self.reason:
            result["reason"] = self.reason
        if self.ts is not None:
            result["ts"] = self.ts
        if self.seq is not None:
            result["seq"] = self.seq
        return result


@dataclass
class FileView:
    relative_path: str
    text: str | None = None
    error: str | None = None
    line_sources: list[tuple[str, int]] = field(default_factory=list)

    @property
    def present(self) -> bool:
        return self.text is not None or self.error is not None


@dataclass
class StateView:
    raw: dict[str, Any] | None
    valid: bool
    error: str | None
    attempt_id: str | None
    ticket_ids: list[str]


@dataclass
class TicketInfo:
    identifier: str
    relative_path: str | None
    text: str
    valid: bool
    dependencies: list[tuple[str, str]] = field(default_factory=list)
    error: str | None = None


@dataclass
class TrailView:
    present: bool
    rows: list[dict[str, Any]]
    error: str | None = None
    facts: list["TrailFact"] = field(default_factory=list)
    unknown_fact_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class TrailFact:
    key: str
    value: Any
    subject: str | None
    ts: str | None
    seq: Any
    row_index: int


@dataclass
class GateView:
    present: bool
    verdict: str | None
    comparison_commit: str | None
    attempt: str | None = None
    text: str = ""
    error: str | None = None


@dataclass
class FindingInfo:
    identifier: str
    block: str
    status: str | None = None
    track: str | None = None
    source: str | None = None
    source_recheck_pending: bool = False
    grading_pending: bool = False
    triage_pending: bool = False


@dataclass
class FindingsView:
    present: bool
    text: str
    findings: list[FindingInfo]
    error: str | None = None


@dataclass
class IntakeView:
    present: bool
    has_backlog: bool | None
    relative_path: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class CompactionPressureResult:
    data: dict[str, Any]
    source: str

    @property
    def high(self) -> bool:
        return bool(self.data["high"])


@dataclass
class Snapshot:
    package: Path
    reader: "PackageReader"
    state: StateView
    tickets: dict[str, TicketInfo]
    trail: TrailView
    gate: GateView
    findings: FindingsView
    intake: IntakeView
    compaction_pressure: CompactionPressureResult | None
    head: str | None
    warnings: list[str] = field(default_factory=list)
    model: Any = None


def _fact_value(
    value: Any,
    reason: str | None = None,
    *,
    ts: str | None = None,
    seq: Any = None,
) -> Fact:
    return Fact(value=value, known=True, reason=reason, ts=ts, seq=seq)
