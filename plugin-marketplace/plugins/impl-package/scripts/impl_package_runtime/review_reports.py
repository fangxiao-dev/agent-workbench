"""Report-mode review: parse review reports and derive review state from reports and git.

Report mode applies to a package only when every Ticket carries `coverage.requiredReview.tracks`;
other packages keep the ledger/evidence path. Reports live at
`review_home()/<repo>-<hash>/<packageId>/<ticket|package>/<track>[-confirm]-<round>.md`.
"""

from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable

from .evidence_facts import _git_result, runtime_changed_files
from .retro import DELTA_REVIEW_MAX_FILES, DELTA_REVIEW_MAX_LINES
from .state_core import _repo_root

TRACKS = ("code", "spec", "safety", "architecture", "journey", "semantic")
TICKET_TRACKS = TRACKS[:4]
PACKAGE_TICKET = "package"
VERDICTS = ("PASS", "FAIL", "UNCERTAIN")
DECISIONS = ("accept", "reject")
CATEGORIES = ("impl-drift", "plan-gap")
HEADER_KEYS = ("verdict", "reviewed-base", "reviewed-head", "review-track")
# Optional header lines between the four fixed ones and `## Findings`.
EXTRA_KEYS = ("coverage", "executor")
COVERAGE = ("full", "partial")
INHERIT = "inherit"  # reviewExecutors value: review with the controller's own model
SHA_RE = re.compile(r"[0-9a-f]{40}")
SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
REPORT_NAME_RE = re.compile(r"(%s)(-confirm)?-(\d+)\.md" % "|".join(TRACKS))
TRIAGE_FORMAT = "- <slug> | accept|reject | impl-drift|plan-gap | new|recurs:<之前的slug> | <理由>"
# Files whose commits count as "fixing the plan" for an accepted plan-gap finding.
PLAN_PATHS = ("spec.md", "plan.yaml", "contract-design.yaml", "tickets")
SAFETY_SIGNALS = frozenset({
    "permission-tenant-privacy", "concurrency-timing-retry-recovery", "idempotency-data-integrity",
    "external-side-effect", "migration-compatibility",
})
OPEN_HEADING = "## 待复核的已接受意见"  # review_brief.py writes it; a PASS then closes only what it lists
STEP_ORDER = ("format", "triage", "fix-plan", "fix", "dispatch", "confirm", "incremental", "ready")


class ReportError(ValueError):
    """A review report does not follow the required format."""


@dataclass(frozen=True)
class Finding:
    slug: str
    where: str
    level: str
    text: str


@dataclass(frozen=True)
class Triage:
    slug: str
    decision: str
    category: str
    reason: str
    recurrence: str | None = None  # "new" or "recurs:<slug>"; None only for rows without the column
    line: int = 0

    @property
    def recurs(self) -> str | None:
        return self.recurrence[len("recurs:"):] if self.recurrence and self.recurrence.startswith("recurs:") else None


@dataclass(frozen=True)
class Report:
    path: Path
    ticket: str
    track: str
    round: int
    verdict: str
    base: str
    head: str
    findings: tuple[Finding, ...]
    triage: dict[str, Triage] = field(default_factory=dict)
    confirm: bool = False
    coverage: str | None = None  # None: written before the line existed, counts as full
    executor: str | None = None
    journeys: tuple[str, ...] | None = None  # semantic only, as dispatched; None = the whole package
    checks: frozenset[tuple[str, str]] | None = None  # (report file, slug) the brief listed; None = no list

    def missing_triage(self) -> list[str]:
        return [item.slug for item in self.findings if item.slug not in self.triage]

    def accepted(self) -> list[Triage]:
        return [row for row in self.triage.values() if row.decision == "accept"]

    def rejected(self) -> list[Triage]:
        return [row for row in self.triage.values() if row.decision == "reject"]


@dataclass(frozen=True)
class Step:
    kind: str
    ticket: str
    message: str
    track: str | None = None
    reports: tuple[Path, ...] = ()
    base: str | None = None
    head: str | None = None
    journeys: tuple[str, ...] = ()  # semantic dispatch: the journeys still without a PASS


# ---------------------------------------------------------------------------
# Paths


