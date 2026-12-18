"""Shared Gate facts: terminal review coverage and live package references."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import review_reports
from .evidence_facts import SituationError, _git_result, _runtime_diff, _safe_relative_path, review_home_relative

LIVE_PACKAGE_REFERENCE_RE = re.compile(
    r"(?<![A-Za-z0-9_])docs/implementations/([A-Za-z0-9][A-Za-z0-9._-]*)/"
)
RETIRED_PACKAGES_REL = "docs/implementations/retired.json"
TERMINAL_SUMMARY_HINT = "用 trail append 写入该 fact，最小示例见 `impl_package_state.py --package <package> trail append --help`"


def _when_attempt_all_tickets_terminal(context: Any) -> Any:
    from .next_engine.models import _fact_value

    state = context.state()
    if state is None:
        return context.state_required() or context.unknown("state.json 无法判定")
    rows = state.get("tickets", {})
    if not isinstance(rows, dict) or not rows:
        return _fact_value(False)
    return _fact_value(all(isinstance(row, dict) and row.get("state") in {"SATISFIED", "RETIRED"} for row in rows.values()))


def _when_attempt_terminal_coverage_complete(context: Any) -> Any:
    from .admission import REVIEW_TRACKS
    from .next_engine.models import _fact_value

    summary_fact = context._latest_fact("review.terminal_summary")
    near_terminal = _when_attempt_all_tickets_terminal(context)
    if not near_terminal.known:
        return near_terminal
    if near_terminal.value is not True:
        return context.unknown("尚未进入终审阶段，terminal-final coverage 暂不适用")

    model = getattr(context.snapshot, "model", None)
    if model is not None and review_reports.is_report_mode(getattr(model, "tickets", None)):
        head = context.snapshot.head
        if not head:
            return context.unknown("无法读取当前 HEAD，不能核对终审覆盖")
        gaps = review_reports.terminal_gaps(context.snapshot.package, model.tickets, getattr(model, "plan", None), head)
        return _fact_value(False, "；".join(gaps)) if gaps else _fact_value(True)

    summary = summary_fact.value if summary_fact is not None else None
    if not isinstance(summary, dict):
        return _fact_value(False, f"缺少 review.terminal_summary fact；{TERMINAL_SUMMARY_HINT}")
    head = context.snapshot.head

    def head_drift_non_runtime(commit: Any) -> bool:
        """commit 是 HEAD 的祖先，且 commit..HEAD 只改了本包或非运行时路径（只提交文档不必重审）。"""
        snapshot = context.snapshot.reader
        repo, package_rel = getattr(snapshot, "repo", None), getattr(snapshot, "package_rel", None)
        if not head or not isinstance(commit, str) or not commit or repo is None or package_rel is None:
            return False
        if _git_result(repo, "merge-base", "--is-ancestor", commit, head)[0] != 0:
            return False
        return not _runtime_diff(repo, package_rel.as_posix(), commit, head)

    if not head or (summary.get("comparisonHead") != head and not head_drift_non_runtime(summary.get("comparisonHead"))):
        return _fact_value(False, f"terminal_summary.comparisonHead 是 {summary.get('comparisonHead')!r}，必须等于当前 HEAD 完整 SHA {head!r}")
    for field, track in (("safetyApplicable", "Track D"), ("architectureApplicable", "Track B")):
        if not isinstance(summary.get(field), bool):
            return _fact_value(False, f"terminal_summary.{field} 缺失或不是布尔值（true 时还需要 {track} 的 PASS）")
    model = getattr(context.snapshot, "model", None)
    package_data = getattr(model, "package", None) if model is not None else None
    if not isinstance(package_data, dict):
        return context.unknown("package model 未加载，无法核对 assessment.surfaces 与 architectureApplicable")
    surfaces = (package_data.get("assessment") or {}).get("surfaces")
    if not isinstance(surfaces, dict):
        return context.unknown("package.yaml 缺少 assessment.surfaces，无法核对 Track B 适用性")
    if any(isinstance(value, list) and value for value in surfaces.values()) and summary["architectureApplicable"] is False:
        return _fact_value(False, "package.yaml assessment.surfaces 非空，Track B 必须适用（architectureApplicable 不能为 false）")
    run_id = summary.get("reviewRunId")
    results = summary.get("results")
    if not isinstance(run_id, str) or not run_id.strip():
        return _fact_value(False, "terminal_summary.reviewRunId 缺失或为空")
    if not isinstance(results, list):
        return _fact_value(False, "terminal_summary.results 缺失或不是数组；每轨一项 {track, verdict, reviewedHead, artifact}")
    required = {"Track A", "Track C"}
    if summary["safetyApplicable"]:
        required.add("Track D")
    if summary["architectureApplicable"]:
        required.add("Track B")
    by_track = {}
    for result in results:
        if not isinstance(result, dict) or not isinstance(result.get("track"), str) or result["track"] not in REVIEW_TRACKS:
            return _fact_value(False, "terminal_summary 的 results 含未知 track")
        track = result["track"]
        if track in by_track or result.get("verdict") != "PASS":
            return _fact_value(False, f"{track} 重复出现或 verdict 不是 PASS")
        by_track[track] = result
    if not required <= by_track.keys():
        return _fact_value(False, f"缺少必需轨的 PASS：{sorted(required - by_track.keys())}")

    delta_reviews: list[dict[str, Any]] = []
    raw_delta = summary.get("deltaReviews")
    if raw_delta is not None:
        if not isinstance(raw_delta, list):
            return _fact_value(False, "terminal_summary.deltaReviews 不是数组")
        repo = getattr(context.snapshot.reader, "repo", None)
        for index, item in enumerate(raw_delta):
            label = f"deltaReviews[{index}]"
            if not isinstance(item, dict):
                return _fact_value(False, f"{label} 不是 object")
            source, target = item.get("from"), item.get("to")
            if not isinstance(source, str) or not source or not isinstance(target, str) or not target:
                return _fact_value(False, f"{label} 缺少非空 from/to commit")
            if item.get("verdict") != "PASS":
                return _fact_value(False, f"{label}.verdict 不是 PASS")
            if not isinstance(item.get("reason"), str) or not item["reason"].strip():
                return _fact_value(False, f"{label}.reason 缺失或为空")
            if not isinstance(item.get("judgedBy"), str) or not item["judgedBy"].strip():
                return _fact_value(False, f"{label}.judgedBy 缺失或为空")
            artifact = item.get("artifact")
            if review_home_relative(artifact) is None and (
                not isinstance(artifact, str) or not artifact or Path(artifact).is_absolute() or ".." in Path(artifact).parts
            ):
                return _fact_value(False, f"{label}.artifact 非法（须为 review-home: 路径或包内相对路径）：{artifact!r}")
            if repo is None:
                return _fact_value(False, f"{label} 无法核对祖先关系：package 不在 Git 仓库内")
            if _git_result(repo, "merge-base", "--is-ancestor", target, head)[0] != 0:
                return _fact_value(False, f"{label}.to {target!r} 不是当前 HEAD 的祖先或等于 HEAD")
            if _git_result(repo, "merge-base", "--is-ancestor", source, target)[0] != 0:
                return _fact_value(False, f"{label}.from {source!r} 不是 to {target!r} 的祖先")
            delta_reviews.append(item)

    def delta_chain_covers(start: str) -> bool:
        """start 能沿 PASS deltaReviews 首尾相接走到 HEAD 或仅剩非运行时漂移的提交。"""
        seen, stack = {start}, [start]
        while stack:
            current = stack.pop()
            if current == head or head_drift_non_runtime(current):
                return True
            for item in delta_reviews:
                if item["from"] == current and item["to"] not in seen:
                    seen.add(item["to"])
                    stack.append(item["to"])
        return False

    def artifact_text(value: Any) -> str | None:
        if review_home_relative(value) is not None:
            # Package-external review artifacts are validated syntactically only: state must stay readable
            # when the review home moved or this machine no longer holds the file.
            return str(value)
        if not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts:
            return None
        try:
            view = context.snapshot.reader.read(value)
        except (SituationError, OSError, ValueError):
            return None
        return view.text if not view.error else None

    artifacts = set()
    for track, result in by_track.items():
        reviewed_head = result.get("reviewedHead")
        external = review_home_relative(result.get("artifact"))
        report = artifact_text(result.get("artifact"))
        if not isinstance(reviewed_head, str) or not reviewed_head or not report:
            return _fact_value(False, f"{track} 缺少 reviewedHead，或 artifact 报告读不到（须为包内相对路径或 review-home: 路径）：{result.get('artifact')!r}")
        artifact = f"review-home:{external.as_posix()}" if external is not None else _safe_relative_path(context.snapshot.package, result["artifact"])
        if artifact in artifacts:
            return _fact_value(False, f"{track} 的报告路径与其它轨重复：{artifact}")
        artifacts.add(artifact)
        if external is None:
            header = dict(line.split(": ", 1) for line in report.splitlines()[:4] if ": " in line)
            if header != {"verdict": "PASS", "reviewed-head": reviewed_head, "review-run": run_id, "review-track": track}:
                expected_header = {"verdict": "PASS", "reviewed-head": reviewed_head, "review-run": run_id, "review-track": track}
                return _fact_value(False, f"{track} 报告前四行头不匹配；期望 {expected_header}，实际 {header}")
        if track == "Track A" and result.get("reused") is True:
            return _fact_value(False, "Track A 不能 reused")
        if reviewed_head != head and not head_drift_non_runtime(reviewed_head):
            if not delta_chain_covers(reviewed_head):
                # 复用判据由 parent 对照该轨输入裁决，保留同一 ReviewRun 的 PASS 和 delta 证据。
                if track == "Track A" or result.get("reused") is not True or not artifact_text(result.get("reuseEvidence")):
                    return _fact_value(
                        False,
                        f"{track} 的 reviewedHead {reviewed_head!r} 非当前 HEAD 且没有到 HEAD 的 PASS deltaReviews 链，"
                        "或缺少 reused 标记/reuseEvidence",
                    )
    return _fact_value(True)


def terminal_delta_reviews(package: Path, attempt: str | None = None) -> list[dict[str, Any]]:
    """Latest terminal_summary.deltaReviews rows for Owner Summary rendering (tolerant)."""
    if not attempt:
        return []
    from .attempt_store import _active_trail_rows

    try:
        rows = _active_trail_rows(package, attempt)
    except (OSError, SituationError, ValueError):
        return []
    latest = None
    for row in rows:
        if isinstance(row, dict) and row.get("key") == "review.terminal_summary" and isinstance(row.get("value"), dict):
            latest = row["value"]
    reviews = latest.get("deltaReviews") if isinstance(latest, dict) else None
    return [dict(item) for item in reviews if isinstance(item, dict)] if isinstance(reviews, list) else []


def terminal_coverage_fact_from_snapshot(snapshot: Any) -> Any:
    from .next_engine.context import FactContext

    context = FactContext(snapshot, "attempt", snapshot.state.attempt_id or "attempt")
    return _when_attempt_terminal_coverage_complete(context)


def terminal_coverage_fact(package: Path) -> Any:
    """Return attempt.terminal_coverage_complete for a worktree package (used by pass Gate)."""
    from .next_engine.models import Fact
    from .next_engine.package import PackageReader
    from .next_engine.snapshot import _build_snapshot

    try:
        snapshot = _build_snapshot(PackageReader(package))
        return terminal_coverage_fact_from_snapshot(snapshot)
    except (OSError, UnicodeError, SituationError) as exc:
        return Fact.unknown(f"无法判定 terminal coverage：{exc}")


def _read_repo_relative(reader: Any, relative: str) -> Any:
    """Read a repository-relative file from the worktree."""
    from .next_engine.models import FileView

    if reader.repo is None:
        return FileView(relative, error="package 不在 Git 仓库内，无法读取 repository-relative 文件")
    try:
        path = _safe_relative_path(reader.repo, relative)
        if not path.is_file():
            return FileView(relative, error=f"{relative} 不存在")
        return FileView(relative, path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, SituationError) as exc:
        return FileView(relative, error=f"cannot read {relative}: {exc}")


def _live_reference_document_paths(reader: Any) -> list[str]:
    paths = [
        "decision.md",
        "spec.md",
        "package.yaml",
        "acceptance.yaml",
        "contract-design.yaml",
        "plan.yaml",
        "execution-findings.yaml",
    ]
    directory = reader.package / "tickets"
    if directory.is_dir():
        try:
            for child in directory.glob("**/*.yaml"):
                if child.is_file():
                    paths.append(child.relative_to(reader.package).as_posix())
        except OSError as exc:
            raise SituationError(f"cannot list {directory}: {exc}") from exc
    try:
        for child in reader.package.glob("*.patch-plan.yaml"):
            if child.is_file():
                paths.append(child.relative_to(reader.package).as_posix())
    except OSError as exc:
        raise SituationError(f"cannot list {reader.package}: {exc}") from exc
    return sorted(set(paths))


def _retired_package_ids(reader: Any) -> tuple[set[str] | None, str | None]:
    view = _read_repo_relative(reader, RETIRED_PACKAGES_REL)
    if view.error or view.text is None:
        return None, view.error or f"{RETIRED_PACKAGES_REL} 为空"
    try:
        value = json.loads(view.text)
    except json.JSONDecodeError as exc:
        return None, f"{RETIRED_PACKAGES_REL} 不是合法 JSON：{exc}"
    if not isinstance(value, dict) or not isinstance(value.get("packages"), list):
        return None, f"{RETIRED_PACKAGES_REL} 缺少 packages list"
    package_ids: set[str] = set()
    for index, item in enumerate(value["packages"]):
        if not isinstance(item, dict) or not isinstance(item.get("package_id"), str) or not item["package_id"].strip():
            return None, f"{RETIRED_PACKAGES_REL} packages[{index}].package_id 无效"
        package_ids.add(item["package_id"])
    return package_ids, None


def _live_package_reference_fact(reader: Any) -> Any:
    from .next_engine.models import Fact, _fact_value

    try:
        document_paths = _live_reference_document_paths(reader)
        references: list[tuple[str, str, str]] = []
        current_package_id = reader.package.name
        for relative in document_paths:
            view = reader.read(relative)
            if view.error:
                return Fact.unknown(view.error)
            if view.text is None:
                continue
            for match in LIVE_PACKAGE_REFERENCE_RE.finditer(view.text):
                package_id = match.group(1)
                if package_id == current_package_id:
                    continue
                references.append((relative, match.group(0), package_id))

        retired_ids, error = _retired_package_ids(reader)
        if retired_ids is None:
            return Fact.unknown(error or f"无法读取 {RETIRED_PACKAGES_REL}")

        live_references = [
            (relative, path, package_id)
            for relative, path, package_id in references
            if package_id not in retired_ids
        ]
        if not live_references:
            return _fact_value(False)
        details = "; ".join(
            f"{relative}: {path}"
            for relative, path, _ in dict.fromkeys(live_references)
        )
        return _fact_value(True, reason=f"发现活体 package 引用：{details}")
    except (OSError, UnicodeError, SituationError) as exc:
        return Fact.unknown(f"无法扫描活体 package 引用：{exc}")


def live_package_reference_fact(package: Path) -> Any:
    """Return the computed live-package reference fact for a worktree package."""
    from .next_engine.models import Fact
    from .next_engine.package import PackageReader

    try:
        return _live_package_reference_fact(PackageReader(package))
    except (OSError, UnicodeError, SituationError) as exc:
        return Fact.unknown(f"无法扫描活体 package 引用：{exc}")
