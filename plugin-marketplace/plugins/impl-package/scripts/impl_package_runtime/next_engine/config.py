"""Constants and shared notice text for the next-step engine."""

from __future__ import annotations

from impl_package_runtime.admission import FACT_KEYS, LEGACY_FACT_KEYS, fact_key_notice  # noqa: F401

STATE_REL = ".impl-package/state.json"
GATE_REL = STATE_REL
FINDINGS_REL = "execution-findings.yaml"
ACTIVE_TRAIL_NAME = "trail.jsonl"
TICKET_STATES = {"PENDING", "BLOCKED", "NEEDS-REVALIDATION", "SATISFIED", "RETIRED"}
TERMINAL_GATE_VERDICTS = {"pass", "fail", "defer"}


def _unknown_fact_key_notice(keys: tuple[str, ...]) -> str:
    """The reader ignores these rows rather than refusing to render."""
    return "trail.jsonl 含未知 fact key，已忽略这些行：" + fact_key_notice(keys)
