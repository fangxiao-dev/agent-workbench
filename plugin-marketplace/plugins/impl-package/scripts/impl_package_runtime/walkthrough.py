"""`evidence from-walkthrough`: turn one finished Journey walkthrough into journey-step records.

走完旅程立刻登记：读 3.7 acceptance model 的 Journey 步骤和 output/qa/<run>/ 里的截图，生成 run-setup + journey-step
记录（承接链 inputRef/outputRef、runId 前缀、actor/entry 与 acceptance.yaml 逐字一致都自动处理）。默认只打印，
打印出来的 JSON 可直接管道给 `evidence add`；`--apply` 则按 `evidence add` 同一套校验直接登记。
"""
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

from .evidence_facts import evidence_artifact_base

from . import package_model, qa_collect
from .state_core import StateError, _repo_root, _validate_commit

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
SETUP_HINTS = ("setup", "precheck", "walkthrough")


def _run_dir(package: Path, run_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", run_id):
        raise StateError(f"--run must be a plain runId, got {run_id!r}")
    relative = PurePosixPath("output", "qa", run_id, "x")
    main = evidence_artifact_base(package, relative)
    candidates = [main / "output" / "qa" / run_id]
    candidates += [wt / "output" / "qa" / run_id for wt in qa_collect.linked_worktrees(package)]
    for path in candidates:
        if path.is_dir():
            return path
    raise StateError(f"output/qa/{run_id}/ not found in the main worktree or any linked worktree")


def _step_files(files: list[Path], journey: str, step_id: str) -> list[Path]:
    number = step_id.rsplit("-S", 1)[1]
    pattern = re.compile(rf"^(?:{re.escape(journey)}-)?S{number}(?!\d)", re.I)
    return [f for f in files if pattern.match(f.name)]


def _pick_artifact(matches: list[Path], surface: str) -> Path | None:
    images = [f for f in matches if f.suffix.casefold() in IMAGE_SUFFIXES]
    others = [f for f in matches if f.suffix.casefold() not in IMAGE_SUFFIXES]
    if surface == "file":  # 文件步的产物不能是 .md/.txt/.log（与 evidence add 一致）
        others = [f for f in others if f.suffix.casefold() not in {".md", ".txt", ".log"}]
    pool = images if surface == "page" else others if surface == "file" else others or matches
    return sorted(pool)[-1] if pool else None  # 同一步重走多次时取最后一张


def build_records(
    package: Path, journey_id: str, run_id: str, revision: str, walker: str,
    environment: str, skip: set[str], setup_artifact: str | None = None,
) -> list[dict[str, Any]]:
    model = package_model.check_spec(package)
    journeys = {j["id"]: j for j in model.acceptance["journeys"]}
    journey = journeys.get(journey_id)
    if journey is None:
        raise StateError(f"unknown Journey {journey_id}; acceptance.yaml has: {', '.join(journeys)}")
    run_dir = _run_dir(package, run_id)
    files = sorted(p for p in run_dir.iterdir() if p.is_file())
    rel = lambda p: f"output/qa/{run_id}/{p.name}"  # noqa: E731

    if setup_artifact is None:
        setups = [p for p in files if any(h in p.name.casefold() for h in SETUP_HINTS) and p.suffix.casefold() not in IMAGE_SUFFIXES]
        if not setups:
            raise StateError(f"no run-setup artifact in output/qa/{run_id}/ (name containing setup/precheck/walkthrough); pass --setup-artifact <file>")
        setup_path = rel(sorted(setups)[0])
    else:
        setup_path = f"output/qa/{run_id}/{setup_artifact}"
        if not (run_dir / setup_artifact).is_file():
            raise StateError(f"--setup-artifact {setup_artifact} not found in output/qa/{run_id}/")
    records: list[dict[str, Any]] = [{
        "kind": "run-setup", "runId": run_id, "artifact": setup_path, "revision": revision,
        "environment": environment, "conclusion": "supporting",
    }]
    missing: list[str] = []
    previous: dict[str, Any] | None = None
    previous_id: str | None = None
    for step in journey["steps"]:
        surface = {"page": "page", "file": "file", "record": "log"}[step["entryType"]]
        artifact = _pick_artifact(_step_files(files, journey_id, step["id"]), surface)
        if artifact is None:
            if step["id"] not in skip:
                missing.append(step["id"])
            previous, previous_id = None, step["id"]
            continue
        record: dict[str, Any] = {
            "kind": "journey-step", "runId": run_id, "journeyId": journey_id, "stepId": step["id"],
            "actor": step["role"], "entry": step["operationEntry"], "surface": surface,
            "artifact": rel(artifact), "revision": revision, "environment": environment, "conclusion": "supporting",
        }
        if surface == "page":
            record["manualBy"] = walker
        if step["handoff"] is not None:
            if previous is None and step["id"] not in skip and previous_id is not None:
                raise StateError(f"{step['id']} 承接 {previous_id}，但 {previous_id} 没有登记（--skip 或缺产物）；承接链不能断开，请一并跳过或补齐")
            ref = f"{run_id}-{step['handoff']}"  # 业务对象标识需带 runId 前缀：每次 run 用新对象
            record["inputRef"] = ref
            if previous is not None:
                previous["outputRef"] = ref
        previous, previous_id = (None if step["id"] in skip else record), step["id"]
        if step["id"] not in skip:
            records.append(record)
    if missing:
        raise StateError(
            f"no artifact in output/qa/{run_id}/ for step(s): {', '.join(missing)}；"
            f"文件名需以 <步骤号>（如 {missing[0]} 或 S{missing[0].rsplit('-S', 1)[1]}）开头，或用 --skip 排除"
        )
    return records


def command_from_walkthrough(package: Path, args: Any) -> dict[str, Any]:
    from impl_package_runtime import engine

    repo = _repo_root(package)
    revision = _validate_commit(repo, args.rev)
    records = build_records(
        package, args.journey, args.run, revision, args.walker, args.environment,
        set(args.skip), getattr(args, "setup_artifact", None),
    )
    if not args.apply:
        return {"records": records, "count": len(records), "applyWith": "evidence from-walkthrough … --apply，或把本输出管道给 evidence add"}
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    return engine.command_evidence_add(package, payload, freeze_reason=getattr(args, "freeze_reason", None))
