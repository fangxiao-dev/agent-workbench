"""Per-subject fact context over a snapshot."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from impl_package_runtime.admission import _event_kind, _result_event
from .models import Fact, Snapshot, _fact_value


def _timestamp_sort_key(value: str | None) -> tuple[int, int, float | str]:
    if not isinstance(value, str) or not value.strip():
        return (0, 0, 0.0)
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (1, 0, parsed.astimezone(timezone.utc).timestamp())
    except ValueError:
        return (1, 1, raw)


def _sequence_sort_key(value: Any) -> tuple[int, int, float | str]:
    if value is None or isinstance(value, bool):
        return (0, 0, 0.0)
    try:
        return (1, 0, float(value))
    except (TypeError, ValueError):
        return (1, 1, str(value))


class FactContext:
    """Facts for one attempt or ticket subject."""

    def __init__(self, snapshot: Snapshot, kind: str, identifier: str) -> None:
        self.snapshot = snapshot
        self.kind = kind
        self.identifier = identifier

    @property
    def subject(self) -> str:
        return f"ticket:{self.identifier}" if self.kind == "ticket" else self.kind

    def unknown(self, reason: str) -> Fact:
        return Fact.unknown(reason)

    def state(self) -> dict[str, Any] | None:
        if not self.snapshot.state.valid:
            return None
        return self.snapshot.state.raw

    def state_required(self) -> Fact | None:
        if self.snapshot.state.valid:
            return None
        return self.unknown(self.snapshot.state.error or "state.json 无法判定")

    def state_ticket(self) -> dict[str, Any] | None:
        state = self.state()
        if state is None or self.kind != "ticket":
            return None
        row = state.get("tickets", {}).get(self.identifier)
        return row if isinstance(row, dict) else None

    def _subject_rows(self) -> list[dict[str, Any]] | None:
        trail = self.snapshot.trail
        if not trail.present or trail.error:
            return None
        accepted = {self.subject, self.identifier} if self.kind == "ticket" else {None, "", "attempt"}
        return [row for row in trail.rows if row.get("subject") in accepted]

    def _trail_is_empty(self) -> bool:
        trail = self.snapshot.trail
        return trail.error is None and (not trail.present or not trail.rows)

    def _latest_fact(self, key: str) -> Fact | None:
        canonical = key.strip()
        if not canonical or not self.snapshot.trail.present or self.snapshot.trail.error:
            return None
        subjects = {self.subject, self.identifier} if self.kind == "ticket" else {None, "", "attempt"}
        entries = [
            fact
            for fact in self.snapshot.trail.facts
            if fact.key == canonical and fact.subject in subjects
        ]
        if not entries:
            return None
        latest = max(entries, key=lambda fact: (
            _timestamp_sort_key(fact.ts), _sequence_sort_key(fact.seq), fact.row_index,
        ))
        value = latest.value
        if isinstance(value, dict) and "value" in value:
            value = value["value"]
        return _fact_value(value)

    def _release(self, identifier: str, visiting: set[str] | None = None) -> bool | None:
        state = self.state()
        if state is None:
            return None
        tickets = state.get("tickets")
        if not isinstance(tickets, dict) or identifier not in tickets:
            return None
        visiting = set() if visiting is None else visiting
        if identifier in visiting:
            return False
        visiting.add(identifier)
        row = tickets[identifier]
        if not isinstance(row, dict):
            return None
        status = row.get("state")
        if status == "SATISFIED":
            return True
        if status != "RETIRED":
            return False
        if row.get("disposition") == "waived":
            return True
        successor = row.get("successor")
        if isinstance(successor, str) and "/" in successor:
            return True
        return self._release(successor, visiting) if isinstance(successor, str) else False

    def dependency_released(self, kind: str) -> Fact:
        if self.state() is None:
            return self.state_required() or self.unknown("state.json 无法判定")
        dependencies = self.snapshot.tickets.get(self.identifier)
        if dependencies is None:
            return self.unknown("Ticket 文件缺失或无法解析 typed dependency")
        values = [self._release(target) for edge, target in dependencies if edge == kind]
        if any(value is None for value in values):
            return self.unknown(f"{kind} dependency 的 Ticket 状态无法判定")
        return _fact_value(all(values))

    def ready_ticket_ids(self) -> Fact:
        state = self.state()
        if state is None:
            return self.state_required() or self.unknown("state.json 无法判定")
        if not self.snapshot.tickets:
            return self.unknown("Ticket 文件集合不完整")
        ready: list[str] = []
        for identifier, row in state.get("tickets", {}).items():
            if not isinstance(row, dict) or row.get("state") != "PENDING":
                continue
            dependencies = self.snapshot.tickets.get(identifier)
            if dependencies is None:
                return self.unknown(f"缺少 Ticket {identifier}")
            values = [self._release(target) for edge, target in dependencies if edge == "implementation"]
            if any(value is None for value in values):
                return self.unknown(f"Ticket {identifier} 的 implementation dependency 无法判定")
            if all(values):
                ready.append(identifier)
        return _fact_value(ready)

    def _has_investigate_dispatch(self) -> Fact:
        rows = self._subject_rows()
        if rows is None or self._trail_is_empty():
            return self.unknown("trail.jsonl 不存在或无法读取")
        for row in rows:
            kind = _event_kind(row)
            situation = str(row.get("situation", ""))
            chosen = str(row.get("chosen", ""))
            outcome = str(row.get("outcome", ""))
            if situation.startswith("ticket.investigate."):
                return _fact_value(True)
            if kind in {"decision", "dispatch"} and "investigate" in chosen.lower():
                return _fact_value(True)
            if kind in {"result", "worker-return"} and outcome in {"EVIDENCE_GAP", "EVIDENCE_SUFFICIENT"}:
                return _fact_value(True)
            containers: list[dict[str, Any]] = [row]
            for name in ("facts", "when", "derived", "worker", "envelope", "result"):
                value = row.get(name)
                if isinstance(value, dict):
                    containers.append(value)
            for container in containers:
                mode = container.get("worker_mode", container.get("workerMode", container.get("mode")))
                if isinstance(mode, str) and mode.lower() == "investigate" and kind in {"decision", "dispatch", "result", "worker-return"}:
                    return _fact_value(True)
        return _fact_value(False)

    def _investigation_context_clear(self) -> Fact:
        if self._trail_is_empty() or self.snapshot.trail.error:
            return self.unknown("trail.jsonl 不存在或无法读取")
        if self.kind != "ticket":
            return _fact_value(True)
        subjects = {None, "", "attempt", self.subject, self.identifier}
        if any(fact.subject in subjects for fact in self.snapshot.trail.facts):
            return _fact_value(False)
        if any(
            _result_event(row)
            and row.get("subject") in {self.subject, self.identifier}
            and isinstance(row.get("of"), str)
            for row in self.snapshot.trail.rows
        ):
            return _fact_value(False)
        return _fact_value(True)

    def journey_acceptance_status(self) -> dict[str, Any] | Fact | None:
        state = self.state()
        if state is None:
            return None
        model = self.snapshot.model
        if self.snapshot.reader.repo is None or self.snapshot.head is None or model is None:
            return self.unknown("无法确定 Package model、仓库或当前 HEAD")
        try:
            from impl_package_runtime import engine

            return engine._acceptance_status(
                self.snapshot.package,
                model,
                state,
                self.snapshot.head,
                attempt_active=state.get("lifecycle") != "frozen",
            )
        except Exception as exc:
            return self.unknown(f"无法计算 Journey acceptance facts：{exc}")
