"""Single-package retrospective metrics for the Gate Owner Summary (read-only, deterministic)."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import usage_log
from .evidence_facts import _git_result, runtime_changed_files
from .override import _tolerant_trail_rows
from .state_core import ATTEMPT_ID_RE, STATE_PATH, _repo_root

MIN_OVERRIDE_REASON_CHARS = 8
DELTA_REVIEW_MAX_FILES = 15
DELTA_REVIEW_MAX_LINES = 400
CLI_REWORK_COMMANDS = (
    "package check-spec",
    "package validate",
    "evidence add",
    "ticket satisfy",
    "gate pass",
)
USAGE_SCOPE_NOTE = "本机同期（usage log 不记录包路径）"


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _load_state(package: Path) -> dict[str, Any] | None:
    try:
        value = json.loads((package / STATE_PATH).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def retro_home() -> Path:
    """Root for retro archives outside the reviewed repo (mirrors do-review's review-home)."""
    override = os.environ.get("IMPL_PACKAGE_RETRO_HOME")
    if override:
        candidate = Path(override)
        if candidate.is_absolute():
            return candidate.resolve()
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return (base / "impl-package" / "retro").resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "impl-package" / "retro").resolve()
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".local" / "state"
    return (base / "impl-package" / "retro").resolve()


def _main_repo_root(package: Path) -> Path | None:
    code, out, _ = _git_result(package, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if code != 0 or not out:
        return None
    common = Path(out)
    return common.parent if common.name == ".git" else common


def _archive_path(package: Path, attempt: str) -> Path:
    if ATTEMPT_ID_RE.fullmatch(attempt) is None:
        raise ValueError(f"invalid Attempt ID: {attempt!r}")
    main_root = _main_repo_root(package)
    if main_root is None:
        raise ValueError("package is not in a Git repository")
    return retro_home() / main_root.name / package.resolve().name / f"{attempt}.json"


def _gate_record(state: dict[str, Any] | None, attempt: str) -> dict[str, Any] | None:
    history = state.get("attemptHistory") if isinstance(state, dict) else None
    if not isinstance(history, list):
        return None
    for row in history:
        if isinstance(row, dict) and row.get("id") == attempt and isinstance(row.get("gate"), dict):
            return row["gate"]
    return None


def write_archive(
    package: Path,
    attempt: str | None = None,
    *,
    gate_verdict: str | None = None,
    comparison_commit: str | None = None,
) -> dict[str, Any]:
    """Write the full retro payload to retro-home; returns the written payload."""
    package = Path(package)
    state = _load_state(package)
    if attempt is None and isinstance(state, dict) and isinstance(state.get("attempt"), dict):
        attempt = state["attempt"].get("id")
    if not isinstance(attempt, str) or not attempt:
        raise ValueError("current Attempt is unknown")
    target = _archive_path(package, attempt)
    payload = collect(package, attempt)
    gate = _gate_record(state, attempt) or {}
    repo_root = _repo_root(package).resolve()
    try:
        package_relative = package.resolve().relative_to(repo_root).as_posix()
    except ValueError as exc:
        raise ValueError(f"package is outside the repository: {package}") from exc
    archived = {
        **payload,
        "packagePath": package_relative,
        "gateVerdict": gate_verdict if gate_verdict is not None else gate.get("verdict"),
        "comparisonCommit": comparison_commit if comparison_commit is not None else gate.get("comparisonCommit"),
        "writtenAt": _iso(datetime.now(timezone.utc)),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=target.name + ".", dir=target.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(archived, ensure_ascii=False, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return archived


def _escape_command(row: dict[str, Any]) -> str:
    deviation = str(row.get("deviation") or "")
    return deviation.split(": ", 1)[0] if ": " in deviation else "unknown"


def _reason_warnings(reasons: list[str], label: str) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    for reason in reasons:
        length = len(reason)
        if length < MIN_OVERRIDE_REASON_CHARS:
            warnings.append({
                "type": "shortReason",
                "message": f"{label}理由少于 {MIN_OVERRIDE_REASON_CHARS} 字（{length} 字）：{reason or '（空）'}",
            })
    counts: dict[str, int] = {}
    for reason in reasons:
        counts[reason] = counts.get(reason, 0) + 1
    for reason, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        if count > 1:
            warnings.append({
                "type": "duplicateReason",
                "message": f"{label}多条理由完全相同（{count} 次）：{reason or '（空）'}",
            })
    return warnings


def _trail_overrides(rows: list[dict[str, Any]]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if str(row.get("kind", "")).lower() != "escape":
            continue
        deviation = str(row.get("deviation") or "")
        command = _escape_command(row)
        reason = str(row.get("reason") or "").strip()
        items.append({"command": command, "deviation": deviation, "reason": reason, "ts": row.get("ts")})
        key = (command, deviation)
        if key not in groups:
            groups[key] = {"command": command, "deviation": deviation, "count": 0}
        groups[key]["count"] += 1
    warnings = _reason_warnings([item["reason"] for item in items], "trail escape ")
    return {
        "status": "ok",
        "count": len(items),
        "groups": list(groups.values()),
        "items": items,
        "warnings": warnings,
    }


def _kickoff_overrides(package: Path) -> dict[str, Any]:
    path = package / "kickoff-state.json"
    if not path.is_file():
        return {"status": "absent", "items": [], "warnings": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "no-data", "reason": f"kickoff-state.json 读取失败：{exc}", "items": [], "warnings": []}
    raw = data.get("overrides") if isinstance(data, dict) else None
    if raw is None:
        return {"status": "ok", "items": [], "warnings": []}
    if not isinstance(raw, list):
        return {"status": "no-data", "reason": "kickoff-state.json overrides 不是数组", "items": [], "warnings": []}
    items = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        items.append({
            "stage": entry.get("stage"),
            "target": entry.get("target"),
            "reason": str(entry.get("reason") or "").strip(),
            "skipped": entry.get("skipped"),
            "ts": entry.get("ts"),
        })
    warnings = _reason_warnings([item["reason"] for item in items], "kickoff ")
    return {"status": "ok", "items": items, "warnings": warnings}


def _ledger_overrides(package: Path, state: dict[str, Any] | None) -> dict[str, Any]:
    artifacts: list[str] = []
    if isinstance(state, dict) and isinstance(state.get("evidenceIndex"), dict):
        for records in state["evidenceIndex"].values():
            if not isinstance(records, list):
                continue
            for record in records:
                if not isinstance(record, dict) or record.get("kind") != "review":
                    continue
                artifact = record.get("artifact")
                if isinstance(artifact, str) and artifact.strip().startswith("review-home:"):
                    normalized = artifact.strip()
                    if normalized not in artifacts:
                        artifacts.append(normalized)
    if not artifacts:
        return {
            "status": "skipped",
            "reason": "state 中无 review-home: review evidence artifact，无法推出 ledger",
            "items": [],
            "warnings": [],
        }
    try:
        from .next_engine.facts import _review_modules

        ledger_module, *_ = _review_modules(package)
    except Exception as exc:
        return {
            "status": "skipped",
            "reason": f"无法加载 do-review 模块，跳过：{exc}",
            "items": [],
            "warnings": [],
        }
    items: list[dict[str, Any]] = []
    resolved_any = False
    unresolved: list[str] = []
    for artifact in artifacts:
        try:
            ledger = ledger_module.resolve_review_home_ref(artifact)
        except Exception:
            ledger = None
        state_file = ledger.with_suffix(".rounds.json") if ledger is not None else None
        if state_file is None or not state_file.is_file():
            unresolved.append(artifact)
            continue
        try:
            ledger_state = json.loads(state_file.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            unresolved.append(artifact)
            continue
        decisions = ledger_state.get("decisions") if isinstance(ledger_state, dict) else None
        resolved_any = True
        for row in decisions if isinstance(decisions, list) else []:
            if not isinstance(row, dict):
                continue
            override = str(row.get("override") or "").strip()
            if not override:
                continue
            items.append({
                "ledger": artifact,
                "at": row.get("at"),
                "group": row.get("group"),
                "action": row.get("action"),
                "override": override,
                "reason": str(row.get("reason") or override).strip(),
            })
    if not resolved_any:
        return {
            "status": "skipped",
            "reason": "由 review evidence artifact 推不出可读的 ledger（rounds 文件不存在或不可读）",
            "unresolved": unresolved,
            "items": [],
            "warnings": [],
        }
    warnings = _reason_warnings([item["override"] for item in items], "do-review ledger ")
    return {
        "status": "ok",
        "items": items,
        "warnings": warnings,
        **({"unresolved": unresolved} if unresolved else {}),
    }


def _delta_reviews(package: Path, rows: list[dict[str, Any]]) -> dict[str, Any]:
    latest: dict[str, Any] | None = None
    for row in rows:
        if row.get("key") == "review.terminal_summary" and isinstance(row.get("value"), dict):
            latest = row["value"]
    if latest is None:
        return {
            "status": "no-data",
            "reason": "trail 中无 review.terminal_summary",
            "segments": [],
            "warnings": [],
        }
    reviews = latest.get("deltaReviews")
    if reviews is None:
        return {"status": "ok", "segments": [], "warnings": []}
    if not isinstance(reviews, list):
        return {
            "status": "no-data",
            "reason": "review.terminal_summary.deltaReviews 不是数组",
            "segments": [],
            "warnings": [],
        }
    try:
        repo = _repo_root(package)
        package_rel = package.resolve().relative_to(repo.resolve()).as_posix()
    except Exception as exc:
        return {
            "status": "no-data",
            "reason": f"无法确定 Git 仓库或包目录：{exc}",
            "segments": [],
            "warnings": [],
        }
    segments: list[dict[str, Any]] = []
    warnings: list[str] = []
    for item in reviews:
        if not isinstance(item, dict):
            continue
        source, target = item.get("from"), item.get("to")
        segment: dict[str, Any] = {
            "from": source,
            "to": target,
            "files": None,
            "insertions": None,
            "deletions": None,
            "lines": None,
            "warn": False,
        }
        if not isinstance(source, str) or not source or not isinstance(target, str) or not target:
            segment["note"] = "无数据：缺少 from/to"
            segments.append(segment)
            continue
        changed = runtime_changed_files(repo, package_rel, source, target)
        if changed is None:
            segment["note"] = "无数据：git diff 失败"
            segments.append(segment)
            continue
        files = len(changed)
        insertions = deletions = 0
        stats_ok = True
        if changed:
            code, out, _ = _git_result(
                repo, "diff", "--shortstat", "--no-renames", source, target, "--", *changed,
            )
            if code != 0:
                stats_ok = False
            elif out:
                insert = re.search(r"(\d+) insertion", out)
                delete = re.search(r"(\d+) deletion", out)
                if not re.search(r"\d+ files? changed", out) and not insert and not delete:
                    stats_ok = False
                insertions = int(insert.group(1)) if insert else 0
                deletions = int(delete.group(1)) if delete else 0
        segment["files"] = files
        if stats_ok:
            segment["insertions"] = insertions
            segment["deletions"] = deletions
            segment["lines"] = insertions + deletions
        else:
            segment["note"] = "无数据：--shortstat 不可解析"
        if files > DELTA_REVIEW_MAX_FILES or (
            segment["lines"] is not None and segment["lines"] > DELTA_REVIEW_MAX_LINES
        ):
            segment["warn"] = True
            segment["warning"] = "疑似应重启终审"
            warnings.append(
                f"delta review {str(source)[:7]}→{str(target)[:7]} 改动 {files} 个运行时文件"
                f"/{segment['lines'] if segment['lines'] is not None else '无数据'} 行，疑似应重启终审"
            )
        segments.append(segment)
    return {
        "status": "ok",
        "segments": segments,
        "warnings": warnings,
        "surfaces": "package.yaml assessment.surfaces 无法直接映射路径，未计入",
    }


def _evidence_override(state: dict[str, Any] | None, rows: list[dict[str, Any]]) -> dict[str, Any]:
    escapes = []
    for row in rows:
        if str(row.get("kind", "")).lower() != "escape":
            continue
        if _escape_command(row) != "evidence add":
            continue
        escapes.append({
            "deviation": str(row.get("deviation") or ""),
            "reason": str(row.get("reason") or "").strip(),
            "ts": row.get("ts"),
        })
    if not escapes:
        return {"present": False, "escapes": [], "journeyStepsAfter": 0}
    stamps = [ts for ts in (_parse_ts(item["ts"]) for item in escapes) if ts is not None]
    if not stamps or not isinstance(state, dict) or not isinstance(state.get("evidenceIndex"), dict):
        return {
            "present": True,
            "escapes": escapes,
            "journeyStepsAfter": None,
            "note": "无数据：缺少 escape 时间或 state",
        }
    earliest = min(stamps)
    count = 0
    for records in state["evidenceIndex"].values():
        if not isinstance(records, list):
            continue
        for record in records:
            if not isinstance(record, dict) or record.get("kind") != "journey-step":
                continue
            recorded = _parse_ts(record.get("recordedAt"))
            if recorded is not None and recorded > earliest:
                count += 1
    return {
        "present": True,
        "escapes": escapes,
        "journeyStepsAfter": count,
        "afterEscapeAt": _iso(earliest),
    }


def _cli_rework(rows: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    first_ts = None
    for row in rows:
        parsed = _parse_ts(row.get("ts"))
        if parsed is not None:
            first_ts = parsed
            break
    base = {
        "status": "no-data",
        "scope": USAGE_SCOPE_NOTE,
        "commands": {},
    }
    if first_ts is None:
        return {**base, "reason": "trail 无可用时间戳"}
    path = Path(usage_log.log_path())
    if not path.is_file():
        return {**base, "reason": "usage log 不存在"}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        return {**base, "reason": f"usage log 读取失败：{exc}"}
    counts: dict[str, int] = {command: 0 for command in CLI_REWORK_COMMANDS}
    reasons: dict[str, dict[str, int]] = {command: {} for command in CLI_REWORK_COMMANDS}
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict) or row.get("ok") is not False:
            continue
        command = row.get("command")
        if command not in counts:
            continue
        ts = _parse_ts(row.get("ts"))
        if ts is None or ts < first_ts or ts > now:
            continue
        counts[command] += 1
        reason = row.get("reason")
        first_line = str(reason).splitlines()[0].strip() if isinstance(reason, str) and reason.strip() else None
        if first_line:
            reasons[command][first_line] = reasons[command].get(first_line, 0) + 1
    commands: dict[str, Any] = {}
    for command in CLI_REWORK_COMMANDS:
        top_reason = None
        top_count = 0
        if reasons[command]:
            top_reason, top_count = sorted(reasons[command].items(), key=lambda item: (-item[1], item[0]))[0]
        commands[command] = {
            "failures": counts[command],
            "topReason": top_reason,
            "topReasonCount": top_count,
        }
    return {
        "status": "ok",
        "scope": USAGE_SCOPE_NOTE,
        "windowFrom": _iso(first_ts),
        "commands": commands,
    }


def _closeout(rows: list[dict[str, Any]]) -> dict[str, Any]:
    terminal_at = None
    for row in rows:
        if row.get("key") == "review.terminal_summary":
            parsed = _parse_ts(row.get("ts"))
            if parsed is not None:
                terminal_at = parsed
                break
    if terminal_at is None:
        return {"status": "no-data", "reason": "trail 中无 review.terminal_summary 记录", "durationSeconds": None}
    gate_at = None
    for row in rows:
        if row.get("kind") == "result" and row.get("transition") == "gate":
            parsed = _parse_ts(row.get("ts"))
            if parsed is not None:
                gate_at = parsed
    if gate_at is None:
        return {"status": "no-data", "reason": "trail 中无 Gate 写入记录", "durationSeconds": None}
    return {
        "status": "ok",
        "terminalSummaryAt": _iso(terminal_at),
        "gateAt": _iso(gate_at),
        "durationSeconds": max(0, int((gate_at - terminal_at).total_seconds())),
    }


def _safe(producer, fallback: dict[str, Any]) -> dict[str, Any]:
    try:
        return producer()
    except Exception as exc:
        return {**fallback, "status": "no-data", "reason": f"读取失败：{exc}"}


def collect(package: Path, attempt: str | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    package = Path(package)
    state = _load_state(package)
    if attempt is None and isinstance(state, dict) and isinstance(state.get("attempt"), dict):
        attempt = state["attempt"].get("id")
    rows: list[dict[str, Any]] = []
    if isinstance(attempt, str) and attempt:
        try:
            rows = _tolerant_trail_rows(package, attempt)
        except Exception:
            rows = []
    overrides = _safe(
        lambda: {
            "trail": _trail_overrides(rows),
            "kickoff": _kickoff_overrides(package),
            "ledger": _ledger_overrides(package, state),
        },
        {"trail": {"status": "no-data", "count": 0, "groups": [], "items": [], "warnings": []},
         "kickoff": {"status": "no-data", "items": [], "warnings": []},
         "ledger": {"status": "no-data", "items": [], "warnings": []}},
    )
    try:
        archive_path_value: str | None = str(_archive_path(package, attempt)) if isinstance(attempt, str) and attempt else None
    except Exception:
        archive_path_value = None
    return {
        "attempt": attempt,
        "archivePath": archive_path_value,
        "overrides": overrides,
        "deltaReviews": _safe(
            lambda: _delta_reviews(package, rows),
            {"status": "no-data", "reason": "无数据", "segments": [], "warnings": []},
        ),
        "evidenceOverride": _safe(
            lambda: _evidence_override(state, rows),
            {"present": False, "escapes": [], "journeyStepsAfter": None},
        ),
        "cliRework": _safe(
            lambda: _cli_rework(rows, now or datetime.now(timezone.utc)),
            {"status": "no-data", "scope": USAGE_SCOPE_NOTE, "commands": {}, "reason": "无数据"},
        ),
        "closeout": _safe(
            lambda: _closeout(rows),
            {"status": "no-data", "reason": "无数据", "durationSeconds": None},
        ),
    }


def _format_duration(seconds: int) -> str:
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def render_lines(data: dict[str, Any]) -> list[str]:
    """Owner Summary markdown block (``## 复盘``), each line newline-terminated."""
    lines = ["\n## 复盘\n"]
    overrides = data.get("overrides") or {}

    trail = overrides.get("trail") or {}
    if trail.get("status") != "ok":
        lines.append(f"- 流程 override：无数据（{trail.get('reason') or '读取失败'}）\n")
    elif not trail.get("items"):
        lines.append("- 流程 override：无\n")
    else:
        command_counts: dict[str, int] = {}
        for item in trail["items"]:
            command_counts[item["command"]] = command_counts.get(item["command"], 0) + 1
        breakdown = "，".join(f"{command} {count} 次" for command, count in command_counts.items())
        lines.append(f"- 流程 override：{trail.get('count', len(trail['items']))} 条（{breakdown}）\n")
        for group in trail.get("groups", []):
            lines.append(f"  - {group['command']}：{group['deviation']}（{group['count']} 次）\n")
        for warning in trail.get("warnings", []):
            lines.append(f"  - ⚠ {warning['message']}\n")

    kickoff = overrides.get("kickoff") or {}
    if kickoff.get("status") == "absent":
        pass
    elif kickoff.get("status") != "ok":
        lines.append(f"- kickoff overrides：无数据（{kickoff.get('reason') or '读取失败'}）\n")
    elif kickoff.get("items"):
        lines.append(f"- kickoff overrides：{len(kickoff['items'])} 条\n")
        for item in kickoff["items"]:
            skipped = item.get("skipped")
            skipped_text = f"，跳过 {len(skipped)} 项" if isinstance(skipped, list) else ""
            lines.append(
                f"  - {item.get('stage')}→{item.get('target')}：{item.get('reason') or '（空）'}{skipped_text}\n"
            )
        for warning in kickoff.get("warnings", []):
            lines.append(f"  - ⚠ {warning['message']}\n")
    else:
        lines.append("- kickoff overrides：0 条\n")

    ledger = overrides.get("ledger") or {}
    if ledger.get("status") == "skipped":
        lines.append(f"- do-review ledger override：跳过（{ledger.get('reason') or '无法推出 ledger'}）\n")
    elif ledger.get("status") != "ok":
        lines.append(f"- do-review ledger override：无数据（{ledger.get('reason') or '读取失败'}）\n")
    else:
        lines.append(f"- do-review ledger override：{len(ledger.get('items', []))} 条\n")
        for item in ledger.get("items", []):
            lines.append(f"  - {item.get('at') or '无时间'}：{item.get('override')}\n")
        for warning in ledger.get("warnings", []):
            lines.append(f"  - ⚠ {warning['message']}\n")

    delta = data.get("deltaReviews") or {}
    if delta.get("status") != "ok":
        lines.append(f"- 终审 delta review 规模：无数据（{delta.get('reason') or '读取失败'}）\n")
    elif not delta.get("segments"):
        lines.append("- 终审 delta review 规模：无 delta 段\n")
    else:
        for segment in delta["segments"]:
            label = f"{str(segment.get('from') or '')[:7]}→{str(segment.get('to') or '')[:7]}"
            files = segment.get("files")
            line_count = segment.get("lines")
            if files is None:
                lines.append(f"- 终审 delta review {label}：无数据（{segment.get('note') or 'git 不可用'}）\n")
                continue
            detail = f"{files} 个运行时文件 / {line_count if line_count is not None else '无数据'} 行"
            if segment.get("insertions") is not None and segment.get("deletions") is not None:
                detail += f"（+{segment['insertions']}/-{segment['deletions']}）"
            if segment.get("warn"):
                lines.append(f"- ⚠ 终审 delta review {label}：{detail}，{segment.get('warning', '疑似应重启终审')}\n")
            else:
                lines.append(f"- 终审 delta review {label}：{detail}\n")

    evidence = data.get("evidenceOverride") or {}
    if not evidence.get("present"):
        lines.append("- evidence override：无\n")
    else:
        count = evidence.get("journeyStepsAfter")
        count_text = str(count) if count is not None else "无数据"
        lines.append(
            f"- evidence override：{len(evidence.get('escapes', []))} 条；其后登记 journey-step 证据 {count_text} 条\n"
        )
        for item in evidence.get("escapes", []):
            lines.append(f"  - {item.get('deviation')} — {item.get('reason')}\n")

    cli = data.get("cliRework") or {}
    if cli.get("status") != "ok":
        lines.append(f"- CLI 返工（本机同期）：无数据（{cli.get('reason') or '读取失败'}）\n")
    else:
        parts = []
        for command in CLI_REWORK_COMMANDS:
            row = (cli.get("commands") or {}).get(command) or {}
            failures = row.get("failures", 0)
            if not failures:
                continue
            suffix = f"（最常见：{row['topReason']}）" if row.get("topReason") else ""
            parts.append(f"{command} {failures} 次{suffix}")
        detail = "；".join(parts) if parts else "无失败"
        lines.append(f"- CLI 返工（本机同期）：{detail}\n")

    closeout = data.get("closeout") or {}
    if closeout.get("status") != "ok":
        lines.append(f"- 收尾时长：无数据（{closeout.get('reason') or '读取失败'}）\n")
    else:
        lines.append(
            f"- 收尾时长：{_format_duration(closeout.get('durationSeconds') or 0)}"
            f"（{closeout.get('terminalSummaryAt')} → {closeout.get('gateAt')}）\n"
        )
    return lines


def render_text(data: dict[str, Any]) -> str:
    return "".join(render_lines(data)).lstrip("\n")
