"""Single loader for format 3.7 implementation packages.

Every runtime, next_engine and dev-loop consumer reads contract files through
`load(package_dir, *, at=None)`.  The loader validates the per-file JSON
Schemas, cross-file references, spec.md chapter coverage and the mechanical
rejection rules from the 3.7 spec, then returns normalized objects.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

from .state_core import (
    DISPOSITIONS,
    FORMAT_VERSION,
    TICKET_STATES,
    StateError,
    _repo_relative,
    _run_git_result,
    _validate_commit,
    _validate_iso_timestamp,
)
from .spec_journey import (
    _chapter_headings,
    _chapter_label,
    _resolve_chapter_reference,
    chapter_coverage_findings,
)

try:
    import yaml
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012
except ImportError as exc:  # pragma: no cover - environment guard
    raise StateError(
        "impl-package runtime requires pyyaml and jsonschema; install with: "
        'python -m pip install "pyyaml>=6.0" "jsonschema>=4.20,<5"'
    ) from exc


SCHEMA_VERSION = "3.7"
SCHEMA_DIR = Path(__file__).resolve().parents[2] / "references" / "schemas" / "3.7"
STATE_REL = ".impl-package/state.json"
CONTRACT_FILES = ("decision.md", "spec.md", "package.yaml", "acceptance.yaml", "contract-design.yaml")
REQUIRED_BASELINE_FILES = ("spec.md", "package.yaml", "acceptance.yaml")
SAFETY_SUITE_SIGNALS = frozenset({"permission-tenant-privacy", "idempotency-data-integrity"})
SURFACE_CATEGORIES = ("apiOperations", "persistenceModels", "crossModuleSeams", "publicReadModels")
EXECUTION_RECORD_RE = re.compile(r"^execution/([^/]+)/execution-record\.jsonl$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TERMINAL_VERDICTS = frozenset({"pass", "fail", "defer"})


@dataclass
class PackageModel:
    """Normalized 3.7 package objects.

    `acceptance` carries both schema-shaped lists (`journeys`, `rules`,
    `suites`, `journeyVariants`, `unacceptedSections`, `safetyRationale`,
    `ruleChanges`) and lookup maps (`steps` by step ID, `rulesById`,
    `suitesById`).  `tickets` is a list; `tickets_by_id` maps Ticket ID to
    the same objects.  `dependencies` maps Ticket ID to `(kind, ticketId)`
    edges from `blockingDependencies`.
    """

    package: dict[str, Any]
    acceptance: dict[str, Any]
    contract_design: dict[str, Any] | None
    plan: dict[str, Any]
    tickets: list[dict[str, Any]]
    tickets_by_id: dict[str, dict[str, Any]]
    state: dict[str, Any] | None
    spec: dict[str, Any]
    spec_headings: list[dict[str, Any]]
    spec_text: str
    package_dir: Path
    repo_root: Path
    at: str | None = None
    dependencies: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    execution_findings: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Schema loading


_VALIDATORS: dict[str, Any] = {}


def _schema_document(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StateError(f"cannot read schema {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise StateError(f"invalid schema JSON {path}: {exc}") from exc


def _validator(name: str) -> Any:
    if name not in _VALIDATORS:
        schema = _schema_document(name)
        common = _schema_document("common.schema.json")
        registry = Registry().with_resource(
            common["$id"], Resource.from_contents(common, default_specification=DRAFT202012)
        )
        _VALIDATORS[name] = Draft202012Validator(schema, registry=registry)
    return _VALIDATORS[name]


def _json_path(parts: list[Any] | tuple[Any, ...]) -> str:
    rendered = ""
    for part in parts:
        if isinstance(part, int):
            rendered += f"[{part}]"
        elif rendered:
            rendered += f".{part}"
        else:
            rendered = str(part)
    return rendered or "$"


def _schema_messages(
    document: Any,
    schema_name: str,
    file_label: str,
    lines: dict[tuple[Any, ...], int] | None = None,
) -> list[str]:
    messages: list[str] = []
    for error in _validator(schema_name).iter_errors(document):
        parts = list(error.absolute_path)
        message = error.message.split("\n", 1)[0]
        if error.validator == "required":
            match = re.search(r"'([^']+)' is a required property", message)
            if match:
                parts.append(match.group(1))
        line = _line_for(lines, tuple(parts)) if lines is not None else None
        location = f"{file_label}:{line}" if line else file_label
        messages.append(f"{location}: {_json_path(parts)}: {message}")
    return messages


def validate_schema(document: Any, schema_name: str, file_label: str = "<document>") -> list[str]:
    """Validate one document against a bundled 3.7 schema; return locatable messages."""
    return _schema_messages(document, schema_name, file_label)


# ---------------------------------------------------------------------------
# YAML parsing (duplicate keys rejected, empty documents rejected)


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


# Keep YAML dates (YYYY-MM-DD) as strings so schema date patterns validate them.
_UniqueKeyLoader.yaml_implicit_resolvers = {
    key: [(tag, pattern) for tag, pattern in value if tag != "tag:yaml.org,2002:timestamp"]
    for key, value in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _construct_unique_mapping(loader: Any, node: Any, deep: bool = False) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                None, None, "unhashable mapping key", key_node.start_mark
            ) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key {key!r}", key_node.start_mark
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _yaml_error(file_label: str, exc: BaseException) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc)
    if mark is not None:
        return f"{file_label}:{mark.line + 1}: {problem}"
    return f"{file_label}: {problem}"


def _collect_lines(node: Any, path: tuple[Any, ...], lines: dict[tuple[Any, ...], int]) -> None:
    lines.setdefault(path, node.start_mark.line + 1)
    if isinstance(node, yaml.MappingNode):
        for key_node, value_node in node.value:
            if isinstance(key_node, yaml.ScalarNode):
                _collect_lines(value_node, (*path, key_node.value), lines)
    elif isinstance(node, yaml.SequenceNode):
        for index, item in enumerate(node.value):
            _collect_lines(item, (*path, index), lines)


def _parse_yaml(text: str, file_label: str) -> tuple[dict[str, Any], dict[tuple[Any, ...], int]]:
    try:
        node = yaml.compose(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise StateError(_yaml_error(file_label, exc)) from exc
    if node is None:
        raise StateError(f"{file_label}: YAML document is empty")
    lines: dict[tuple[Any, ...], int] = {}
    _collect_lines(node, (), lines)
    try:
        data = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise StateError(_yaml_error(file_label, exc)) from exc
    if data is None:
        raise StateError(f"{file_label}: YAML document is empty")
    if not isinstance(data, dict):
        raise StateError(f"{file_label}: YAML document must be a mapping")
    return data, lines


def _line_for(lines: dict[tuple[Any, ...], int] | None, parts: tuple[Any, ...]) -> int | None:
    if not lines:
        return None
    key = tuple(parts)
    while key:
        if key in lines:
            return lines[key]
        key = key[:-1]
    return lines.get(())


# ---------------------------------------------------------------------------
# Sources (working tree or frozen commit)


def _find_repo_root(package_dir: Path) -> Path:
    probe = package_dir.resolve()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if probe.exists():
        code, stdout, _ = _run_git_result(probe, "rev-parse", "--show-toplevel")
        if code == 0 and stdout.strip():
            return Path(stdout.strip()).resolve()
    return package_dir.resolve().parent


def _clean_repo_path(value: Any, field: str, *, allow_anchor: bool = False) -> tuple[str, str]:
    if not isinstance(value, str) or not value.strip():
        raise StateError(f"{field} must be a non-empty repository-relative path")
    raw = value.strip().replace("\\", "/")
    if "#" in raw and not allow_anchor:
        raise StateError(f"{field} must not contain a text anchor: {value!r}")
    base = raw.split("#", 1)[0]
    path = PurePosixPath(base)
    if (
        not base
        or path.is_absolute()
        or re.match(r"^[A-Za-z]:", base)
        or raw.startswith("//")
        or ".." in path.parts
        or str(path) in {"", "."}
    ):
        raise StateError(f"{field} must be a repository-relative path: {value!r}")
    anchor = raw.split("#", 1)[1] if "#" in raw else ""
    return path.as_posix(), anchor


class _Source:
    def __init__(self, package_dir: Path, at: str | None) -> None:
        self.package_dir = package_dir.resolve()
        self.repo_root = _find_repo_root(self.package_dir)
        try:
            self.package_rel = self.package_dir.relative_to(self.repo_root).as_posix()
        except ValueError:
            self.package_rel = self.package_dir.name
        self.at = at
        self.commit: str | None = None
        if at is not None:
            code, stdout, stderr = _run_git_result(
                self.repo_root, "rev-parse", "--verify", f"{at}^{{commit}}"
            )
            if code != 0 or not stdout.strip():
                raise StateError(f"cannot resolve revision {at!r}: {stderr.strip() or stdout.strip()}")
            self.commit = stdout.strip()

    def package_repo_path(self, rel_pkg: str) -> str:
        rel = rel_pkg.strip().replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        if not self.package_rel or self.package_rel == ".":
            return rel
        return f"{self.package_rel}/{rel}" if rel not in {"", "."} else self.package_rel

    def package_label(self, repo_rel: str) -> str:
        prefix = f"{self.package_rel}/" if self.package_rel and self.package_rel != "." else ""
        if prefix and repo_rel.startswith(prefix):
            return repo_rel[len(prefix):]
        if not prefix and repo_rel == self.package_rel:
            return "."
        return repo_rel

    def exists(self, rel_pkg: str, kind: str = "blob") -> bool:
        return self.repo_exists(self.package_repo_path(rel_pkg), kind)

    def read(self, rel_pkg: str) -> str:
        return self.read_repo(self.package_repo_path(rel_pkg))

    def repo_exists(self, repo_rel: str, kind: str = "blob") -> bool:
        if self.commit:
            code, stdout, _ = _run_git_result(
                self.repo_root, "cat-file", "-t", f"{self.commit}:{repo_rel}"
            )
            return code == 0 and stdout.strip() == kind
        target = self.repo_root / Path(*PurePosixPath(repo_rel).parts)
        return target.is_file() if kind == "blob" else target.is_dir()

    def read_repo(self, repo_rel: str) -> str:
        if self.commit:
            code, stdout, stderr = _run_git_result(
                self.repo_root,
                "show",
                f"{self.commit}:{repo_rel}",
                encoding="utf-8",
                errors="replace",
            )
            if code != 0:
                raise StateError(
                    f"cannot read {repo_rel} at {self.commit[:7]}: {stderr.strip() or 'file not found'}"
                )
            return stdout
        target = self.repo_root / Path(*PurePosixPath(repo_rel).parts)
        try:
            return target.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise StateError(f"cannot read {repo_rel}: {exc}") from exc

    def list_files(self, rel_dir: str, suffix: str) -> list[str] | None:
        rel = "" if rel_dir in {"", "."} else rel_dir
        if self.commit:
            repo_dir = self.package_repo_path(rel)
            code, stdout, _ = _run_git_result(
                self.repo_root, "ls-tree", "--name-only", f"{self.commit}:{repo_dir}"
            )
            if code != 0:
                return None
            names = [line.split("/")[-1] for line in stdout.splitlines() if line.strip()]
        else:
            directory = self.package_dir / rel if rel else self.package_dir
            if not directory.is_dir():
                return None
            names = [item.name for item in directory.iterdir() if item.is_file()]
        return sorted(name for name in names if name.endswith(suffix))


# ---------------------------------------------------------------------------
# Problem collector


class _Problems:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(
        self,
        file_label: str,
        path: str,
        message: str,
        *,
        lines: dict[tuple[Any, ...], int] | None = None,
        parts: tuple[Any, ...] | None = None,
        line: int | None = None,
    ) -> None:
        if line is None and lines is not None:
            line = _line_for(lines, parts if parts is not None else ())
        location = f"{file_label}:{line}" if line else file_label
        if path:
            self.items.append(f"{location}: {path}: {message}")
        else:
            self.items.append(f"{location}: {message}")

    def add_raw(self, message: str) -> None:
        self.items.append(message)

    def extend(self, messages: list[str]) -> None:
        self.items.extend(messages)

    def raise_if_any(self, context: str = "3.7 package validation failed") -> None:
        if self.items:
            raise StateError(f"{context}:\n- " + "\n- ".join(self.items))


# ---------------------------------------------------------------------------
# Loader


def load(
    package_dir: Path,
    *,
    at: str | None = None,
    state: dict[str, Any] | None = None,
    projections: bool = False,
    validate_live_artifacts: bool = True,
    frozen_contract_commit: str | None = None,
) -> PackageModel:
    """Load and validate a 3.7 package.  `at` reads the frozen version from Git.

    `state` validates an in-memory candidate state against the package instead of the file on disk.
    """
    return _load(
        Path(package_dir),
        at=at,
        check_state=True,
        state_override=state,
        projections=projections,
        validate_live_artifacts=validate_live_artifacts,
        frozen_contract_commit=frozen_contract_commit,
    )


def check_spec(
    package_dir: Path,
    *,
    spec: str | None = None,
    acceptance: str | None = None,
    at: str | None = None,
) -> PackageModel:
    """Validate the contract bundle without requiring or checking state.json."""
    return _load(
        Path(package_dir),
        at=at,
        check_state=False,
        spec_override=spec,
        acceptance_override=acceptance,
    )


def _derive_evidence_key(record: dict[str, Any]) -> str | None:
    kind = record.get("kind")
    if kind == "journey-step":
        run_id, step_id = record.get("runId"), record.get("stepId")
        if isinstance(run_id, str) and isinstance(step_id, str):
            return f"journey:{run_id}:{step_id}"
        return None
    if kind == "run-setup":
        run_id = record.get("runId")
        return f"run-setup:{run_id}" if isinstance(run_id, str) else None
    if kind == "suite":
        suite_id = record.get("suiteId")
        return f"suite:{suite_id}" if isinstance(suite_id, str) else None
    if kind == "review":
        ticket = record.get("ticket")
        return f"review:{ticket}" if isinstance(ticket, str) else None
    if kind == "release":
        return "release"
    return None


def validate_evidence_hard(model: PackageModel, record: dict[str, Any]) -> list[str]:
    """Per-record hard checks on a 3.7 evidence record plus cross-record checks once per index.

    Git ancestor checks, artifact existence / SHA-256, review-home syntax, Playwright
    trace control and api/file/log/page surface rules live in journey_evidence; the
    cross-record run-setup / run-environment / handoff-chain checks are attached to the
    first evidence record so the loader reports each issue once.
    """
    from . import journey_evidence

    issues = journey_evidence.validate_evidence_record_hard(model, record)
    state = model.state
    if isinstance(state, dict):
        first_record = next(
            (
                item
                for records in (state.get("evidenceIndex") or {}).values()
                if isinstance(records, list)
                for item in records
                if isinstance(item, dict)
            ),
            None,
        )
        if record is first_record:
            issues.extend(journey_evidence.validate_evidence_index_hard(model))
    return issues


def validate_contract_hard(model: PackageModel) -> list[str]:
    """Contract baseline / Amendment blob proof and frozen contract validation."""
    from .state_core import FIXED_COMMIT_RE, _is_ancestor

    from . import override as override_util

    state = model.state
    if not isinstance(state, dict):
        return []
    repo = model.repo_root
    issues: list[str] = []
    attempt_row = state.get("attempt") if isinstance(state.get("attempt"), dict) else None
    waived = override_util.ordering_waived(model.package_dir, attempt_row.get("id") if attempt_row else None, "gate pass")
    acceptance_state = state.get("acceptance", {})
    baseline = acceptance_state.get("contractBaseline", {})
    amendments = acceptance_state.get("amendments", [])
    files = baseline.get("files", {}) if isinstance(baseline, dict) else {}
    head = baseline.get("head") if isinstance(baseline, dict) else None

    baseline_head: str | None = None
    if isinstance(head, str):
        code, stdout, _ = _run_git_result(repo, "rev-parse", "--verify", f"{head}^{{commit}}")
        if code == 0 and FIXED_COMMIT_RE.fullmatch(stdout.strip()):
            baseline_head = stdout.strip()
        else:
            issues.append(f"contractBaseline.head {head!r} is not a resolvable Git commit")

    for amendment in amendments if isinstance(amendments, list) else []:
        if not isinstance(amendment, dict):
            continue
        identifier = amendment.get("id")
        if amendment.get("status") == "CONFIRMED":
            revision = amendment.get("confirmedRevision")
            if isinstance(revision, str):
                code, stdout, _ = _run_git_result(repo, "rev-parse", "--verify", f"{revision}^{{commit}}")
                if code != 0 or not stdout.strip():
                    issues.append(f"amendment {identifier} confirmedRevision {revision!r} is not a resolvable Git commit")
        blobs = amendment.get("affectedBlobs")
        if isinstance(blobs, dict):
            if set(blobs) != set(amendment.get("affected", [])):
                issues.append(f"amendment {identifier} affectedBlobs keys must match affected paths")

    target: str | None = model.at
    if target is None:
        attempt_id = state.get("attempt", {}).get("id") if isinstance(state.get("attempt"), dict) else None
        row = next(
            (item for item in state.get("attemptHistory", []) if isinstance(item, dict) and item.get("id") == attempt_id),
            None,
        )
        gate = row.get("gate") if isinstance(row, dict) else None
        if isinstance(gate, dict) and gate.get("verdict") in TERMINAL_VERDICTS:
            target = gate.get("comparisonCommit")

    if isinstance(target, str):
        code, stdout, _ = _run_git_result(repo, "rev-parse", "--verify", f"{target}^{{commit}}")
        resolved = stdout.strip() if code == 0 and stdout.strip() else None
        if resolved is None:
            issues.append(f"comparison commit {target!r} is not a resolvable Git commit")
        else:
            if baseline_head and not _is_ancestor(repo, baseline_head, resolved):
                issues.append("frozen contract baseline is not an ancestor of the Gate comparison commit")
            accepted: dict[str, set[str]] = {
                name: {value}
                for name, value in files.items()
                if isinstance(name, str) and isinstance(value, str)
            }
            for amendment in amendments if isinstance(amendments, list) else []:
                if isinstance(amendment, dict) and isinstance(amendment.get("affectedBlobs"), dict):
                    for name, value in amendment["affectedBlobs"].items():
                        if isinstance(name, str) and isinstance(value, str):
                            accepted.setdefault(name, set()).add(value)
            try:
                package_rel = model.package_dir.resolve().relative_to(repo.resolve()).as_posix()
            except ValueError:
                package_rel = ""
            for name, accepted_blobs in sorted(accepted.items()):
                repo_rel = f"{package_rel}/{name}" if package_rel else name
                code, stdout, _ = _run_git_result(repo, "rev-parse", "--verify", f"{resolved}:{repo_rel}")
                if code != 0 or not stdout.strip():
                    issues.append(f"frozen contract {name} is unavailable at {resolved[:7]}")
                    continue
                blob = stdout.strip()
                if blob not in accepted_blobs and not waived:
                    issues.append(
                        f"frozen contract {name} blob {blob} at {resolved[:7]} "
                        "does not match contractBaseline or a recorded Amendment"
                    )
            if model.at is None:
                try:
                    _load(model.package_dir, at=resolved, check_state=True)
                except StateError as exc:
                    issues.append(f"frozen contract at {resolved[:7]} failed validation: {exc}")
    return issues


def _load(
    package_dir: Path,
    *,
    at: str | None = None,
    check_state: bool = True,
    spec_override: str | None = None,
    acceptance_override: str | None = None,
    state_override: dict[str, Any] | None = None,
    projections: bool = False,
    validate_live_artifacts: bool = True,
    frozen_contract_commit: str | None = None,
) -> PackageModel:
    if at is None and not package_dir.is_dir():
        raise StateError(f"package directory does not exist: {package_dir}")
    source = _Source(package_dir, at)
    problems = _Problems()

    def load_yaml(repo_rel: str, schema_name: str, *, required: bool = True, label: str | None = None):
        display = label or source.package_label(repo_rel)
        if source.commit:
            exists = source.repo_exists(repo_rel, "blob")
        else:
            exists = (source.repo_root / Path(*PurePosixPath(repo_rel).parts)).is_file()
        if not exists:
            if required:
                problems.add(display, "", "file is required")
            return None, None
        try:
            text = source.read_repo(repo_rel)
        except StateError as exc:
            problems.add(display, "", str(exc))
            return None, None
        try:
            data, lines = _parse_yaml(text, display)
        except StateError as exc:
            problems.add_raw(str(exc))
            return None, None
        messages = _schema_messages(data, schema_name, display, lines)
        if messages:
            problems.extend(messages)
            return None, lines
        return data, lines

    # --- package.yaml -----------------------------------------------------
    package, package_lines = load_yaml(source.package_repo_path("package.yaml"), "package.schema.json")

    # --- spec.md / acceptance.yaml ---------------------------------------
    default_spec_rel = source.package_repo_path("spec.md")
    if spec_override is not None:
        try:
            spec_rel, anchor = _clean_repo_path(spec_override, "--spec")
            if anchor:
                raise StateError("--spec must not contain a text anchor")
        except StateError as exc:
            problems.add_raw(str(exc))
            spec_rel = default_spec_rel
    else:
        spec_rel = default_spec_rel
    spec_label = source.package_label(spec_rel)
    spec_text: str | None = None
    if source.repo_exists(spec_rel, "blob"):
        try:
            spec_text = source.read_repo(spec_rel)
        except StateError as exc:
            problems.add(spec_label, "", str(exc))
    else:
        problems.add(spec_label, "", "file is required")
    headings = _chapter_headings(spec_text) if spec_text is not None else []
    if spec_text is not None:
        if not headings:
            problems.add(spec_label, "", "spec.md must contain H2/H3 chapter headings")
        elif not any(heading["level"] == 2 and heading["number"] == "7" for heading in headings):
            problems.add(
                spec_label,
                "§7",
                "spec.md must retain the §7 heading as a single-line reference to acceptance.yaml",
            )

    if acceptance_override is not None:
        try:
            acc_rel, anchor = _clean_repo_path(acceptance_override, "--acceptance")
            if anchor:
                raise StateError("--acceptance must not contain a text anchor")
        except StateError as exc:
            problems.add_raw(str(exc))
            acc_rel = source.package_repo_path("acceptance.yaml")
    else:
        acc_rel = str(PurePosixPath(spec_rel).parent / "acceptance.yaml")
        if spec_rel == default_spec_rel:
            acc_rel = source.package_repo_path("acceptance.yaml")
    acc_label = source.package_label(acc_rel)
    acceptance, acceptance_lines = load_yaml(acc_rel, "acceptance.schema.json", label=acc_label)

    # --- state.json (read early for plan path; validate when requested) ---
    state_present = state_override is not None or (source.exists(STATE_REL) if check_state else False)
    state_raw: Any = None
    state_lines: dict[tuple[Any, ...], int] = {}
    state_schema_ok = False
    if state_override is not None:
        state_raw = copy.deepcopy(state_override)
        if not isinstance(state_raw, dict):
            problems.add_raw(f"{STATE_REL}: state must be an object")
            state_raw = None
        else:
            messages = _schema_messages(state_raw, "state.schema.json", STATE_REL)
            if messages:
                problems.extend(messages)
                state_raw = None
            else:
                state_schema_ok = True
    elif state_present:
        if source.commit is None:
            state_path = source.repo_root / Path(*PurePosixPath(source.package_repo_path(STATE_REL)).parts)
            if state_path.is_symlink() or state_path.parent.is_symlink():
                raise StateError(f"拒绝读取 symlink state：{state_path}")
        try:
            state_text = source.read(STATE_REL)
            try:
                state_raw = json.loads(state_text)
            except json.JSONDecodeError as exc:
                problems.add_raw(
                    f"{STATE_REL}:{exc.lineno}:{exc.colno}: invalid JSON: {exc.msg}"
                )
                state_raw = None
        except StateError as exc:
            problems.add(STATE_REL, "", str(exc))
        if state_raw is not None:
            messages = _schema_messages(state_raw, "state.schema.json", STATE_REL)
            if messages:
                problems.extend(messages)
                state_raw = None
            else:
                state_schema_ok = True

    # --- plan.yaml --------------------------------------------------------
    plan_repo_rel: str | None = None
    if (
        isinstance(state_raw, dict)
        and isinstance(state_raw.get("attempt"), dict)
        and isinstance(state_raw["attempt"].get("plan"), str)
    ):
        try:
            plan_repo_rel, anchor = _clean_repo_path(state_raw["attempt"]["plan"], "state.attempt.plan")
            if anchor:
                raise StateError("state.attempt.plan must not contain a text anchor")
        except StateError as exc:
            problems.add_raw(f"{STATE_REL}: attempt.plan: {exc}")
            plan_repo_rel = None
    if plan_repo_rel is None:
        if source.exists("plan.yaml"):
            plan_repo_rel = source.package_repo_path("plan.yaml")
        else:
            candidates = source.list_files(".", ".patch-plan.yaml") or []
            if len(candidates) == 1:
                plan_repo_rel = source.package_repo_path(candidates[0])
            else:
                plan_repo_rel = source.package_repo_path("plan.yaml")
    plan_label = source.package_label(plan_repo_rel)
    plan_pkg_rel: str | None = None
    prefix = f"{source.package_rel}/" if source.package_rel and source.package_rel != "." else ""
    if prefix and plan_repo_rel.startswith(prefix):
        plan_pkg_rel = plan_repo_rel[len(prefix):]
    elif not prefix and plan_repo_rel:
        plan_pkg_rel = plan_repo_rel
    if plan_pkg_rel is None:
        problems.add(plan_label, "", "plan file must be inside the package directory")
    plan = None
    if plan_pkg_rel is not None:
        plan, plan_lines = load_yaml(plan_repo_rel, "plan.schema.json", label=plan_label)

    # --- tickets/*.yaml ---------------------------------------------------
    attempt_id = plan.get("attemptId") if isinstance(plan, dict) else None
    if attempt_id is None and isinstance(state_raw, dict) and isinstance(state_raw.get("attempt"), dict):
        attempt_id = state_raw["attempt"].get("id")
    ticket_lines: dict[str, dict[tuple[Any, ...], int]] = {}
    ticket_files = source.list_files("tickets", ".yaml")
    ticket_records: list[tuple[str, dict[str, Any], dict[tuple[Any, ...], int]]] = []
    if ticket_files is None:
        problems.add("tickets", "", "tickets/ directory is required")
    else:
        for name in ticket_files:
            rel = f"tickets/{name}"
            repo_rel = source.package_repo_path(rel)
            try:
                text = source.read_repo(repo_rel)
            except StateError as exc:
                problems.add(rel, "", str(exc))
                continue
            try:
                raw, lines = _parse_yaml(text, rel)
            except StateError as exc:
                problems.add_raw(str(exc))
                continue
            ticket_attempt = raw.get("attemptId")
            if (
                attempt_id is not None
                and isinstance(ticket_attempt, str)
                and ticket_attempt != attempt_id
            ):
                continue
            messages = _schema_messages(raw, "ticket.schema.json", rel, lines)
            if messages:
                problems.extend(messages)
                continue
            ticket_records.append((rel, raw, lines))
            ticket_lines[rel] = lines
        if attempt_id is not None and not ticket_records:
            problems.add("tickets", "", f"no Ticket belongs to Attempt {attempt_id}")
        if ticket_files is not None and attempt_id is None and not ticket_records:
            problems.add("tickets", "", "no Ticket files found")

    # --- contract-design.yaml --------------------------------------------
    contract_exists = source.exists("contract-design.yaml")
    contract_design, contract_lines = load_yaml(
        source.package_repo_path("contract-design.yaml"),
        "contract-design.schema.json",
        required=False,
        label="contract-design.yaml",
    ) if contract_exists else (None, None)

    # --- execution-findings.yaml -----------------------------------------
    execution_findings = None
    if source.exists("execution-findings.yaml"):
        execution_findings, _findings_lines = load_yaml(
            source.package_repo_path("execution-findings.yaml"),
            "execution-findings.schema.json",
            required=False,
            label="execution-findings.yaml",
        )

    # --- normalized acceptance (before cross-file checks) -----------------
    acceptance_norm: dict[str, Any] | None = None
    if isinstance(acceptance, dict):
        acceptance_norm = _normalize_acceptance(acceptance)
    if isinstance(contract_design, dict):
        contract_design = copy.deepcopy(contract_design)

    # --- cross-file and semantic checks ----------------------------------
    surface_ids: dict[str, dict[str, list[str]]] = {}
    if isinstance(package, dict):
        package = copy.deepcopy(package)
        package["assessment"]["contractDesign"].setdefault("reason", None)
        package["assessment"]["contractDesign"].setdefault("specSections", [])
        package["specGate"].setdefault("blockers", [])
        surface_ids = _check_package(
            problems,
            package,
            package_lines,
            source,
            headings,
            spec_label,
            contract_design,
            contract_exists,
            contract_lines,
        )
        if isinstance(acceptance_norm, dict) and contract_design is not None:
            _check_contract_surface_equality(problems, package, contract_design, surface_ids)

    if isinstance(acceptance_norm, dict):
        _check_acceptance(
            problems,
            acceptance_norm,
            acceptance_lines,
            acc_label,
            headings,
            spec_label,
            package,
        )

    if ticket_records:
        _check_tickets(
            problems,
            ticket_records,
            acceptance_norm,
            contract_design,
            headings,
            spec_label,
            acc_label,
            (
                package["assessment"]["contractDesign"]["disposition"]
                if isinstance(package, dict)
                else None
            ),
        )
    if isinstance(plan, dict):
        _check_plan(
            problems,
            plan,
            source,
            acceptance_norm,
            ticket_records,
            package,
            source.package_rel,
            plan_repo_rel,
        )

    state_norm: dict[str, Any] | None = None
    final_tickets = _finalize_tickets(ticket_records, ticket_lines) if ticket_records else []
    validation_acceptance = acceptance_norm
    live = False
    if check_state and state_override is not None and state_schema_ok and isinstance(state_raw, dict):
        from .attempt_store import _lifecycle_from_state

        attempt_row = state_raw.get("attempt")
        attempt_guess = attempt_row.get("id") if isinstance(attempt_row, dict) else None
        lifecycle = _lifecycle_from_state(state_raw, attempt_guess)
        frozen_commit: str | None = None
        if frozen_contract_commit is not None:
            try:
                frozen_commit = _validate_commit(source.repo_root, frozen_contract_commit)
            except StateError as exc:
                problems.add(STATE_REL, "acceptance", str(exc))
        elif lifecycle.frozen and isinstance(lifecycle.gate, dict):
            commit = lifecycle.gate.get("comparisonCommit")
            if isinstance(commit, str):
                try:
                    frozen_commit = _validate_commit(source.repo_root, commit)
                except StateError as exc:
                    problems.add(STATE_REL, "attemptHistory.gate.comparisonCommit", str(exc))
        if frozen_commit is not None:
            try:
                frozen_model = _load(source.package_dir, at=frozen_commit, check_state=True)
                validation_acceptance = frozen_model.acceptance
            except StateError as exc:
                problems.add(STATE_REL, "acceptance", f"frozen contract at {frozen_commit[:7]} failed validation: {exc}")
        live = validate_live_artifacts and not lifecycle.frozen and frozen_contract_commit is None
    if check_state and state_present and state_schema_ok and isinstance(state_raw, dict):
        state_norm = _check_state(
            problems,
            state_raw,
            source,
            plan,
            plan_repo_rel,
            validation_acceptance,
            final_tickets,
            contract_design,
            package,
            projections=projections,
            live=live,
        )

    # --- execution record (when state exists) -----------------------------
    if check_state and isinstance(state_norm, dict):
        _check_execution_record(problems, source, state_norm["attempt"]["id"])

    problems.raise_if_any()

    # --- build normalized model ------------------------------------------
    ticket_list = final_tickets
    tickets_by_id = {ticket["id"]: ticket for ticket in ticket_list}
    dependencies: dict[str, list[tuple[str, str]]] = {
        ticket["id"]: [
            (dep["kind"], dep["ticketId"]) for dep in ticket["blockingDependencies"]
        ]
        for ticket in ticket_list
    }
    plan_norm = None
    if isinstance(plan, dict):
        plan_norm = copy.deepcopy(plan)
        plan_norm["path"] = plan_repo_rel
        plan_norm["packagePath"] = plan_pkg_rel
    state_final = None
    if isinstance(state_norm, dict):
        state_final = state_norm

    model = PackageModel(
        package=package if isinstance(package, dict) else {},
        acceptance=acceptance_norm or {},
        contract_design=contract_design,
        plan=plan_norm or {},
        tickets=ticket_list,
        tickets_by_id=tickets_by_id,
        state=state_final,
        spec={
            "path": spec_label,
            "repoPath": spec_rel,
            "acceptancePath": acc_label,
            "acceptanceRepoPath": acc_rel,
            "text": spec_text or "",
            "headings": headings,
        },
        spec_headings=headings,
        spec_text=spec_text or "",
        package_dir=source.package_dir,
        repo_root=source.repo_root,
        at=source.commit,
        dependencies=dependencies,
        execution_findings=execution_findings,
    )
    hard_problems = _Problems()
    validation_model = replace(model, acceptance=validation_acceptance) if validation_acceptance is not acceptance_norm else model
    for issue in validate_contract_hard(validation_model):
        hard_problems.add(STATE_REL, "acceptance.contractBaseline", str(issue))
    if isinstance(state_final, dict):
        temp_model = replace(validation_model, state=state_final)
        for key, records in state_final["evidenceIndex"].items():
            for index, record in enumerate(records):
                for issue in validate_evidence_hard(temp_model, record):
                    hard_problems.add(STATE_REL, f"evidenceIndex.{key}[{index}]", str(issue))
    hard_problems.raise_if_any()
    return model


# ---------------------------------------------------------------------------
# Normalization helpers


def _normalize_acceptance(acceptance: dict[str, Any]) -> dict[str, Any]:
    journeys: list[dict[str, Any]] = []
    steps: dict[str, dict[str, Any]] = {}
    for journey in acceptance["journeys"]:
        evidence = journey["evidence"]
        norm_steps: list[dict[str, Any]] = []
        for step in journey["steps"]:
            norm_step = {
                "id": step["id"],
                "role": step["role"],
                "entryType": step["entryType"],
                "control": step.get("control"),
                "operationEntry": step["operationEntry"],
                "observationSurface": step["observationSurface"],
                "expected": step["expected"],
                "handoff": step.get("handoff"),
                "covers": list(step.get("covers", [])),
                "journeyId": journey["id"],
            }
            norm_steps.append(norm_step)
            steps.setdefault(norm_step["id"], norm_step)
        journeys.append({
            "id": journey["id"],
            "title": journey["title"],
            "preparation": journey.get("preparation"),
            "evidence": {
                "mode": evidence["mode"],
                "playwrightReason": evidence.get("playwrightReason"),
                "playwrightSteps": list(evidence.get("playwrightSteps", [])),
            },
            "steps": norm_steps,
        })
    variants = []
    for item in acceptance.get("journeyVariants", []):
        variants.append({
            "stepId": item["stepId"],
            "dataToRead": item.get("dataToRead"),
            "variants": [copy.deepcopy(row) for row in item.get("variants", [])],
            "notApplicableReason": item.get("notApplicableReason"),
        })
    rules = [copy.deepcopy(rule) for rule in acceptance["rules"]]
    suites = []
    for suite in acceptance["suites"]:
        norm_suite = copy.deepcopy(suite)
        norm_suite["covers"] = list(suite.get("covers", []))
        suites.append(norm_suite)
    rule_changes = acceptance["ruleChanges"]
    return {
        "schemaVersion": acceptance["schemaVersion"],
        "journeys": journeys,
        "steps": steps,
        "journeyVariants": variants,
        "rules": rules,
        "rulesById": {rule["id"]: rule for rule in rules},
        "suites": suites,
        "suitesById": {suite["id"]: suite for suite in suites},
        "unacceptedSections": list(acceptance["unacceptedSections"]),
        "safetyRationale": acceptance.get("safetyRationale"),
        "ruleChanges": {
            "mode": rule_changes["mode"],
            "changes": [copy.deepcopy(change) for change in rule_changes.get("changes", [])],
        },
    }


def _finalize_tickets(
    ticket_records: list[tuple[str, dict[str, Any], dict[tuple[Any, ...], int]]],
    ticket_lines: dict[str, dict[tuple[Any, ...], int]],
) -> list[dict[str, Any]]:
    del ticket_lines
    result: list[dict[str, Any]] = []
    for rel, raw, _lines in ticket_records:
        ticket = copy.deepcopy(raw)
        ticket["path"] = rel
        for reference in ticket["contractReferences"]:
            reference.setdefault("section", None)
            reference.setdefault("entryPoint", None)
        for criterion in ticket["acceptanceCriteria"]:
            criterion.setdefault("rules", [])
        for path in ticket["arrivalPaths"]:
            path["nodes"] = [copy.deepcopy(node) for node in path["nodes"]]
        ticket["coverage"]["rules"] = list(ticket["coverage"].get("rules", []))
        for dependency in ticket["blockingDependencies"]:
            dependency.setdefault("note", None)
        result.append(ticket)
    result.sort(key=lambda item: item["path"])
    return result


# ---------------------------------------------------------------------------
# Package / decision / contract-design checks


def _check_package(
    problems: _Problems,
    package: dict[str, Any],
    lines: dict[tuple[Any, ...], int] | None,
    source: _Source,
    headings: list[dict[str, Any]],
    spec_label: str,
    contract_design: dict[str, Any] | None,
    contract_exists: bool,
    contract_lines: dict[tuple[Any, ...], int] | None,
) -> dict[str, list[str]]:
    file = "package.yaml"
    if package["packageId"] != source.package_dir.name:
        problems.add(
            file,
            "packageId",
            f"packageId {package['packageId']!r} must match package directory name {source.package_dir.name!r}",
            lines=lines,
            parts=("packageId",),
        )
    surfaces = package["assessment"]["surfaces"]
    ids_by_category: dict[str, list[str]] = {}
    seen_ids: dict[str, tuple[str, int]] = {}
    for category in SURFACE_CATEGORIES:
        ids: list[str] = []
        for index, item in enumerate(surfaces[category]):
            identifier = item["id"]
            ids.append(identifier)
            if identifier in seen_ids:
                other_category, other_index = seen_ids[identifier]
                problems.add(
                    file,
                    f"assessment.surfaces.{category}[{index}].id",
                    f"surface ID {identifier!r} is duplicated (also in {other_category}[{other_index}])",
                    lines=lines,
                    parts=("assessment", "surfaces", category, index, "id"),
                )
            else:
                seen_ids[identifier] = (category, index)
        ids_by_category[category] = ids

    decision = package["assessment"]["decision"]
    directions_seen: set[str] = set()
    for index, direction in enumerate(decision["viableDirections"]):
        if direction["id"] in directions_seen:
            problems.add(
                file,
                f"assessment.decision.viableDirections[{index}].id",
                f"duplicate viableDirections id {direction['id']!r}",
                lines=lines,
                parts=("assessment", "decision", "viableDirections", index, "id"),
            )
        directions_seen.add(direction["id"])
    if decision["route"] == "no-contract":
        problems.add(
            file,
            "assessment.decision.route",
            "route=no-contract does not produce a package; remove the package or choose another route",
            lines=lines,
            parts=("assessment", "decision", "route"),
        )
    if decision["route"] == "spec-only" and decision["directionChanged"] is True:
        problems.add(
            file,
            "assessment.decision.directionChanged",
            "route=spec-only cannot declare directionChanged=true",
            lines=lines,
            parts=("assessment", "decision", "directionChanged"),
        )
    full_required = (
        decision["route"] == "initial"
        or decision["directionChanged"] is True
        or decision["productPromiseDelta"] != "none"
        or len(decision["viableDirections"]) >= 2
    )
    if full_required:
        if not source.exists("decision.md"):
            problems.add(
                file,
                "assessment.decision",
                "this decision requires decision.md (Focused PRD) but decision.md does not exist",
                lines=lines,
                parts=("assessment", "decision"),
            )
    else:
        current = decision.get("currentProductDefinition")
        if not isinstance(current, str) or not current.strip():
            problems.add(
                file,
                "assessment.decision.currentProductDefinition",
                "lightweight decision requires currentProductDefinition pointing to an existing repo-relative file or decision.md anchor",
                lines=lines,
                parts=("assessment", "decision", "currentProductDefinition"),
            )
        else:
            raw = current.strip()
            if raw.startswith("#"):
                if not source.exists("decision.md"):
                    problems.add(
                        file,
                        "assessment.decision.currentProductDefinition",
                        f"anchor {raw!r} points into decision.md, but decision.md does not exist",
                        lines=lines,
                        parts=("assessment", "decision", "currentProductDefinition"),
                    )
            else:
                try:
                    base, anchor = _clean_repo_path(raw, "currentProductDefinition", allow_anchor=True)
                    if base == "decision.md":
                        exists = source.exists("decision.md")
                    else:
                        exists = source.repo_exists(base, "blob")
                except StateError as exc:
                    problems.add(
                        file,
                        "assessment.decision.currentProductDefinition",
                        str(exc),
                        lines=lines,
                        parts=("assessment", "decision", "currentProductDefinition"),
                    )
                else:
                    if not exists:
                        problems.add(
                            file,
                            "assessment.decision.currentProductDefinition",
                            f"currentProductDefinition does not exist: {raw}",
                            lines=lines,
                            parts=("assessment", "decision", "currentProductDefinition"),
                        )

    spec_gate = package["specGate"]
    if spec_gate["status"] == "passed":
        if not isinstance(spec_gate.get("approvedBy"), str) or not spec_gate["approvedBy"].strip():
            problems.add(
                file,
                "specGate.approvedBy",
                "status=passed requires a non-empty approvedBy",
                lines=lines,
                parts=("specGate", "approvedBy"),
            )
        if not isinstance(spec_gate.get("approvedAt"), str) or DATE_RE.fullmatch(spec_gate["approvedAt"]) is None:
            problems.add(
                file,
                "specGate.approvedAt",
                "status=passed requires approvedAt in YYYY-MM-DD format",
                lines=lines,
                parts=("specGate", "approvedAt"),
            )

    contract_design_cfg = package["assessment"]["contractDesign"]
    disposition = contract_design_cfg["disposition"]
    any_surfaces = any(ids_by_category[category] for category in SURFACE_CATEGORIES)
    if not any_surfaces and disposition == "detailed":
        problems.add(
            file,
            "assessment.contractDesign.disposition",
            "surfaces are all empty; disposition must be not-required",
            lines=lines,
            parts=("assessment", "contractDesign", "disposition"),
        )
    if disposition == "detailed":
        if not contract_exists:
            problems.add(
                "contract-design.yaml",
                "",
                "file is required when package.yaml assessment.contractDesign.disposition=detailed",
                line=1,
            )
    else:
        if contract_exists:
            problems.add(
                "contract-design.yaml",
                "",
                "file must not exist when package.yaml assessment.contractDesign.disposition=not-required",
                line=1,
            )
        reason = contract_design_cfg.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            problems.add(
                file,
                "assessment.contractDesign.reason",
                "disposition=not-required requires a non-empty reason",
                lines=lines,
                parts=("assessment", "contractDesign", "reason"),
            )
        sections = contract_design_cfg.get("specSections") or []
        if not sections:
            problems.add(
                file,
                "assessment.contractDesign.specSections",
                "disposition=not-required requires a non-empty specSections list",
                lines=lines,
                parts=("assessment", "contractDesign", "specSections"),
            )
        else:
            for index, reference in enumerate(sections):
                heading = _resolve_chapter_reference(reference, headings)
                if heading is None:
                    problems.add(
                        file,
                        f"assessment.contractDesign.specSections[{index}]",
                        f"引用 {reference!r} 未能唯一解析到 spec.md 标题（§N/§N.M 或标题原文）",
                        lines=lines,
                        parts=("assessment", "contractDesign", "specSections", index),
                    )
    if disposition == "detailed":
        sections = contract_design_cfg.get("specSections") or []
        for index, reference in enumerate(sections):
            if _resolve_chapter_reference(reference, headings) is None:
                problems.add(
                    file,
                    f"assessment.contractDesign.specSections[{index}]",
                    f"引用 {reference!r} 未能唯一解析到 spec.md 标题（§N/§N.M 或标题原文）",
                    lines=lines,
                    parts=("assessment", "contractDesign", "specSections", index),
                )

    if contract_design is not None:
        _check_contract_design_duplicates(problems, contract_design, contract_lines)
    return ids_by_category


def _check_contract_design_duplicates(
    problems: _Problems,
    contract_design: dict[str, Any],
    lines: dict[tuple[Any, ...], int] | None,
) -> None:
    seen: dict[str, tuple[str, int]] = {}
    for category in SURFACE_CATEGORIES:
        for index, item in enumerate(contract_design[category]):
            identifier = item["id"]
            if identifier in seen:
                other_category, other_index = seen[identifier]
                problems.add(
                    "contract-design.yaml",
                    f"{category}[{index}].id",
                    f"object ID {identifier!r} is duplicated (also in {other_category}[{other_index}])",
                    lines=lines,
                    parts=(category, index, "id"),
                )
            else:
                seen[identifier] = (category, index)


def _check_contract_surface_equality(
    problems: _Problems,
    package: dict[str, Any],
    contract_design: dict[str, Any],
    ids_by_category: dict[str, list[str]],
) -> None:
    if package["assessment"]["contractDesign"]["disposition"] != "detailed":
        return
    for category in SURFACE_CATEGORIES:
        declared = ids_by_category.get(category, [])
        actual = [item["id"] for item in contract_design[category]]
        missing = [item for item in declared if item not in actual]
        extra = [item for item in actual if item not in declared]
        for identifier in missing:
            problems.add(
                "contract-design.yaml",
                f"{category}",
                f"missing surface ID {identifier!r} declared in package.yaml assessment.surfaces.{category}",
            )
        for identifier in extra:
            problems.add(
                "contract-design.yaml",
                f"{category}",
                f"surface ID {identifier!r} is not declared in package.yaml assessment.surfaces.{category}",
            )


# ---------------------------------------------------------------------------
# Acceptance checks


def _check_acceptance(
    problems: _Problems,
    acceptance: dict[str, Any],
    lines: dict[tuple[Any, ...], int] | None,
    file: str,
    headings: list[dict[str, Any]],
    spec_label: str,
    package: dict[str, Any] | None,
) -> None:
    journey_ids: set[str] = set()
    step_ids: dict[str, tuple[str, int]] = {}
    for ji, journey in enumerate(acceptance["journeys"]):
        journey_id = journey["id"]
        if journey_id in journey_ids:
            problems.add(
                file,
                f"journeys[{ji}].id",
                f"duplicate Journey ID {journey_id!r}",
                lines=lines,
                parts=("journeys", ji, "id"),
            )
        journey_ids.add(journey_id)
        evidence = journey["evidence"]
        own_step_ids = [step["id"] for step in journey["steps"]]
        if evidence["mode"] == "playwright":
            reason = evidence.get("playwrightReason")
            if not isinstance(reason, str) or not reason.strip():
                problems.add(
                    file,
                    f"journeys[{ji}].evidence.playwrightReason",
                    "mode=playwright requires a non-empty playwrightReason",
                    lines=lines,
                    parts=("journeys", ji, "evidence", "playwrightReason"),
                )
            psteps = evidence.get("playwrightSteps") or []
            if not psteps:
                problems.add(
                    file,
                    f"journeys[{ji}].evidence.playwrightSteps",
                    "mode=playwright requires a non-empty playwrightSteps list",
                    lines=lines,
                    parts=("journeys", ji, "evidence", "playwrightSteps"),
                )
            for pi, step_id in enumerate(psteps):
                if step_id not in own_step_ids:
                    problems.add(
                        file,
                        f"journeys[{ji}].evidence.playwrightSteps[{pi}]",
                        f"{step_id!r} is not a step of Journey {journey_id}",
                        lines=lines,
                        parts=("journeys", ji, "evidence", "playwrightSteps", pi),
                    )
            if isinstance(reason, str) and reason.strip() and psteps:
                if not any(step_id in reason for step_id in psteps):
                    problems.add(
                        file,
                        f"journeys[{ji}].evidence.playwrightReason",
                        "playwrightReason must name at least one step from playwrightSteps",
                        lines=lines,
                        parts=("journeys", ji, "evidence", "playwrightReason"),
                    )
        if all(step["entryType"] == "record" for step in journey["steps"]):
            problems.add(
                file,
                f"journeys[{ji}].steps",
                f"Journey {journey_id} cannot consist only of record steps",
                lines=lines,
                parts=("journeys", ji, "steps"),
            )
        for si, step in enumerate(journey["steps"]):
            step_id = step["id"]
            expected_id = f"{journey_id}-S{si + 1}"
            if step_id != expected_id:
                problems.add(
                    file,
                    f"journeys[{ji}].steps[{si}].id",
                    f"step ID must be {expected_id!r} (ordered contiguous <Journey>-S<m>)",
                    lines=lines,
                    parts=("journeys", ji, "steps", si, "id"),
                )
            if step_id in step_ids:
                other_journey, other_index = step_ids[step_id]
                problems.add(
                    file,
                    f"journeys[{ji}].steps[{si}].id",
                    f"duplicate Journey step ID {step_id!r} (also in {other_journey} step {other_index + 1})",
                    lines=lines,
                    parts=("journeys", ji, "steps", si, "id"),
                )
            else:
                step_ids[step_id] = (journey_id, si)
            entry_type = step["entryType"]
            if si == 0 and entry_type == "record":
                problems.add(
                    file,
                    f"journeys[{ji}].steps[{si}].entryType",
                    f"第 1 步 {step_id} 不能是 record",
                    lines=lines,
                    parts=("journeys", ji, "steps", si, "entryType"),
                )
            if si == 0 and step.get("handoff") is not None:
                problems.add(
                    file,
                    f"journeys[{ji}].steps[{si}].handoff",
                    f"第 1 步 {step_id} 的 handoff 必须为 null",
                    lines=lines,
                    parts=("journeys", ji, "steps", si, "handoff"),
                )
            control = step.get("control")
            if entry_type == "page":
                if not isinstance(control, str) or not control.strip():
                    problems.add(
                        file,
                        f"journeys[{ji}].steps[{si}].control",
                        f"page 步 {step_id} 必须填写非空 control",
                        lines=lines,
                        parts=("journeys", ji, "steps", si, "control"),
                    )
            elif control is not None:
                problems.add(
                    file,
                    f"journeys[{ji}].steps[{si}].control",
                    f"{entry_type} 步 {step_id} 的 control 必须为 null",
                    lines=lines,
                    parts=("journeys", ji, "steps", si, "control"),
                )

    variant_steps: set[str] = set()
    for vi, variant in enumerate(acceptance["journeyVariants"]):
        step_id = variant["stepId"]
        if step_id not in acceptance["steps"]:
            problems.add(
                file,
                f"journeyVariants[{vi}].stepId",
                f"stepId {step_id!r} does not exist in acceptance.yaml journeys[].steps",
                lines=lines,
                parts=("journeyVariants", vi, "stepId"),
            )
        if step_id in variant_steps:
            problems.add(
                file,
                f"journeyVariants[{vi}].stepId",
                f"duplicate journeyVariants entry for step {step_id!r}",
                lines=lines,
                parts=("journeyVariants", vi, "stepId"),
            )
        variant_steps.add(step_id)
        has_variants = bool(variant.get("variants"))
        has_reason = isinstance(variant.get("notApplicableReason"), str) and bool(variant["notApplicableReason"].strip())
        if has_variants and has_reason:
            problems.add(
                file,
                f"journeyVariants[{vi}]",
                "variants and notApplicableReason are mutually exclusive",
                lines=lines,
                parts=("journeyVariants", vi),
            )
        elif not has_variants and not has_reason:
            problems.add(
                file,
                f"journeyVariants[{vi}]",
                "each entry must provide either variants or notApplicableReason",
                lines=lines,
                parts=("journeyVariants", vi),
            )
        if has_variants and not (isinstance(variant.get("dataToRead"), str) and variant["dataToRead"].strip()):
            problems.add(
                file,
                f"journeyVariants[{vi}].dataToRead",
                "dataToRead is required when variants are present",
                lines=lines,
                parts=("journeyVariants", vi, "dataToRead"),
            )

    suite_ids: set[str] = set()
    for si, suite in enumerate(acceptance["suites"]):
        if suite["id"] in suite_ids:
            problems.add(
                file,
                f"suites[{si}].id",
                f"duplicate suite ID {suite['id']!r}",
                lines=lines,
                parts=("suites", si, "id"),
            )
        suite_ids.add(suite["id"])

    rule_ids: set[str] = set()
    covered: set[int] = set()
    not_required: set[int] = set()
    for ri, rule in enumerate(acceptance["rules"]):
        rule_id = rule["id"]
        if rule_id in rule_ids:
            problems.add(
                file,
                f"rules[{ri}].id",
                f"duplicate Rule ID {rule_id!r}",
                lines=lines,
                parts=("rules", ri, "id"),
            )
        rule_ids.add(rule_id)
        if rule["suiteId"] not in suite_ids:
            problems.add(
                file,
                f"rules[{ri}].suiteId",
                f"unknown required suite: {rule['suiteId']}",
                lines=lines,
                parts=("rules", ri, "suiteId"),
            )
        for sj, reference in enumerate(rule["source"]):
            heading = _resolve_chapter_reference(reference, headings)
            if heading is None:
                problems.add(
                    file,
                    f"rules[{ri}].source[{sj}]",
                    f"引用 {reference!r} 未能唯一解析到 {spec_label} 标题（§N/§N.M 或标题原文）",
                    lines=lines,
                    parts=("rules", ri, "source", sj),
                )
            else:
                covered.add(heading["index"])

    seen_unaccepted: dict[str, int] = {}
    seen_unaccepted_headings: dict[int, int] = {}
    for ui, reference in enumerate(acceptance["unacceptedSections"]):
        heading = _resolve_chapter_reference(reference, headings)
        if heading is None:
            problems.add(
                file,
                f"unacceptedSections[{ui}]",
                f"引用 {reference!r} 未能唯一解析到 {spec_label} 标题（§N/§N.M 或标题原文）",
                lines=lines,
                parts=("unacceptedSections", ui),
            )
            continue
        if reference in seen_unaccepted:
            problems.add(
                file,
                f"unacceptedSections[{ui}]",
                f"duplicate unacceptedSections entry {reference!r} (also at index {seen_unaccepted[reference]})",
                lines=lines,
                parts=("unacceptedSections", ui),
            )
        elif heading["index"] in seen_unaccepted_headings:
            problems.add(
                file,
                f"unacceptedSections[{ui}]",
                f"entry {reference!r} resolves to the same heading as index {seen_unaccepted_headings[heading['index']]}",
                lines=lines,
                parts=("unacceptedSections", ui),
            )
        seen_unaccepted.setdefault(reference, ui)
        seen_unaccepted_headings.setdefault(heading["index"], ui)
        not_required.add(heading["index"])

    for finding in chapter_coverage_findings(headings, covered, not_required, spec_label):
        problems.add_raw(finding)

    has_package_safety = any(
        suite["kind"] == "safety" and suite["scope"] == "package"
        for suite in acceptance["suites"]
    )
    risk_signals = package["assessment"]["riskSignals"] if isinstance(package, dict) else []
    triggers = sorted(SAFETY_SUITE_SIGNALS.intersection(risk_signals))
    if triggers and not has_package_safety:
        problems.add(
            file,
            "suites",
            "riskSignals 命中 "
            + ", ".join(triggers)
            + "（package.yaml: assessment.riskSignals）时必须至少有一个 kind=safety, scope=package 套件",
        )
    if not has_package_safety:
        rationale = acceptance.get("safetyRationale")
        if not isinstance(rationale, str) or not rationale.strip():
            problems.add(
                file,
                "safetyRationale",
                "无包级 safety 套件（kind=safety, scope=package）时 safetyRationale 必须写明非空理由",
                lines=lines,
                parts=("safetyRationale",),
            )

    rule_changes = acceptance["ruleChanges"]
    changes = rule_changes.get("changes", [])
    if rule_changes["mode"] == "changes":
        if not changes:
            problems.add(
                file,
                "ruleChanges.changes",
                "mode=changes requires a non-empty changes list",
                lines=lines,
                parts=("ruleChanges", "changes"),
            )
    elif changes:
        problems.add(
            file,
            "ruleChanges.changes",
            f"mode={rule_changes['mode']} requires changes to be empty or omitted",
            lines=lines,
            parts=("ruleChanges", "changes"),
        )


# ---------------------------------------------------------------------------
# Ticket checks


def _check_tickets(
    problems: _Problems,
    ticket_records: list[tuple[str, dict[str, Any], dict[tuple[Any, ...], int]]],
    acceptance: dict[str, Any] | None,
    contract_design: dict[str, Any] | None,
    headings: list[dict[str, Any]],
    spec_label: str,
    acceptance_label: str = "acceptance.yaml",
    contract_disposition: str | None = None,
) -> None:
    ticket_ids: set[str] = set()
    claimed_steps: set[str] = set()
    claimed_suites: set[str] = set()
    contract_object_ids: set[str] = set()
    if isinstance(contract_design, dict):
        for category in SURFACE_CATEGORIES:
            contract_object_ids.update(item["id"] for item in contract_design[category])
    ac_rule_ids = set(acceptance["rulesById"]) if isinstance(acceptance, dict) else set()
    step_map = acceptance["steps"] if isinstance(acceptance, dict) else {}
    suite_map = acceptance["suitesById"] if isinstance(acceptance, dict) else {}

    for rel, raw, lines in ticket_records:
        ticket_id = raw["id"]
        if ticket_id in ticket_ids:
            problems.add(rel, "id", f"duplicate Ticket ID {ticket_id!r}", lines=lines, parts=("id",))
        ticket_ids.add(ticket_id)

        batch = raw["batchEstimate"]
        if batch["batches"] > 1 and not batch.get("cutPoints"):
            problems.add(
                rel,
                "batchEstimate.cutPoints",
                "batches > 1 requires a non-empty cutPoints list",
                lines=lines,
                parts=("batchEstimate", "cutPoints"),
            )

        for ri, reference in enumerate(raw["contractReferences"]):
            file_name = reference["file"]
            section = reference.get("section")
            entry_point = reference.get("entryPoint")
            if file_name == "contract-design.yaml":
                if contract_design is None:
                    problems.add(
                        rel,
                        f"contractReferences[{ri}].file",
                        "contract-design.yaml 不存在"
                        + (f"（assessment.contractDesign.disposition={contract_disposition}）" if contract_disposition else "")
                        + "时不得引用 file=contract-design.yaml",
                        lines=lines,
                        parts=("contractReferences", ri, "file"),
                    )
                if not isinstance(entry_point, str) or not entry_point.strip():
                    problems.add(
                        rel,
                        f"contractReferences[{ri}].entryPoint",
                        "file=contract-design.yaml requires a non-empty entryPoint",
                        lines=lines,
                        parts=("contractReferences", ri, "entryPoint"),
                    )
                elif contract_design is not None and entry_point not in contract_object_ids:
                    problems.add(
                        rel,
                        f"contractReferences[{ri}].entryPoint",
                        f"entryPoint {entry_point!r} does not match any object id in contract-design.yaml",
                        lines=lines,
                        parts=("contractReferences", ri, "entryPoint"),
                    )
            else:
                if entry_point is not None:
                    problems.add(
                        rel,
                        f"contractReferences[{ri}].entryPoint",
                        f"entryPoint must be omitted for file={file_name}",
                        lines=lines,
                        parts=("contractReferences", ri, "entryPoint"),
                    )
                if not isinstance(section, str) or not section.strip():
                    problems.add(
                        rel,
                        f"contractReferences[{ri}].section",
                        f"file={file_name} requires a section reference",
                        lines=lines,
                        parts=("contractReferences", ri, "section"),
                    )
            if isinstance(section, str) and section.strip():
                if _resolve_chapter_reference(section, headings) is None:
                    problems.add(
                        rel,
                        f"contractReferences[{ri}].section",
                        f"引用 {section!r} 未能唯一解析到 {spec_label} 标题（§N/§N.M 或标题原文）",
                        lines=lines,
                        parts=("contractReferences", ri, "section"),
                    )

        ac_ids: set[str] = set()
        for ai, criterion in enumerate(raw["acceptanceCriteria"]):
            ac_id = criterion["id"]
            if ac_id in ac_ids:
                problems.add(
                    rel,
                    f"acceptanceCriteria[{ai}].id",
                    f"duplicate acceptance criterion ID {ac_id!r}",
                    lines=lines,
                    parts=("acceptanceCriteria", ai, "id"),
                )
            ac_ids.add(ac_id)
            for rj, rule_id in enumerate(criterion.get("rules", [])):
                if isinstance(acceptance, dict) and rule_id not in ac_rule_ids:
                    problems.add(
                        rel,
                        f"acceptanceCriteria[{ai}].rules[{rj}]",
                        f"references unknown acceptance rule: {rule_id}",
                        lines=lines,
                        parts=("acceptanceCriteria", ai, "rules", rj),
                    )

        for pi, path in enumerate(raw["arrivalPaths"]):
            if path["acceptanceCriterionId"] not in ac_ids:
                problems.add(
                    rel,
                    f"arrivalPaths[{pi}].acceptanceCriterionId",
                    f"references unknown acceptance criterion: {path['acceptanceCriterionId']}",
                    lines=lines,
                    parts=("arrivalPaths", pi, "acceptanceCriterionId"),
                )

        coverage = raw["coverage"]
        for sj, step_id in enumerate(coverage["journeySteps"]):
            if isinstance(acceptance, dict) and step_id not in step_map:
                problems.add(
                    rel,
                    f"coverage.journeySteps[{sj}]",
                    f"references unknown Journey step: {step_id}",
                    lines=lines,
                    parts=("coverage", "journeySteps", sj),
                )
            claimed_steps.add(step_id)
        for sj, suite_id in enumerate(coverage["suites"]):
            if isinstance(acceptance, dict) and suite_id not in suite_map:
                problems.add(
                    rel,
                    f"coverage.suites[{sj}]",
                    f"references unknown suite: {suite_id}",
                    lines=lines,
                    parts=("coverage", "suites", sj),
                )
            claimed_suites.add(suite_id)
        for sj, rule_id in enumerate(coverage.get("rules", [])):
            if isinstance(acceptance, dict) and rule_id not in ac_rule_ids:
                problems.add(
                    rel,
                    f"coverage.rules[{sj}]",
                    f"references unknown acceptance rule: {rule_id}",
                    lines=lines,
                    parts=("coverage", "rules", sj),
                )
        if not coverage["journeySteps"] and not coverage["suites"]:
            problems.add(
                rel,
                "coverage",
                "Journey steps and Suites cannot both be empty（至少认领一个 Journey step 或 Suite）",
                lines=lines,
                parts=("coverage",),
            )

    if ticket_records and isinstance(acceptance, dict):
        # Claim coverage: every step and every ticket-scope suite needs an owner.
        for ji, journey in enumerate(acceptance["journeys"]):
            for si, step in enumerate(journey["steps"]):
                if step["id"] not in claimed_steps:
                    problems.add(
                        acceptance_label,
                        f"journeys[{ji}].steps[{si}].id",
                        f"Journey step {step['id']} has no Ticket Coverage（每个 Journey step 必须被至少一张 Ticket 的 coverage.journeySteps 认领）",
                    )
        for si, suite in enumerate(acceptance["suites"]):
            if suite["scope"] == "ticket" and suite["id"] not in claimed_suites:
                problems.add(
                    acceptance_label,
                    f"suites[{si}].id",
                    f"ticket-scope suite {suite['id']} has no Ticket Coverage（必须在某张 Ticket 的 coverage.suites 中认领）",
                )

    # Dependency references and cycles.
    for rel, raw, lines in ticket_records:
        for i, dependency in enumerate(raw["blockingDependencies"]):
            if dependency["ticketId"] not in ticket_ids:
                problems.add(
                    rel,
                    f"blockingDependencies[{i}].ticketId",
                    f"unknown Ticket dependency: {dependency['ticketId']}",
                    lines=lines,
                    parts=("blockingDependencies", i, "ticketId"),
                )
    graph = {
        raw["id"]: [
            dep["ticketId"] for dep in raw["blockingDependencies"] if dep["ticketId"] in ticket_ids
        ]
        for _rel, raw, _lines in ticket_records
    }
    cycle = _find_cycle(graph)
    if cycle:
        first = cycle[-1]
        rel_next = next((rel for rel, raw, _ in ticket_records if raw["id"] == first), "tickets")
        problems.add(rel_next, "blockingDependencies", "Ticket dependency graph contains a cycle: " + " -> ".join(cycle))


def _find_cycle(graph: dict[str, list[str]]) -> list[str] | None:
    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        if node in visiting:
            index = stack.index(node)
            return [*stack[index:], node]
        if node in visited:
            return None
        visiting.add(node)
        stack.append(node)
        for dependency in graph.get(node, []):
            found = visit(dependency)
            if found:
                return found
        stack.pop()
        visiting.remove(node)
        visited.add(node)
        return None

    for node in graph:
        found = visit(node)
        if found:
            return found
    return None


# ---------------------------------------------------------------------------
# Plan checks


def _check_plan(
    problems: _Problems,
    plan: dict[str, Any],
    source: _Source,
    acceptance: dict[str, Any] | None,
    ticket_records: list[tuple[str, dict[str, Any], dict[tuple[Any, ...], int]]],
    package: dict[str, Any] | None,
    package_rel: str,
    plan_repo_rel: str | None,
) -> None:
    file = source.package_label(plan_repo_rel) if plan_repo_rel else "plan.yaml"
    lines: dict[tuple[Any, ...], int] | None = None
    # Re-parse lines for locations only when the working tree/commit text is available.
    try:
        if plan_repo_rel and source.repo_exists(plan_repo_rel, "blob"):
            _data, lines = _parse_yaml(source.read_repo(plan_repo_rel), file)
    except StateError:
        lines = None
    ticket_by_id = {raw["id"]: raw for _rel, raw, _lines in ticket_records}

    seen_predecessors: set[str] = set()
    for index, item in enumerate(plan["predecessors"]):
        try:
            normalized, anchor = _clean_repo_path(item, f"predecessors[{index}]")
            if anchor:
                raise StateError("predecessor must not contain a text anchor")
        except StateError as exc:
            problems.add(file, f"predecessors[{index}]", str(exc), lines=lines, parts=("predecessors", index))
            continue
        if normalized == package_rel:
            problems.add(
                file,
                f"predecessors[{index}]",
                "a package cannot declare itself as a predecessor",
                lines=lines,
                parts=("predecessors", index),
            )
            continue
        if not source.repo_exists(normalized, "tree"):
            problems.add(
                file,
                f"predecessors[{index}]",
                f"predecessor must be an existing repository-relative directory: {normalized}",
                lines=lines,
                parts=("predecessors", index),
            )
        if normalized in seen_predecessors:
            problems.add(
                file,
                f"predecessors[{index}]",
                f"duplicate predecessor: {normalized}",
                lines=lines,
                parts=("predecessors", index),
            )
        seen_predecessors.add(normalized)

    for index, entry in enumerate(plan["schedule"]):
        if entry["ticketId"] not in ticket_by_id:
            problems.add(
                file,
                f"schedule[{index}].ticketId",
                f"unknown Ticket ID: {entry['ticketId']}",
                lines=lines,
                parts=("schedule", index, "ticketId"),
            )
    harness = plan["harness"]
    first = harness["firstVisibleStep"]
    if acceptance is not None:
        step = acceptance["steps"].get(first["step"])
        if step is None:
            problems.add(
                file,
                "harness.firstVisibleStep.step",
                f"Step {first['step']!r} does not exist in acceptance.yaml",
                lines=lines,
                parts=("harness", "firstVisibleStep", "step"),
            )
        elif step["entryType"] not in {"page", "file"}:
            problems.add(
                file,
                "harness.firstVisibleStep.step",
                f"First visible step {first['step']} 必须为 page 或 file 入口类型（实际 {step['entryType']}）",
                lines=lines,
                parts=("harness", "firstVisibleStep", "step"),
            )
    if ticket_by_id and first["ticketId"] not in ticket_by_id:
        problems.add(
            file,
            "harness.firstVisibleStep.ticketId",
            f"unknown Ticket ID: {first['ticketId']}",
            lines=lines,
            parts=("harness", "firstVisibleStep", "ticketId"),
        )

    for vi, item in enumerate(plan["plannedVerification"]):
        for oi, owner in enumerate(item["evidenceOwners"]):
            if ticket_by_id and owner not in ticket_by_id:
                problems.add(
                    file,
                    f"plannedVerification[{vi}].evidenceOwners[{oi}]",
                    f"unknown Ticket ID: {owner}",
                    lines=lines,
                    parts=("plannedVerification", vi, "evidenceOwners", oi),
                )

    bundle = plan["bundleReview"]
    if bundle["ownerApproval"]["status"] == "approved":
        statement = bundle["ownerApproval"].get("statement")
        if not isinstance(statement, str) or not statement.strip():
            problems.add(
                file,
                "bundleReview.ownerApproval.statement",
                "status=approved requires a non-empty statement",
                lines=lines,
                parts=("bundleReview", "ownerApproval", "statement"),
            )
    risk_signals = package["assessment"]["riskSignals"] if isinstance(package, dict) else []
    if risk_signals and bundle["mode"] != "full-review":
        problems.add(
            file,
            "bundleReview.mode",
            "riskSignals 非空（package.yaml: assessment.riskSignals）时 bundleReview.mode 必须为 full-review，不能是 admission",
            lines=lines,
            parts=("bundleReview", "mode"),
        )


# ---------------------------------------------------------------------------
# State checks


def _check_state(
    problems: _Problems,
    state: dict[str, Any],
    source: _Source,
    plan: dict[str, Any] | None,
    plan_repo_rel: str | None,
    acceptance: dict[str, Any] | None,
    tickets: list[dict[str, Any]],
    contract_design: dict[str, Any] | None,
    package: dict[str, Any] | None,
    *,
    projections: bool = False,
    live: bool = False,
) -> dict[str, Any]:
    file = STATE_REL
    normalized = copy.deepcopy(state)
    attempt = normalized["attempt"]
    attempt_id = attempt["id"]

    try:
        state_plan_norm, anchor = _clean_repo_path(attempt["plan"], "attempt.plan")
        if anchor:
            raise StateError("attempt.plan must not contain a text anchor")
    except StateError as exc:
        problems.add(file, "attempt.plan", str(exc))
        state_plan_norm = None
    if state_plan_norm is not None:
        attempt["plan"] = state_plan_norm
        prefix = f"{source.package_rel}/" if source.package_rel and source.package_rel != "." else ""
        if prefix and not state_plan_norm.startswith(prefix):
            problems.add(
                file,
                "attempt.plan",
                f"plan must be inside the package directory: {state_plan_norm}",
            )
        elif not source.repo_exists(state_plan_norm, "blob"):
            problems.add(file, "attempt.plan", f"plan does not exist: {state_plan_norm}")
        if plan_repo_rel is not None and state_plan_norm != plan_repo_rel:
            problems.add(
                file,
                "attempt.plan",
                f"attempt.plan {state_plan_norm!r} does not match loaded plan {plan_repo_rel!r}",
            )
    if isinstance(plan, dict) and plan.get("attemptId") != attempt_id:
        problems.add(
            file,
            "attempt.id",
            f"state attempt.id {attempt_id!r} does not match plan.yaml attemptId {plan.get('attemptId')!r}",
        )

    # attemptHistory
    history = normalized["attemptHistory"]
    history_ids: list[str] = []
    for index, row in enumerate(history):
        row_id = row["id"]
        history_ids.append(row_id)
        try:
            row_plan, anchor = _clean_repo_path(row["plan"], f"attemptHistory[{index}].plan")
            if anchor:
                raise StateError("plan must not contain a text anchor")
        except StateError as exc:
            problems.add(file, f"attemptHistory[{index}].plan", str(exc))
        else:
            row["plan"] = row_plan
            prefix = f"{source.package_rel}/" if source.package_rel and source.package_rel != "." else ""
            if prefix and not row_plan.startswith(prefix):
                problems.add(
                    file,
                    f"attemptHistory[{index}].plan",
                    f"plan must be inside the package directory: {row_plan}",
                )
            elif not source.repo_exists(row_plan, "blob"):
                problems.add(file, f"attemptHistory[{index}].plan", f"plan does not exist: {row_plan}")
            if row_id == attempt_id and state_plan_norm is not None and row_plan != state_plan_norm:
                problems.add(
                    file,
                    f"attemptHistory[{index}].plan",
                    f"current Attempt plan must equal attempt.plan {state_plan_norm!r}",
                )
        expected_record = f"execution/{row_id}/execution-record.jsonl"
        if row["executionRecord"] != expected_record:
            problems.add(
                file,
                f"attemptHistory[{index}].executionRecord",
                f"executionRecord must be {expected_record!r}",
            )
        gate = row.get("gate")
        if isinstance(gate, dict):
            deltas = gate.get("durableDeltas") or []
            if not deltas:
                reason = gate.get("noDurableDeltaReason")
                if not isinstance(reason, str) or not reason.strip():
                    problems.add(
                        file,
                        f"attemptHistory[{index}].gate.noDurableDeltaReason",
                        "noDurableDeltaReason is required and non-empty when durableDeltas is empty",
                    )
    if len(set(history_ids)) != len(history_ids):
        problems.add(file, "attemptHistory", "attemptHistory ids must be unique")
    if attempt_id not in history_ids:
        problems.add(file, "attemptHistory", f"attemptHistory must include current Attempt {attempt_id!r}")
    elif history_ids[-1] != attempt_id:
        problems.add(file, f"attemptHistory[{len(history) - 1}].id", "attemptHistory must end with current Attempt")

    # tickets state records and exact key set
    from .attempt_store import _valid_successor
    from .journey_evidence import _package_relative_artifact

    state_tickets = normalized["tickets"]
    ticket_ids = {ticket["id"] for ticket in tickets}
    for missing in sorted(ticket_ids - set(state_tickets)):
        problems.add(file, f"tickets.{missing}", "Ticket state is missing for current Attempt Ticket")
    for extra in sorted(set(state_tickets) - ticket_ids):
        problems.add(file, f"tickets.{extra}", "state Ticket does not exist in current Attempt tickets/*.yaml")
    for ticket_id, row in state_tickets.items():
        path = f"tickets.{ticket_id}"
        status = row.get("state")
        if status not in TICKET_STATES:
            problems.add(file, path, f"invalid Ticket state record: {ticket_id}")
            continue
        if status == "RETIRED":
            allowed = {"state", "disposition", "evidence"} | ({"successor"} if row.get("disposition") == "superseded" else set())
            if set(row) != allowed or row.get("disposition") not in DISPOSITIONS or not isinstance(row.get("evidence"), str):
                problems.add(file, path, f"RETIRED Ticket {ticket_id} requires disposition")
                continue
            try:
                _repo_relative(source.repo_root, row["evidence"], f"RETIRED {ticket_id} evidence", must_exist=live)
            except StateError as exc:
                problems.add(file, f"{path}.evidence", str(exc))
            if row["disposition"] == "superseded" and not _valid_successor(
                source.package_dir, row.get("successor"), ticket_id, attempt_id, ticket_ids
            ):
                problems.add(
                    file, path,
                    f"RETIRED superseded Ticket {ticket_id} requires a valid successor (same-attempt Ticket ID or <attempt>/<ticket>)",
                )
        elif status == "SATISFIED":
            acceptance_row = row.get("acceptance")
            acceptance_fields = {"revision"} | ({"environment"} if isinstance(acceptance_row, dict) and "environment" in acceptance_row else set())
            if set(row) != {"state", "acceptance"} or not isinstance(acceptance_row, dict) or set(acceptance_row) != acceptance_fields:
                problems.add(file, path, f"SATISFIED Ticket {ticket_id} requires acceptance revision")
                continue
            try:
                _validate_commit(source.repo_root, acceptance_row["revision"])
            except StateError as exc:
                problems.add(file, f"{path}.acceptance.revision", str(exc))
            if "environment" in acceptance_row and (
                not isinstance(acceptance_row["environment"], str) or not acceptance_row["environment"].strip()
            ):
                problems.add(
                    file, f"{path}.acceptance.environment",
                    f"SATISFIED Ticket {ticket_id} acceptance environment must be non-empty",
                )
        elif status == "BLOCKED":
            if set(row) != {"state", "evidence"} or not isinstance(row.get("evidence"), str):
                problems.add(file, path, f"BLOCKED Ticket {ticket_id} requires evidence")
                continue
            try:
                _repo_relative(source.repo_root, row["evidence"], f"BLOCKED {ticket_id} evidence", must_exist=live)
            except StateError as exc:
                problems.add(file, f"{path}.evidence", str(exc))
        elif status == "NEEDS-REVALIDATION":
            if set(row) not in ({"state"}, {"state", "evidence"}):
                problems.add(file, path, f"invalid NEEDS-REVALIDATION record: {ticket_id}")
                continue
            if "evidence" in row:
                try:
                    _repo_relative(source.repo_root, row["evidence"], f"revalidation {ticket_id} evidence", must_exist=live)
                except StateError as exc:
                    problems.add(file, f"{path}.evidence", str(exc))
        elif status == "PENDING" and set(row) != {"state"}:
            problems.add(file, path, f"invalid Ticket state record: {ticket_id}")
    for retired_ticket, row in state_tickets.items():
        if row.get("state") != "RETIRED" or row.get("disposition") != "superseded":
            continue
        inbound = [
            (ticket["id"], dependency["kind"])
            for ticket in tickets
            for dependency in ticket.get("blockingDependencies", [])
            if dependency["ticketId"] == retired_ticket
        ]
        if inbound:
            problems.add(
                file, f"tickets.{retired_ticket}",
                f"superseded Ticket {retired_ticket} still has inbound edges: {inbound}",
            )

    # activeCheckpoints subjects + evidence path syntax
    checkpoints = normalized["activeCheckpoints"]
    for subject, value in checkpoints.items():
        if subject != "attempt":
            match = re.fullmatch(r"ticket:([^\s]+)", subject)
            if match is None or match.group(1) not in state_tickets:
                problems.add(file, f"activeCheckpoints.{subject}", "invalid active checkpoint subject")
        for ei, item in enumerate(value.get("evidence", [])):
            try:
                _repo_relative(source.repo_root, item, f"checkpoint {subject} evidence", must_exist=live)
            except StateError as exc:
                problems.add(file, f"activeCheckpoints.{subject}.evidence[{ei}]", str(exc))

    # evidenceIndex references against acceptance/tickets
    steps = acceptance["steps"] if isinstance(acceptance, dict) else {}
    suites = acceptance["suitesById"] if isinstance(acceptance, dict) else {}
    entry_surface = {"page": "page", "file": "file", "record": "log"}
    for key, records in normalized["evidenceIndex"].items():
        for index, record in enumerate(records):
            if not isinstance(record, dict):
                problems.add(file, f"evidenceIndex.{key}[{index}]", "evidence record must be an object")
                continue
            base = f"evidenceIndex.{key}[{index}]"
            kind = record.get("kind")
            derived_key = _derive_evidence_key(record)
            if derived_key is None:
                problems.add(file, f"{base}.kind", f"unknown evidence kind: {kind!r}")
            elif derived_key != key:
                problems.add(
                    file,
                    f"{base}.evidenceKey",
                    f"evidenceKey mismatch: index key {key!r} does not match derived key {derived_key!r}",
                )
            if kind == "journey-step":
                step_id = record.get("stepId")
                step = steps.get(step_id) if step_id is not None else None
                if step is None:
                    problems.add(file, f"{base}.stepId", f"evidence references unknown Journey step: {step_id!r}")
                else:
                    if record.get("journeyId") != step["journeyId"]:
                        problems.add(
                            file,
                            f"{base}.journeyId",
                            f"journeyId must match acceptance.yaml step journey {step['journeyId']!r}",
                        )
                    if record.get("actor") != step["role"]:
                        problems.add(
                            file,
                            f"{base}.actor",
                            f"actor must equal acceptance.yaml step role {step['role']!r}",
                        )
                    if record.get("entry") != step["operationEntry"]:
                        problems.add(
                            file,
                            f"{base}.entry",
                            f"entry must equal acceptance.yaml step operationEntry {step['operationEntry']!r}",
                        )
                    expected_surface = entry_surface.get(step["entryType"])
                    if (
                        record.get("surface") != "api"
                        and expected_surface is not None
                        and record.get("surface") != expected_surface
                    ):
                        problems.add(
                            file,
                            f"{base}.surface",
                            f"surface must be {expected_surface!r} (or 'api') for entryType {step['entryType']!r}",
                        )
            elif kind == "suite":
                suite_id = record.get("suiteId")
                suite = suites.get(suite_id) if suite_id is not None else None
                if suite is None:
                    problems.add(file, f"{base}.suiteId", f"evidence references unknown suite: {suite_id!r}")
                elif record.get("environment") != suite["environment"]:
                    problems.add(
                        file,
                        f"{base}.environment",
                        f"environment must equal acceptance.yaml suite environment {suite['environment']!r}",
                    )
            elif kind == "review":
                ticket_id = record.get("ticket")
                if ticket_id != "package" and ticket_id not in state_tickets and ticket_id not in ticket_ids:
                    problems.add(
                        file,
                        f"{base}.ticket",
                        f"review evidence ticket must be 'package' or a known Ticket ID: {ticket_id!r}",
                    )

    # acceptance.contractBaseline
    acceptance_state = normalized["acceptance"]
    baseline = acceptance_state["contractBaseline"]
    head = baseline.get("head")
    if not isinstance(head, str) or re.fullmatch(r"[0-9a-fA-F]{7,64}", head) is None:
        problems.add(file, "acceptance.contractBaseline.head", "contractBaseline.head must be a Git commit ID")
    files = baseline["files"]
    for required in REQUIRED_BASELINE_FILES:
        if required not in files:
            problems.add(
                file,
                "acceptance.contractBaseline.files",
                f"contractBaseline.files must include {required}",
            )
    if source.exists("decision.md") and "decision.md" not in files:
        problems.add(
            file,
            "acceptance.contractBaseline.files",
            "decision.md exists and must be listed in contractBaseline.files",
        )
    if contract_design is not None and "contract-design.yaml" not in files:
        problems.add(
            file,
            "acceptance.contractBaseline.files",
            "contract-design.yaml exists and must be listed in contractBaseline.files",
        )
    if "contract-design.yaml" in files and contract_design is None:
        problems.add(
            file,
            "acceptance.contractBaseline.files",
            "contractBaseline.files lists contract-design.yaml but the file does not exist",
        )
    if "decision.md" in files and not source.exists("decision.md"):
        problems.add(
            file,
            "acceptance.contractBaseline.files",
            "contractBaseline.files lists decision.md but the file does not exist",
        )

    # acceptance.amendments
    amendment_ids: set[str] = set()
    amendments = acceptance_state["amendments"]
    for index, amendment in enumerate(amendments):
        base = f"acceptance.amendments[{index}]"
        amendment_id = amendment["id"]
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", amendment_id) is None:
            problems.add(file, f"{base}.id", "amendment id must be unique non-empty text")
        elif amendment_id in amendment_ids:
            problems.add(file, f"{base}.id", f"amendment id must be unique non-empty text: {amendment_id}")
        else:
            amendment_ids.add(amendment_id)
        if not isinstance(amendment.get("summary"), str) or not amendment["summary"].strip():
            problems.add(file, f"{base}.summary", f"amendment {amendment_id} summary must be non-empty")
        affected = amendment["affected"]
        if not isinstance(affected, list) or not affected:
            problems.add(file, f"{base}.affected", f"amendment {amendment_id} affected must be a non-empty path list")
        else:
            if len(set(affected)) != len(affected):
                problems.add(file, f"{base}.affected", "affected paths must be unique")
            wrong = [item for item in affected if item not in CONTRACT_FILES]
            if wrong:
                problems.add(file, f"{base}.affected", f"amendment {amendment_id} affected paths must be contract files: {', '.join(wrong)}")
        if "affectedBlobs" in amendment and isinstance(amendment["affectedBlobs"], dict) and isinstance(affected, list):
            if set(amendment["affectedBlobs"]) != set(affected):
                problems.add(file, f"{base}.affectedBlobs", "affectedBlobs keys must match affected paths")
        status = amendment["status"]
        if status == "CONFIRMED":
            if not isinstance(amendment.get("confirmedBy"), str) or not amendment["confirmedBy"].strip():
                problems.add(file, f"{base}.confirmedBy", "CONFIRMED amendment requires non-empty confirmedBy")
            revision = amendment.get("confirmedRevision")
            if not isinstance(revision, str):
                problems.add(file, f"{base}.confirmedRevision", "CONFIRMED amendment requires confirmedRevision")
            else:
                try:
                    _validate_commit(source.repo_root, revision)
                except StateError as exc:
                    problems.add(file, f"{base}.confirmedRevision", str(exc))
        elif "confirmedAt" in amendment:
            problems.add(file, f"{base}.confirmedAt", "non-CONFIRMED amendment cannot contain confirmedAt")
        if status == "WITHDRAWN":
            if not isinstance(amendment.get("withdrawnReason"), str) or not amendment["withdrawnReason"].strip():
                problems.add(file, f"{base}.withdrawnReason", "WITHDRAWN amendment requires non-empty withdrawnReason")
            if not isinstance(amendment.get("withdrawnAt"), str):
                problems.add(file, f"{base}.withdrawnAt", "WITHDRAWN amendment requires withdrawnAt")
        for field in ("createdAt", "confirmedAt", "withdrawnAt"):
            if field in amendment:
                try:
                    _validate_iso_timestamp(amendment[field], f"amendment {amendment_id} {field}")
                except StateError as exc:
                    problems.add(file, f"{base}.{field}", str(exc))
        try:
            amendment["artifact"] = _package_relative_artifact(
                source.package_dir, amendment.get("artifact"), f"amendment {amendment_id} artifact", must_exist=live,
            )
        except StateError as exc:
            problems.add(file, f"{base}.artifact", str(exc))
        for ticket_id in amendment.get("tickets", []) if isinstance(amendment.get("tickets"), list) else []:
            if ticket_id not in ticket_ids:
                problems.add(file, f"{base}.tickets", f"amendment references unknown Ticket ID: {ticket_id}")
    for index, amendment in enumerate(amendments):
        base = f"acceptance.amendments[{index}]"
        for si, target in enumerate(amendment.get("supersedes", []) if isinstance(amendment.get("supersedes"), list) else []):
            if target not in amendment_ids or target == amendment["id"]:
                problems.add(
                    file,
                    f"{base}.supersedes[{si}]",
                    f"supersedes unknown or self amendment: {target}",
                )

    if projections:
        for ticket in tickets:
            if ticket.get("publicationStatus") != "approved":
                problems.add(
                    file,
                    f"tickets.{ticket['id']}",
                    f"Ticket {ticket['id']} must be Approved (publicationStatus: approved); run package init",
                )

    # Derived lifecycle (never persisted).
    current_row = next((row for row in history if row["id"] == attempt_id), None)
    current_gate = current_row.get("gate") if isinstance(current_row, dict) else None
    verdict = current_gate["verdict"] if isinstance(current_gate, dict) else None
    normalized["lifecycle"] = "frozen" if verdict in TERMINAL_VERDICTS else "active"
    normalized["currentGate"] = current_gate
    normalized["gateVerdict"] = verdict or "open"
    return normalized


def _check_execution_record(problems: _Problems, source: _Source, attempt_id: str) -> None:
    rel = f"execution/{attempt_id}/execution-record.jsonl"
    if not source.exists(rel):
        return
    try:
        text = source.read(rel)
    except StateError as exc:
        problems.add(rel, "", str(exc))
        return
    expected_prefix = f"{attempt_id}-ER-"
    seq_expected = 1
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.add(rel, "$", f"invalid JSON: {exc.msg}", line=lineno)
            seq_expected += 1
            continue
        messages = _schema_messages(record, "execution-record.schema.json", rel)
        if messages:
            for message in messages:
                # Prefix the physical line so JSON errors remain locatable.
                suffix = message[len(rel):] if message.startswith(rel) else f": {message}"
                problems.add_raw(f"{rel}:{lineno}{suffix}")
            seq_expected += 1
            continue
        if record.get("id") != f"{expected_prefix}{seq_expected}":
            problems.add(rel, "id", f"expected {expected_prefix}{seq_expected}", line=lineno)
        if record.get("seq") != seq_expected:
            problems.add(rel, "seq", f"expected {seq_expected}", line=lineno)
        seq_expected += 1
