"""`evidence impact`: which supporting evidence a runtime change reaches, and a ready carry-forward batch for the rest.

Read-only. Reuses `runtime_changed_files` (the same notion of "runtime change" as carry-forward / Gate staleness).

Coverage sources (a Spec table cannot gain a column under the 3.6 Spec contract, so the Entry / step cells carry it):
- Suite: `covers: <path>[, <path>...]` inside the Entry cell, else the directory of each `--spec <file>` in the Entry command.
- Journey run: judged step by step. A step's coverage is `covers: <path>[, ...]` inside any of its cells, else path-like tokens in
  操作入口 / 观察表面 (substring match, so a route `/employees/new` matches `app/employees/new/page.tsx`).
  Gate only counts a run that walked every step, so any hit step → the whole run is rerun in a new run.
  No hit and all derivable → one `run:<id>` carry. No hit but some step underivable → derivable steps/run-setup carry by key
  (`key:journey:<run>:<step>`), the rest are listed under `undecided` for the controller to judge (never turns the
  whole Journey into "affected").
"""
from __future__ import annotations

import posixpath
import re
import shlex
from pathlib import Path
from typing import Any

from situation import evidence_revision_coverage, runtime_changed_files

from . import cmd_freeze
from .state_core import STATE_PATH, _load_json, _repo_root, _run_git, _validate_commit

_COVERS_RE = re.compile(r"covers:\s*(.+)$", re.I)
_SPEC_RE = re.compile(r"--spec[=\s]+[`'\"]?([^\s`'\"]+)")
_TOKEN_RE = re.compile(r"(?<![\w.])/?[\w.\-\[\]()@]+(?:/[\w.\-\[\]()@]+)+")
_MAX_FILES = 5


def _norm(path: str) -> str:
    return path.strip().strip("`'\"").replace("\\", "/").removeprefix("./").rstrip("/")


def _explicit_covers(text: str) -> list[str] | None:
    match = _COVERS_RE.search(text)
    if not match:
        return None
    return [p for p in (_norm(x) for x in re.split(r"[,\s]+", match.group(1))) if p]


def suite_cover_paths(entry: str) -> list[str] | None:
    """Prefix paths a suite covers; None when nothing can be derived (conservative: affected)."""
    explicit = _explicit_covers(entry)
    if explicit is not None:
        return explicit or None
    dirs = [posixpath.dirname(_norm(m)) for m in _SPEC_RE.findall(entry)]
    dirs = [d for d in dirs if d]
    return dirs or None


def step_cover_tokens(step: dict[str, Any]) -> list[str] | None:
    """Coverage tokens of one Journey step: explicit `covers:` in any cell first, else path/route tokens; None when nothing derives."""
    cells = [step["operationEntry"], step["observationSurface"], step.get("expected", ""), step.get("control", "")]
    explicit = [p for cell in cells for p in (_explicit_covers(cell) or [])]
    if explicit:
        return explicit
    found = [_norm(t) for cell in cells[:2] for t in _TOKEN_RE.findall(cell.replace("`", ""))]
    return found or None


def journey_cover_tokens(steps: list[dict[str, Any]]) -> list[str] | None:
    tokens: list[str] = []
    for step in steps:
        found = step_cover_tokens(step)
        if found is None:
            return None
        tokens.extend(found)
    return tokens


def _hits(files: list[str], tokens: list[str], *, prefix: bool) -> list[str]:
    if prefix:
        return [f for f in files if any(f == t or f.startswith(t + "/") for t in tokens)]
    return [f for f in files if any(t.lstrip("/") in f for t in tokens)]


def _summarize(files: list[str]) -> str:
    shown = ", ".join(files[:_MAX_FILES])
    return shown + (f" 等 {len(files)} 个" if len(files) > _MAX_FILES else "")


