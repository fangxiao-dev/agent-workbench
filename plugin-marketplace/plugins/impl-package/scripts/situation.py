"""Thin compatible entry point for `situation_runtime`.

The situation derivation lives in the ``situation_runtime`` package; this
module keeps the historical CLI entry point and re-exports every symbol
external callers and tests import from ``situation``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from situation_runtime.config import (  # noqa: E402
    PLUGIN_ROOT,
    TABLE_PATH,
    STAGE,
    STATE_REL,
    GATE_REL,
    FINDINGS_REL,
    ACTIVE_TRAIL_NAME,
    TICKET_STATES,
    TERMINAL_GATE_VERDICTS,
    REVIEW_PHASE_VALUES,
    REVIEW_TRACK_VALUES,
    REVIEW_PHASES,
    REVIEW_TRACKS,
    GLOBAL_BLOCKING_SLUGS,
    RETIRED_ACTION_MODES,
    VALID_BASIS,
    SLUG_RE,
    COMMIT_RE,
    PROTOCOLS_PATH,
    TICKET_ID_RE,
    ATTEMPT_ID_RE,
    DEPENDENCY_HEADING_RE,
    FINDING_ID_RE,
    BOOL_RE,
    NUMERIC_COMPARISON_RE,
    LIVE_PACKAGE_REFERENCE_RE,
    RETIRED_PACKAGES_REL,
    FACT_KEYS,
    LEGACY_FACT_KEYS,
    describe_unknown_fact_keys,
    _unknown_fact_key_notice,
    candidate_subject_error,
    _load_protocols,
    _PROTOCOLS,
)
from situation_runtime.models import (  # noqa: E402
    SituationError,
    TableError,
    Fact,
    FileView,
    StateView,
    TicketInfo,
    TrailView,
    TrailFact,
    GateView,
    FindingInfo,
    FindingsView,
    IntakeView,
    CompactionPressureResult,
    Snapshot,
    TableModel,
    Candidate,
    Undetermined,
    _fact_value,
)
from situation_runtime.evidence import (  # noqa: E402
    _git_result,
    NON_RUNTIME_PREFIXES,
    NON_RUNTIME_SUFFIXES,
    NON_RUNTIME_TEST_RE,
    NON_RUNTIME_ENV,
    _non_runtime_prefixes,
    CARRIED_FORWARD_FIELDS,
    carried_forward_error,
    runtime_changed_files,
    _runtime_diff,
    evidence_revision_coverage,
    REVIEW_HOME_PREFIX,
    review_home_relative,
    evidence_record_valid,
    _find_git_root,
    evidence_artifact_base,
    _safe_relative_path,
)
from situation_runtime.package import (  # noqa: E402
    PackageReader,
    _read_repo_relative,
    _live_reference_document_paths,
    _retired_package_ids,
    _live_package_reference_fact,
    live_package_reference_fact,
)
from situation_runtime.inputs import (  # noqa: E402
    _parse_bool,
    _canonical_fact_key,
    _timestamp_sort_key,
    _iso_timestamp_with_timezone,
    _sequence_sort_key,
    _trail_fact_sort_key,
    _state_from_model,
    _parse_state,
    _state_ticket_errors,
    _tickets_from_model,
    _parse_ticket,
)
from situation_runtime.trail_gate import (  # noqa: E402
    _parse_trail,
    _gate_from_state,
    _effective_gate,
    _parse_finding,
    _parse_findings,
)
from situation_runtime.events import (  # noqa: E402
    _event_kind,
    _result_event,
    _event_identifier,
    _dispatch_is_running,
    _dispatch_returns,
)
from situation_runtime.snapshot import (  # noqa: E402
    _active_trail_relative_path,
    _read_attempt_trail,
    _intake_candidates,
    _intake_directory_candidates,
    _parse_intake,
    _build_snapshot,
)
from situation_runtime.context import (  # noqa: E402
    FactContext,
)
from situation_runtime.facts import (  # noqa: E402
    terminal_coverage_fact,
    _when_package_state_invalid,
    _load_compaction_pressure,
    _when_attempt_walking_skeleton_overdue,
    _gate_attempt_matches,
    _when_gate_terminal,
    _when_attempt_ready_ticket_count,
    _when_attempt_all_tickets_terminal,
    _when_ticket_state,
    _when_ticket_investigation_carrier_present,
    _when_ticket_investigation_context_clear,
    TERMINAL_SUMMARY_HINT,
    _when_attempt_terminal_coverage_complete,
    WHEN_PARSERS,
)
from situation_runtime.table import (  # noqa: E402
    _yaml_text,
    _load_yaml,
    _row_when_keys,
    _validate_table,
    _load_table_for_package,
    _subject_specs,
    _compare,
    _evaluate_row,
    _collect_when_values,
    _priority_layer_by_slug,
    _rows_for_diagnostics,
)
from situation_runtime.projection import (  # noqa: E402
    _candidate_sort_key,
    _action_mode,
    _situation_actions,
    _open_dispatches,
    _same_candidate_work,
    _dispatch_blockers,
    _pending_review_actions,
    _derive,
    IN_FLIGHT_HINT,
    IMPLEMENTATION_EDGE_HINT,
    _situation_hints,
    dispatch_admission,
)
from situation_runtime.render import (  # noqa: E402
    _subject_label,
    _render_human,
    _json_result,
    _format_when,
    _print_table,
    _check_table,
)
from situation_runtime.cli import (  # noqa: E402
    _build_parser,
    _run_render,
    _main,
    main,
)
from situation_runtime.table import yaml  # noqa: E402, F401


if __name__ == "__main__":
    raise SystemExit(main())