def _ledger_module() -> Any:
    """do-review's review_ledger (owner of review_home and the repo subdirectory rule), loaded by path."""
    path = Path(__file__).resolve().parents[2] / "skills" / "do-review" / "scripts" / "review_ledger.py"
    spec = importlib.util.spec_from_file_location("_impl_package_review_ledger", path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(f"impl-package 插件内未找到 do-review 脚本：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def report_dir(package: Path, ticket: str) -> Path:
    return _ledger_module().report_directory(package, ticket)


def package_context(package: Path) -> tuple[Path, str]:
    repo = _repo_root(package).resolve()
    return repo, package.resolve().relative_to(repo).as_posix()


# ---------------------------------------------------------------------------
# Parsing


def _split_row(line: str, parts: int, label: str, path: Path, number: int) -> list[str]:
    cells = [cell.strip() for cell in line[2:].split(" | ", parts - 1)]
    if len(cells) != parts or not all(cells):
        raise ReportError(f"{path}: 第 {number} 行：{label} 行须为 `{_ROW_FORMATS[label]}`（各段非空，以 ` | ` 分隔），实际为 {line!r}")
    return cells


_ROW_FORMATS = {"finding": "- <slug> | <文件:行> | <级别> | <一句话>", "triage": TRIAGE_FORMAT}


def _triage_row(line: str, path: Path, number: int) -> Triage:
    cells = [cell.strip() for cell in line[2:].split(" | ", 4)]
    if len(cells) > 3 and re.fullmatch(r"new|recurs?(:\S*)?", cells[3]):
        slug, decision, category, recurrence, reason = _split_row(line, 5, "triage", path, number)
        if recurrence != "new" and not (recurrence.startswith("recurs:") and SLUG_RE.fullmatch(recurrence[7:])):
            raise ReportError(f"{path}: 第 {number} 行：复发栏须为 `new` 或 `recurs:<之前的slug>`，实际为 {recurrence!r}")
    else:  # rows written before the recurrence column existed
        slug, decision, category, reason = _split_row(line, 4, "triage", path, number)
        recurrence = None
    if decision not in DECISIONS:
        raise ReportError(f"{path}: 第 {number} 行：分诊 {slug!r} 的结论须为 {' | '.join(DECISIONS)}，实际为 {decision!r}")
    if category not in CATEGORIES:
        raise ReportError(f"{path}: 第 {number} 行：分诊 {slug!r} 的类别须为 {' | '.join(CATEGORIES)}，实际为 {category!r}")
    return Triage(slug, decision, category, reason, recurrence, number)


def parse_report(path: Path, text: str | None = None) -> Report:
    """Parse the report at `path`; with `text`, validate that content under the name of `path` instead."""
    match = REPORT_NAME_RE.fullmatch(path.name)
    if match is None:
        raise ReportError(f"{path}: 文件名须为 <track>-<round>.md 或 <track>-confirm-<round>.md，track 取 {', '.join(TRACKS)}")
    track, confirm, number = match.group(1), bool(match.group(2)), int(match.group(3))
    if confirm and track not in TICKET_TRACKS:
        raise ReportError(f"{path}: 确认组只适用于 {', '.join(TICKET_TRACKS)} 轨")
    if text is None:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise ReportError(f"{path}: 无法读取：{exc}") from exc
    lines = text.splitlines()

    header: dict[str, str] = {}
    for index, key in enumerate(HEADER_KEYS):
        line = lines[index] if index < len(lines) else ""
        name, separator, value = line.partition(":")
        if not separator or name.strip() != key or not value.strip():
            raise ReportError(
                f"{path}: 第 {index + 1} 行须为 `{key}: <值>`；前四行依次是 "
                "verdict / reviewed-base / reviewed-head / review-track，实际为 " + repr(line)
            )
        header[key] = value.strip()
    if header["verdict"] not in VERDICTS:
        raise ReportError(f"{path}: 第 1 行：verdict 须为 {' | '.join(VERDICTS)}，实际为 {header['verdict']!r}")
    for row, key in ((2, "reviewed-base"), (3, "reviewed-head")):
        header[key] = header[key].lower()
        if SHA_RE.fullmatch(header[key]) is None:
            raise ReportError(f"{path}: 第 {row} 行：{key} 须为完整的 40 位 SHA（git rev-parse 得到），实际为 {header[key]!r}")
    if header["review-track"] != track:
        raise ReportError(f"{path}: 第 4 行：review-track 是 {header['review-track']!r}，与文件名的轨 {track!r} 不一致")

    extra: dict[str, str] = {}
    for index, line in enumerate(lines[4:], 5):
        if line.startswith("## "):
            break
        name, separator, value = line.partition(":")
        key, value = name.strip().lower(), value.strip()
        if not separator or key not in EXTRA_KEYS:
            continue
        if key in extra or not value or (key == "coverage" and value not in COVERAGE):
            raise ReportError(f"{path}: 第 {index} 行：`{key}` 只写一次，"
                              f"{'值取 ' + ' | '.join(COVERAGE) if key == 'coverage' else '值为执行模型名'}，实际为 {line!r}")
        extra[key] = value

    sections: dict[str, list[tuple[int, str]]] = {}
    current: str | None = None
    for index, line in enumerate(lines[4:], 5):
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append((index, line))

    if "Findings" not in sections:
        raise ReportError(f"{path}: 缺少 `## Findings` 段（没有发现时在段内写 `findings: none`）")
    findings: list[Finding] = []
    none_line = 0
    for index, line in sections["Findings"]:
        if not line.strip():
            continue
        if line.strip().lower() == "findings: none":
            none_line = index
        elif line.startswith("- "):
            slug, where, level, summary = _split_row(line, 4, "finding", path, index)
            if SLUG_RE.fullmatch(slug) is None:
                raise ReportError(f"{path}: 第 {index} 行：finding slug {slug!r} 只能含字母、数字、. _ -，且以字母或数字开头")
            if any(item.slug == slug for item in findings):
                raise ReportError(f"{path}: 第 {index} 行：finding slug {slug!r} 重复")
            findings.append(Finding(slug, where, level, summary))
        else:
            raise ReportError(f"{path}: 第 {index} 行：`## Findings` 下无法识别的行 {line!r}；每条写 `{_ROW_FORMATS['finding']}`")
    if none_line and findings:
        raise ReportError(f"{path}: 第 {none_line} 行：`findings: none` 与具体 finding 不能同时出现")
    if not none_line and not findings:
        raise ReportError(f"{path}: `## Findings` 下没有 finding；没有发现时写 `findings: none`")

    triage: dict[str, Triage] = {}
    for index, line in sections.get("Triage", []):
        if not line.strip():
            continue
        if not line.startswith("- "):
            raise ReportError(f"{path}: 第 {index} 行：`## Triage` 下无法识别的行 {line!r}；每条写 `{TRIAGE_FORMAT}`")
        row = _triage_row(line, path, index)
        if not any(item.slug == row.slug for item in findings):
            raise ReportError(f"{path}: 第 {index} 行：分诊行 {row.slug!r} 在 `## Findings` 中没有对应的 finding")
        if row.slug in triage:
            raise ReportError(f"{path}: 第 {index} 行：分诊行 {row.slug!r} 重复")
        triage[row.slug] = row

    return Report(path, path.parent.name, track, number, header["verdict"], header["reviewed-base"],
                  header["reviewed-head"], tuple(findings), triage, confirm, extra.get("coverage"), extra.get("executor"),
                  *_brief_scope(path, track))


def _brief_scope(report: Path, track: str) -> tuple[tuple[str, ...] | None, frozenset[tuple[str, str]] | None]:
    """(journeys, listed findings) review_brief.py asked for, from the brief beside the report."""
    brief = report.with_name(f"{report.stem}.brief.md")
    try:
        text = brief.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None, None
    except (OSError, UnicodeError) as exc:
        raise ReportError(f"{brief}: 无法读取简报，判断不了这份报告审了什么：{exc}") from exc
    _, heading, listed = text.rpartition(f"\n{OPEN_HEADING}\n")
    checks = frozenset((name, slug) for slug, name in re.findall(r"^- `([^`]+)`（([^）]+)）", listed, re.MULTILINE)) \
        if heading else None
    journeys = _journeys_line(text) if track == "semantic" else None
    if track == "semantic" and heading and journeys is None and "- Journey：acceptance.yaml 中已走通的全部 Journey" not in text:
        raise ReportError(f"{brief}: `- Journey：` 行缺失或无法解析（须如 `J1, J2`），判断不了这份报告审了哪些 Journey")
    return journeys, checks


def _journeys_line(text: str) -> tuple[str, ...] | None:
    match = re.search(r"^- Journey：(.+)$", text, re.MULTILINE)
    ids = [item.strip() for item in match.group(1).split(",")] if match else []
    return tuple(ids) if ids and all(re.fullmatch(r"J\d+", item) for item in ids) else None


def load_reports(directory: Path) -> tuple[list[Report], list[str]]:
    """Parse every `<track>[-confirm]-<n>.md` in a report directory; format errors come back as messages."""
    reports: list[Report] = []
    errors: list[str] = []
    if not directory.is_dir():
        return reports, errors
    for path in sorted(directory.iterdir()):
        if path.is_file() and REPORT_NAME_RE.fullmatch(path.name):
            try:
                reports.append(parse_report(path))
            except ReportError as exc:
                errors.append(str(exc))
    reports.sort(key=lambda item: (item.track, item.round))
    return reports, errors


def next_round(directory: Path, track: str) -> int:
    rounds = [int(m.group(3)) for p in (directory.iterdir() if directory.is_dir() else [])
              if (m := REPORT_NAME_RE.fullmatch(p.name)) and m.group(1) == track]
    return max(rounds, default=0) + 1


# ---------------------------------------------------------------------------
# Plan fields


def default_tracks(risk_signals: Iterable[str]) -> list[str]:
    signals = set(risk_signals or ())
    tracks = ["code", "spec"]
    if signals & SAFETY_SIGNALS:
        tracks.append("safety")
    if "cross-scope-or-module-write" in signals:
        tracks.append("architecture")
    return tracks


def _required_review(document: dict[str, Any]) -> dict[str, Any]:
    coverage = document.get("coverage") if isinstance(document, dict) else None
    value = coverage.get("requiredReview") if isinstance(coverage, dict) else None
    return value if isinstance(value, dict) else {}


def is_report_mode(documents: Iterable[dict[str, Any]] | None) -> bool:
    docs = list(documents or [])
    return bool(docs) and all(
        isinstance(_required_review(doc).get("tracks"), list) and _required_review(doc)["tracks"] for doc in docs
    )


def required_tracks(document: dict[str, Any]) -> list[str]:
    review = _required_review(document)
    return [t for t in TICKET_TRACKS if review.get("required") is True and t in (review.get("tracks") or [])]


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    import yaml

    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        raise ValueError(f"无法读取 {path}：{exc}") from exc
    return value if isinstance(value, dict) else {}


def load_plan(package: Path) -> dict[str, Any]:
    return _load_yaml(package / "plan.yaml")


def journey_ids(package: Path) -> list[str]:
    journeys = _load_yaml(package / "acceptance.yaml").get("journeys") or []
    return [str(item["id"]) for item in journeys if isinstance(item, dict) and item.get("id")]


def _has_journeys(package: Path) -> bool:
    return bool(_load_yaml(package / "acceptance.yaml").get("journeys"))


# ---------------------------------------------------------------------------
# Review scope: a PASS only counts for what it reviewed


def _scope(report: Report, journeys: list[str]) -> set[str]:
    if report.track != "semantic":
        return set()
    return set(journeys if report.journeys is None else report.journeys)


def _finding_scope(report: Report, slug: str, journeys: list[str]) -> set[str]:
    """The journeys named in the finding's location column, else everything its report reviewed."""
    scope = _scope(report, journeys)
    where = next((item.where for item in report.findings if item.slug == slug), "")
    return {f"J{n}" for n in re.findall(r"(?<![A-Za-z])J(\d+)", where)} & scope or scope


def _could_see_fix(passed: Report, found: Report, slug: str, repo: Path) -> bool:
    if passed.checks is not None and (found.path.name, slug) not in passed.checks:
        return False
    if passed.head == found.head:
        return not passed.confirm  # a confirm group never reads the finding, so it needs a newer head
    return not _is_ancestor(repo, passed.head, found.head)  # unrelated (rewritten) history stays accepted


def open_findings(reports: list[Report], repo: Path, journeys: list[str]) -> list[tuple[Report, Triage]]:
    """Accepted findings not yet closed by later same-track PASS reports that together cover them."""
    found = []
    for report in reports:
        for row in report.accepted():
            later = [p for p in reports if p.track == report.track and p.round > report.round
                     and p.verdict == "PASS" and _could_see_fix(p, report, row.slug, repo)]
            covered = set().union(*(_scope(p, journeys) for p in later))
            if not later or not _finding_scope(report, row.slug, journeys) <= covered:
                found.append((report, row))
    return found


def expected_executor(plan: dict[str, Any], ticket: str, track: str) -> str | None:
    """Model the plan wants for this track; None = not checked, "" = reviewExecutors has no model for it."""
    value = plan.get("reviewExecutors")
    if track == "journey" or value is None:
        return None
    if value == INHERIT:
        return INHERIT
    for level in ("terminal", "default") if ticket == PACKAGE_TICKET else ("default",):
        mapping = value.get(level) if isinstance(value, dict) else None
        if isinstance(mapping, dict) and mapping.get(track):
            return str(mapping[track])
    return ""


def _discount(report: Report, plan: dict[str, Any]) -> str | None:
    """Why this report cannot count as a PASS, or None."""
    if report.coverage == "partial":
        return "coverage: partial"
    expected = expected_executor(plan, report.ticket, report.track)
    if expected is None or report.executor == expected:
        return None
    return f"期望执行模型 {expected or '（reviewExecutors 未配置该轨）'}，实际 {report.executor or '缺 executor 行'}"


def _judged(reports: list[Report], plan: dict[str, Any]) -> list[Report]:
    return [replace(row, verdict="UNCERTAIN") if _discount(row, plan) else row for row in reports]


def _discount_notes(reports: list[Report], plan: dict[str, Any], tracks: list[str]) -> str:
    return "".join(f"；{row.path.name} 不算 PASS（{why}）" for row in reports
                   if row.track in tracks and (row.verdict == "PASS" or row.confirm) and (why := _discount(row, plan)))


def terminal_tracks(documents: Iterable[dict[str, Any]], package: Path) -> list[str]:
    union = {track for doc in documents for track in required_tracks(doc)}
    tracks = [t for t in TICKET_TRACKS if t in union] or ["code", "spec"]
    return tracks + ["semantic"] if _has_journeys(package) else tracks


def coverage_tracks(plan: Any, terminal: list[str]) -> list[str]:
    value = plan.get("packageCoverageTracks") if isinstance(plan, dict) else None
    if isinstance(value, list) and value and all(item in TRACKS for item in value):
        return list(value)
    # The semantic review does not read code, so it covers no commits unless the plan says so.
    return [t for t in terminal if t != "semantic"]


# ---------------------------------------------------------------------------
# Git helpers


def _is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return _git_result(repo, "merge-base", "--is-ancestor", older, newer)[0] == 0


def _stamp(repo: Path, commit: str) -> int:
    code, out, _ = _git_result(repo, "show", "-s", "--format=%ct", commit)
    return int(out) if code == 0 and out.isdigit() else 0


def _pick(repo: Path, heads: Iterable[str], newest: bool) -> str | None:
    items = sorted(set(heads))
    if not items:
        return None
    for candidate in items:
        if all(other == candidate or (_is_ancestor(repo, other, candidate) if newest
                                      else _is_ancestor(repo, candidate, other)) for other in items):
            return candidate
    return (max if newest else min)(items, key=lambda commit: _stamp(repo, commit))


def _numstat_lines(repo: Path, start: str, end: str, files: list[str]) -> int | None:
    if not files:
        return 0
    code, out, _ = _git_result(repo, "diff", "--numstat", "--no-renames", start, end, "--", *files)
    if code != 0:
        return None
    total = 0
    for row in out.splitlines():
        for cell in row.split("\t")[:2]:
            total += int(cell) if cell.isdigit() else 0
    return total


def runtime_delta(repo: Path, package_rel: str, start: str, end: str) -> tuple[set[str] | None, int | None]:
    """Runtime files and changed lines of start..end; None means git failed (counts as over the threshold)."""
    files = runtime_changed_files(repo, package_rel, start, end)
    if files is None:
        return None, None
    return set(files), _numstat_lines(repo, start, end, files)


def _over_threshold(files: set[str] | None, lines: int | None) -> bool:
    return files is None or lines is None or len(files) > DELTA_REVIEW_MAX_FILES or lines > DELTA_REVIEW_MAX_LINES


def _describe(files: set[str] | None, lines: int | None) -> str:
    if files is None:
        return "git diff 失败，按超阈值处理"
    return f"{len(files)} 个运行时文件/{'无数据' if lines is None else lines} 行（阈值 {DELTA_REVIEW_MAX_FILES} 个文件或 {DELTA_REVIEW_MAX_LINES} 行）"


def plan_gap_unresolved(report: Report, repo: Path, package_rel: str) -> bool:
    """No commit after the report's reviewed-head has touched spec / plan / contract / tickets.

    reviewed-head ancestry is used rather than the report file's mtime: mtime moves when the file is
    copied, synced or re-saved (triage rewrites it) and compares against committer clocks, while the
    reviewed-head is fixed by the reviewer. Known limit: a plan edit committed between the review and the
    triage also counts as the fix.
    """
    paths = [f"{package_rel}/{name}" for name in PLAN_PATHS]
    code, out, _ = _git_result(repo, "log", "--format=%H", "-n", "1", f"{report.head}..HEAD", "--", *paths)
    return code != 0 or not out


# ---------------------------------------------------------------------------
# Derived review state


def findings_to_check(directory: Path, plan: dict[str, Any], repo: Path, package: Path, track: str,
                      journeys: list[str]) -> list[tuple[Report, Triage]]:
    """Open findings a new report on `journeys` is able to close."""
    known = journey_ids(package)
    return [(report, item) for report, item in open_findings(_judged(load_reports(directory)[0], plan), repo, known)
            if report.track == track
            and (track != "semantic" or not journeys or _finding_scope(report, item.slug, known) & set(journeys))]


def _sorted_steps(steps: list[Step]) -> list[Step]:
    return sorted(steps, key=lambda step: STEP_ORDER.index(step.kind))


def recurrence_errors(report: Report, siblings: list[Report], repo: Callable[[], Path]) -> list[str]:
    """`recurs:<slug>` must name a finding of an earlier report in the same directory.

    Earlier means a smaller round on the same track, or (rounds are per track) an ancestor reviewed-head on another.
    """
    errors = []
    for row in report.triage.values():
        if row.recurs is None:
            continue
        candidates = [other for other in siblings
                      if other.path != report.path and any(item.slug == row.recurs for item in other.findings)]
        if any(other.round < report.round if other.track == report.track
               else other.head != report.head and _is_ancestor(repo(), other.head, report.head) for other in candidates):
            continue
        errors.append(f"{report.path}: 第 {row.line} 行：`recurs:{row.recurs}` 须指向同一报告目录里另一份更早报告中的 finding slug"
                      "（同轨轮次更小，或其他轨 reviewed-head 更早）；首次出现写 `new`")
    return errors


def _missing_confirm(reports: list[Report], ticket: str, tracks: list[str], repo: Path) -> tuple[list[str], str | None]:
    """(code tracks still without a confirm report, reviewed-head of the newest accepted plan-gap).

    A ticket needs a confirm group only after an accepted plan-gap; the package always does.
    """
    gap_head = _pick(repo, [r.head for r in reports if any(i.category == "plan-gap" for i in r.accepted())], newest=True)
    if gap_head is None and ticket != PACKAGE_TICKET:
        return [], None

    def counts(row: Report) -> bool:
        if not row.confirm:
            return False
        if gap_head and (row.head == gap_head or not _is_ancestor(repo, gap_head, row.head)):
            return False
        # UNCERTAIN reached no conclusion until a later PASS on the same track.
        return row.verdict != "UNCERTAIN" or any(
            p.track == row.track and p.verdict == "PASS" and p.round > row.round for p in reports)

    return [t for t in tracks if t in TICKET_TRACKS and not any(r.track == t and counts(r) for r in reports)], gap_head


def review_steps(package: Path, ticket: str, tracks: list[str], *, check_lag: bool = True) -> list[Step]:
    """What a ticket (or `package`) still needs from review, most urgent first. Empty list means satisfied."""
    repo, package_rel = package_context(package)
    raw, errors = load_reports(report_dir(package, ticket))
    plan = load_plan(package)
    reports = _judged(raw, plan)
    steps = [Step("format", ticket, f"审阅报告格式错误：{error}") for error in errors]
    for report in reports:
        steps.extend(Step("format", ticket, f"审阅报告格式错误：{error}")
                     for error in recurrence_errors(report, reports, lambda: repo))
        missing = report.missing_triage()
        if missing:
            steps.append(Step("triage", ticket, f"报告 {report.path} 缺少分诊行：{', '.join(missing)}；"
                              f"在报告末尾追加 `## Triage`，每条 finding 一行 `{TRIAGE_FORMAT}`",
                              report.track, (report.path,)))
    by_track: dict[str, list[Report]] = {}
    for report in reports:
        by_track.setdefault(report.track, []).append(report)
    journeys = journey_ids(package)
    still_open = open_findings(reports, repo, journeys)
    for track in tracks:
        rows = by_track.get(track, [])
        passes = [row for row in rows if row.verdict == "PASS"]
        open_rows = {row.path: [item for report, item in still_open if report.path == row.path] for row in rows}
        unclosed = [row for row in rows if open_rows[row.path]]
        unreviewed = sorted(set(journeys) - set().union(*(_scope(p, journeys) for p in passes))) \
            if track == "semantic" and passes else []
        for row in unclosed:
            if any(item.category == "plan-gap" for item in open_rows[row.path]) and plan_gap_unresolved(row, repo, package_rel):
                steps.append(Step("fix-plan", ticket, f"{ticket} 的 {track} 轨报告 {row.path.name} 有已接受的 plan-gap，"
                                  "报告之后还没有改 spec.md / plan.yaml / contract-design.yaml / tickets 的提交；先改方案",
                                  track, (row.path,)))
        if unclosed:
            detail = "；".join(f"{row.path.name}: {', '.join(item.slug for item in open_rows[row.path])}" for row in unclosed)
            steps.append(Step("fix", ticket, f"{ticket} 的 {track} 轨有已接受的 finding 尚未被之后的同轨 PASS 关闭（{detail}）；"
                              "派修复，修完续审到同轨 PASS"
                              + _discount_notes(raw, plan, [track]), track, tuple(row.path for row in unclosed)))
        elif not passes:
            reason = "没有审阅报告" if not rows else "没有 PASS 报告"
            steps.append(Step("dispatch", ticket, f"{ticket} 的 {track} 轨{reason}；派审阅"
                                  + _discount_notes(raw, plan, [track]), track))
        elif unreviewed:
            steps.append(Step("dispatch", ticket, f"{ticket} 的 {track} 轨还缺 {', '.join(unreviewed)} 的 PASS；"
                                  f"用 --journey 派这些 Journey 的复审" + _discount_notes(raw, plan, [track]), track,
                              journeys=tuple(unreviewed)))
    if not any(step.kind in {"fix-plan", "fix", "dispatch"} for step in steps):
        missing_tracks, gap_head = _missing_confirm(reports, ticket, tracks, repo)
        if missing_tracks:
            after = f"（reviewed-head 须晚于已接受 plan-gap 的 {gap_head[:9]}）" if gap_head else ""
            steps.append(Step("confirm", ticket, f"{ticket} 的 {', '.join(missing_tracks)} 轨缺确认组报告{after}；"
                              "用 review_brief.py review --confirm 派全新确认组"
                              + _discount_notes(raw, plan, missing_tracks),
                              base=_pick(repo, [row.base for row in reports], newest=False)))
    if check_lag:
        latest = {}
        for track in tracks:
            passes = [row for row in by_track.get(track, []) if row.verdict == "PASS"]
            if passes:
                latest[track] = max(passes, key=lambda row: row.round)
        newest = _pick(repo, [row.head for row in latest.values()], newest=True)
        for track, row in latest.items():
            if newest and row.head != newest:
                files, lines = runtime_delta(repo, package_rel, row.head, newest)
                if _over_threshold(files, lines):
                    steps.append(Step("incremental", ticket, f"{ticket} 的 {track} 轨最新 PASS 停在 {row.head[:9]}，"
                                      f"落后于其他轨的 {newest[:9]}：{_describe(files, lines)}；对该轨派 {row.head[:9]}..{newest[:9]} 的增量审阅",
                                      track, (row.path,), row.head, newest))
    return _sorted_steps(steps) or [Step("ready", ticket, f"{ticket} 的审阅已按计划完成")]


def _pending(steps: list[Step]) -> list[Step]:
    return [step for step in steps if step.kind != "ready"]


def ticket_review_gaps(package: Path, ticket: str, tracks: list[str]) -> list[str]:
    try:
        return [step.message for step in _pending(review_steps(package, ticket, tracks))]
    except (OSError, ValueError, FileNotFoundError) as exc:
        return [f"无法读取 {ticket} 的审阅报告：{exc}"]


def _all_reports(package: Path) -> list[Report]:
    root = report_dir(package, PACKAGE_TICKET).parent
    found: list[Report] = []
    if root.is_dir():
        for directory in sorted(p for p in root.iterdir() if p.is_dir()):
            found.extend(load_reports(directory)[0])
    return found


def terminal_steps(package: Path, tracks: list[str], coverage: list[str], gate_head: str) -> list[Step]:
    """Package-level review state: terminal tracks PASS, accepts closed, triage complete, and post-final commits covered."""
    repo, package_rel = package_context(package)
    steps = _pending(review_steps(package, PACKAGE_TICKET, tracks, check_lag=False))
    plan = load_plan(package)
    reports = _judged(load_reports(report_dir(package, PACKAGE_TICKET))[0], plan)
    latest = []
    for track in tracks:
        passes = [row for row in reports if row.track == track and row.verdict == "PASS"]
        if passes:
            latest.append(max(passes, key=lambda row: row.round))
    if len(latest) != len(tracks) or any(step.kind in {"fix", "fix-plan"} for step in steps):
        return steps
    baseline = _pick(repo, [row.head for row in latest], newest=False)
    if baseline is None or baseline == gate_head:
        return steps
    if not _is_ancestor(repo, baseline, gate_head):
        steps.append(Step("incremental", PACKAGE_TICKET, f"终审 PASS 的 reviewed-head {baseline[:9]} 不是 Gate commit {gate_head[:9]} 的祖先；重新终审",
                          None, (), baseline, gate_head))
        return _sorted_steps(steps)
    code, out, _ = _git_result(repo, "rev-list", "--first-parent", "--no-merges", f"{baseline}..{gate_head}")
    commits = out.split() if code == 0 else []
    covered: set[str] = set()
    for row in _judged(_all_reports(package), plan):
        if row.verdict == "PASS" and row.track in coverage:
            c, listed, _ = _git_result(repo, "rev-list", f"{row.base}..{row.head}")
            if c == 0:
                covered.update(listed.split())
    union: set[str] = set()
    lines = 0
    unknown = code != 0
    for commit in commits:
        if commit in covered:
            continue
        files, count = runtime_delta(repo, package_rel, f"{commit}^", commit)
        if files is None or count is None:
            unknown = True
            continue
        union |= files
        lines += count
    if unknown or len(union) > DELTA_REVIEW_MAX_FILES or lines > DELTA_REVIEW_MAX_LINES:
        shown = "git 失败，按超阈值处理" if unknown else _describe(union, lines)
        steps.append(Step("incremental", PACKAGE_TICKET,
                          f"终审 PASS（{baseline[:9]}）之后到 Gate commit {gate_head[:9]} 之间，未被 packageCoverageTracks（{', '.join(coverage)}）"
                          f"任一 PASS 报告覆盖的运行时改动：{shown}；派增量审阅，或按计划重走 Journey（需 `journey` 在 packageCoverageTracks 内）",
                          None, (), baseline, gate_head))
    return _sorted_steps(steps)


def terminal_gaps(package: Path, documents: list[dict[str, Any]], plan: Any, gate_head: str) -> list[str]:
    try:
        tracks = terminal_tracks(documents, package)
        return [step.message for step in terminal_steps(package, tracks, coverage_tracks(plan, tracks), gate_head)]
    except (OSError, ValueError, FileNotFoundError) as exc:
        return [f"无法读取包级终审报告：{exc}"]


def known_items(package: Path, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rejected findings across all reports (Gate "已知项"); empty outside report mode."""
    if not is_report_mode(documents):
        return []
    try:
        reports = _all_reports(package)
    except (OSError, ValueError, FileNotFoundError):
        return []
    return [{"ticket": row.ticket, "track": row.track, "round": row.round, "slug": item.slug, "reason": item.reason}
            for row in sorted(reports, key=lambda r: (r.ticket, r.track, r.round)) for item in row.rejected()]


# ---------------------------------------------------------------------------
# next / status glue


def brief_script() -> Path:
    return Path(__file__).resolve().parents[2] / "skills" / "do-review" / "scripts" / "review_brief.py"


def integration_ref(repo: Path, branch: str, fetch: bool = False) -> str:
    """Prefer the remote-tracking branch: a local integration branch is often far behind the remote."""
    if fetch:
        _git_result(repo, "fetch", "--quiet", "origin", branch)  # offline: fall back to whatever origin/<branch> we have
    remote = f"origin/{branch}"
    return remote if _git_result(repo, "rev-parse", "--verify", "--quiet", remote)[0] == 0 else branch


def terminal_base(package: Path, head: str) -> str | None:
    """merge-base of head and the plan's integrationBranch; None when unknown or the range would be empty."""
    branch = load_plan(package).get("integrationBranch")
    if not branch:
        return None
    repo = package_context(package)[0]
    code, out, _ = _git_result(repo, "merge-base", head, integration_ref(repo, str(branch)))
    return out if code == 0 and out and out != head else None


def _review_command(package: Path, step: Step, head: str | None) -> str:
    target = step.head or head
    base = step.base
    if base is None and step.ticket == PACKAGE_TICKET:
        base = terminal_base(package, target) if target else None  # omitted: review_brief derives it or says why not
    elif base is None:
        base = "<base>"
    command = f'python "{brief_script()}" review --package "{package}" --ticket {step.ticket}'
    command += (f" --base {base}" if base else "") + f' --head {target or "<head>"}'
    command += f" --track {step.track}" if step.track else ""
    command += "".join(f" --journey {journey}" for journey in step.journeys)
    command += ' --screenshots "<走查截图目录>"' if step.track == "semantic" else ""
    return command + (" --confirm" if step.kind == "confirm" else "")


def _action(step: Step, command: str, important: bool = True) -> dict[str, Any]:
    subject = step.ticket if step.ticket == PACKAGE_TICKET else f"ticket:{step.ticket}"
    return {"id": f"report-{step.kind}", "object": subject, "subject": subject, "skill": "/impl-package:do-review",
            "command": command, "reason": step.message, "important": important, "kind": "report"}


def _convert(package: Path, step: Step, head: str | None, ready_command: str = "") -> dict[str, Any] | None:
    if step.kind == "ready":
        return _action(step, ready_command, important=False) if ready_command else None
    if step.kind in {"dispatch", "confirm", "incremental"}:
        return _action(step, _review_command(package, step, head))
    if step.kind == "triage":
        return _action(step, f"分诊 {step.reports[0]}")
    if step.kind == "fix":
        reports = " ".join(f'--report "{path}"' for path in step.reports)
        return _action(step, f'python "{brief_script()}" fix --package "{package}" {reports}')
    if step.kind == "fix-plan":
        return _action(step, "先改 spec.md / plan.yaml / contract-design.yaml / tickets 并提交，再生成修复简报")
    return _action(step, "修正报告格式")


def next_action(package: Path, ticket: str, documents: list[dict[str, Any]], plan: Any, head: str) -> dict[str, Any]:
    """The most urgent review step for one ticket (or `package`) and the command that performs it."""
    if ticket == PACKAGE_TICKET:
        tracks = terminal_tracks(documents, package)
        steps = terminal_steps(package, tracks, coverage_tracks(plan, tracks), head)
        step = steps[0] if steps else Step("ready", ticket, "终审审阅已按计划完成")
        ready = ""
    else:
        document = next((doc for doc in documents if doc.get("id") == ticket), {})
        step = review_steps(package, ticket, required_tracks(document))[0]
        ready = f"impl_package_state.py --package {package} ticket satisfy {ticket} --expect <当前状态>"
    action = _convert(package, step, head, ready)
    return {"kind": step.kind, "reason": step.message, "command": action["command"] if action else ""}


def derive_actions(package: Path, documents: list[dict[str, Any]], plan: Any, ticket_states: dict[str, str],
                   head: str | None) -> list[dict[str, Any]]:
    """Next steps in report mode, from the plan, the report directory and git only."""
    actions: list[dict[str, Any]] = []

    try:
        for document in documents:
            ticket = document.get("id")
            tracks = required_tracks(document)
            if not tracks or ticket_states.get(ticket) in {"SATISFIED", "RETIRED"}:
                continue
            steps = review_steps(package, ticket, tracks)
            # No report yet means implementation may still be running: stay quiet instead of nagging.
            if not load_reports(report_dir(package, ticket))[0] and not any(s.kind == "format" for s in steps):
                continue
            satisfy = f"impl_package_state.py --package {package} ticket satisfy {ticket} --expect {ticket_states.get(ticket, 'PENDING')}"
            actions.extend(a for a in (_convert(package, step, head, satisfy) for step in steps) if a)
        states = [ticket_states.get(doc.get("id")) for doc in documents]
        if states and all(state in {"SATISFIED", "RETIRED"} for state in states) and head:
            tracks = terminal_tracks(documents, package)
            actions.extend(a for a in (_convert(package, step, head) for step in terminal_steps(package, tracks, coverage_tracks(plan, tracks), head)) if a)
    except (OSError, ValueError, FileNotFoundError) as exc:
        actions.append({"id": "report-unreadable", "object": "attempt", "subject": "attempt", "skill": "/impl-package:do-review",
                        "command": "核对审阅报告目录", "reason": f"无法读取审阅报告：{exc}", "important": True, "kind": "report"})
    return actions