def evidence_impact(package: Path, to: str, judged_by: str | None = None) -> dict[str, Any]:
    from .validate_state import _validate_state

    state = _load_json(package / STATE_PATH)
    summary = _validate_state(package, state, projections=False)
    spec = summary["_journeySpec"]
    repo = _repo_root(package)
    target = _validate_commit(repo, _run_git(repo, "rev-parse", to) if to == "HEAD" else to)
    package_rel = package.resolve().relative_to(repo).as_posix()
    judged = judged_by or "<judged-by>"
    cache: dict[str, list[str] | None] = {}

    def changed(revision: str) -> list[str] | None:
        if revision not in cache:
            cache[revision] = runtime_changed_files(repo, package_rel, revision, target)
        return cache[revision]

    def stale_records(key: str) -> list[dict[str, Any]]:
        return [
            r for r in state["evidenceIndex"].get(key, [])
            if r.get("conclusion") == "supporting" and not r.get("invalidatedBy")
            and evidence_revision_coverage(r, target, repo=repo, package=package) is None
        ]

    def union_changed(records: list[dict[str, Any]]) -> list[str] | None:
        files: set[str] = set()
        for record in records:
            part = changed(record["revision"])
            if part is None:
                return None
            files.update(part)
        return sorted(files)

    rerun: list[dict[str, Any]] = []
    carry: list[dict[str, Any]] = []
    current = 0

    def classify(unit: dict[str, Any], files: list[str] | None, hit: list[str], covers: list[str] | None) -> None:
        unit["changedFiles"] = files if files is not None else []
        if files is None or covers is None or hit:
            unit["reason"] = (
                "无法判定改动文件" if files is None else "无法推导覆盖路径，保守视为受影响" if covers is None
                else f"改动触及覆盖路径：{_summarize(hit)}"
            )
            rerun.append(unit)
        else:
            unit["reason"] = f"改动 {len(files)} 个运行时文件，均不在覆盖路径 {', '.join(covers)} 内：{_summarize(files)}"
            carry.append(unit)

    for suite_id, suite in spec["suites"].items():
        key = f"suite:{suite_id}"
        records = stale_records(key)
        if not records:
            current += 1
            continue
        files = union_changed(records)
        covers = suite_cover_paths(suite["entry"])
        hit = _hits(files or [], covers or [], prefix=True)
        unit = {"kind": "suite", "id": suite_id, "key": key, "select": f"key:{key}",
                "command": re.sub(r"\s*#?\s*covers:.*$", "", suite["entry"], flags=re.I).strip(),
                "covers": covers or []}
        classify(unit, files, hit, covers)

    runs: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for key, records in state["evidenceIndex"].items():
        if key.startswith("journey:"):
            run_id = key.split(":", 2)[1]
        elif key.startswith("run-setup:"):
            run_id = key.split(":", 1)[1]
        else:
            continue
        for record in stale_records(key):
            runs.setdefault(run_id, []).append((key, record))
    seen_runs = {k.split(":", 2)[1] if k.startswith("journey:") else k.split(":", 1)[1]
                 for k in state["evidenceIndex"] if k.startswith(("journey:", "run-setup:"))}
    current += len(seen_runs - runs.keys())
    undecided: list[dict[str, Any]] = []
    steps_by_id = spec["steps"]
    for run_id, pairs in sorted(runs.items()):
        records = [r for _, r in pairs]
        journey_ids = sorted({r["journeyId"] for _, r in pairs if r.get("journeyId")}
                             | {r["journeyId"] for k, rs in state["evidenceIndex"].items() if k.startswith(f"journey:{run_id}:") for r in rs})
        step_pairs = [(k, rs) for k, rs in pairs if k.startswith("journey:")]
        step_tokens = {k: (step_cover_tokens(steps_by_id[k.split(":", 2)[2]]) if k.split(":", 2)[2] in steps_by_id else None)
                       for k, _ in step_pairs}
        files = union_changed(records)
        all_tokens = [t for v in step_tokens.values() if v for t in v]
        verdicts: dict[str, tuple[str, list[str] | None, list[str]]] = {}  # key -> (clean|hit|undecided, files, hits)
        for key, _rs in sorted(step_pairs):
            step_files = union_changed([r for k, r in pairs if k == key])
            tokens = step_tokens[key]
            if step_files is None or tokens is None:
                verdicts[key] = ("undecided", step_files, [])
                continue
            hit = _hits(step_files, tokens, prefix=False)
            verdicts[key] = ("hit" if hit else "clean", step_files, hit)
        # run-setup 随步骤一起判：它自己的改动文件对步骤覆盖路径的命中同样算命中
        setup_pairs = [(k, rs) for k, rs in pairs if k.startswith("run-setup:")]
        for key, _rs in setup_pairs:
            setup_files = union_changed([r for k, r in pairs if k == key])
            if setup_files is None or not all_tokens:
                verdicts[key] = ("undecided", setup_files, [])
            else:
                hit = _hits(setup_files, all_tokens, prefix=False)
                verdicts[key] = ("hit" if hit else "clean", setup_files, hit)
        kinds = {v[0] for v in verdicts.values()}
        # Gate 只认同一 run 走通全部步骤：任一步命中就必须新开 run 整条重走，不做步骤级补跑
        if not verdicts or "hit" in kinds or kinds == {"clean"}:
            unit = {"kind": "run", "id": run_id, "key": f"run:{run_id}", "select": f"run:{run_id}",
                    "journeys": journey_ids, "covers": all_tokens,
                    "command": f"新开 run 重走 Journey {', '.join(journey_ids)} 并 evidence add（见 evidence add --help）"}
            classify(unit, files, _hits(files or [], all_tokens, prefix=False), all_tokens or None)
            continue
        # 无命中但有推不出覆盖的步骤：可判定的步骤先沿用，其余逐步交主控判（判可沿用后追加 --select key:<key>）
        for key, (kind, step_files, hit) in verdicts.items():
            if kind == "undecided":
                step_id = key.split(":", 2)[2] if key.startswith("journey:") else None
                undecided.append({
                    "kind": "step" if step_id else "run-setup", "id": step_id or run_id, "key": key, "run": run_id,
                    "operationEntry": steps_by_id.get(step_id, {}).get("operationEntry", "") if step_id else "",
                    "reason": "无法判定改动文件" if step_files is None
                    else "无法推导覆盖路径（在该步单元格写 covers: <路径> 可自动判定）",
                    "changedFiles": step_files or [],
                })
                continue
            unit = {"kind": "step" if key.startswith("journey:") else "run-setup", "id": key.split(":")[-1], "key": key,
                    "select": f"key:{key}", "run": run_id, "covers": all_tokens, "command": ""}
            classify(unit, step_files, hit, all_tokens or None)

    package_arg = shlex.quote(package_rel)
    carry_command = None
    if carry:
        parts = [f"impl_package_state.py --package {package_arg} evidence carry-forward --to {target} --judged-by {shlex.quote(judged)}"]
        for unit in carry:
            parts.append(f"--select {shlex.quote(unit['select'])} --reason {shlex.quote(unit['reason'])}")
        drift = cmd_freeze.freeze_drift(package)
        if drift and drift["files"]:  # 冻结后沿用同样需要理由
            parts.append("--freeze-reason <原因>")
        carry_command = " ".join(parts)
    return {"to": target, "rerun": rerun, "carry": carry, "undecided": undecided, "carryCommand": carry_command, "current": current}


def render_impact(result: dict[str, Any]) -> str:
    lines = [f"evidence impact → {result['to'][:12]}（已有效 {result['current']} 项）"]
    lines.append(f"\n需重跑 ({len(result['rerun'])}):")
    lines += [f"  - {u['key']}：{u['reason']}\n      重跑：{u['command']}" for u in result["rerun"]] or ["  无"]
    lines.append(f"\n可沿用 ({len(result['carry'])}):")
    lines += [f"  - {u['key']}：{u['reason']}" for u in result["carry"]] or ["  无"]
    undecided = result.get("undecided") or []
    if undecided:
        lines.append(f"\n需主控逐步判 ({len(undecided)})：以下步骤推不出覆盖路径，请按改动文件逐步判断（可沿用的并入沿用命令，受影响的重走该步）")
        lines += [f"  - {u['key']}（{u['operationEntry']}）：{u['reason']}" for u in undecided]
    if result["carryCommand"]:
        lines.append(f"\n沿用命令：\n  {result['carryCommand']}")
    return "\n".join(lines)
