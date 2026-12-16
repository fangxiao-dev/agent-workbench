"""Data models and fact helpers for the next-step engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Fact:
    value: Any = None
    known: bool = True
    reason: str | None = None

    @classmethod
    def unknown(cls, reason: str) -> "Fact":
        return cls(value=None, known=False, reason=reason)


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
    error: str | None = None


@dataclass
class Snapshot:
    package: Path
    reader: "PackageReader"
    state: StateView
    tickets: dict[str, list[tuple[str, str]]]
    trail: TrailView
    gate: GateView
    findings: list[str]
    head: str | None
    warnings: list[str] = field(default_factory=list)
    model: Any = None


def _fact_value(value: Any, reason: str | None = None) -> Fact:
    return Fact(value=value, known=True, reason=reason)
