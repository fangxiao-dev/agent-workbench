#!/usr/bin/env python3
"""Collect explicit Stable Docs sources without deciding their disposition."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from contract_preflight import package_paths, run_preflight
from gate_recognition import GATE_VERDICTS, STATE_REL, TERMINAL_GATE_VERDICTS, resolve_gate, state_gate
from make_item_id import make_item_id
from stable_docs_config import (
    ConfigError,
    discover_pending_paths,
    find_done_match,
    load_done_records,
    load_repository_config,
    resolve_project_path,
    resolve_target_branch,
)


class CollectorError(RuntimeError):
    pass


ITEM_ID_RE = re.compile(r"(?P<source>[A-Za-z0-9][A-Za-z0-9._/-]*)::(?P<delta>[^\s`*]+)")
STRIKE_RE = re.compile(r"~~.*?~~")


def _git_root(value: Path | str) -> Path:
    root = Path(value).resolve()
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True, check=False)
    if result.returncode or Path(result.stdout.strip()).resolve() != root:
        raise CollectorError("project root must be the Git top level")
    return root


def _git(project: Path, *args: str, ok: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(["git", *args], cwd=project, capture_output=True, text=True, check=False)
    if ok and result.returncode:
        raise CollectorError(result.stderr.strip() or result.stdout.strip() or "git command failed")
    return result


def _worktree_context(project: Path) -> dict[str, Any]:
    branch = _git(project, "symbolic-ref", "--quiet", "--short", "HEAD", ok=False)
    return {
        "path": str(project),
        "branch": branch.stdout.strip() if branch.returncode == 0 else None,
        "head": _git(project, "rev-parse", "HEAD").stdout.strip(),
        "dirty": bool(_git(project, "status", "--porcelain").stdout.strip()),
    }


def _git_path_set(project: Path, *args: str) -> set[str]:
    result = subprocess.run(["git", *args], cwd=project, capture_output=True, check=False)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise CollectorError(detail or "cannot list changed paths")
    return {
        path.decode("utf-8", errors="surrogateescape")
        for path in result.stdout.split(b"\0")
        if path
    }


def _target_gate_matches(project: Path, package_path: str, target_commit: str, comparison_commit: str) -> bool:
    result = subprocess.run(
        ["git", "show", f"{target_commit}:{package_path}/{STATE_REL}"],
        cwd=project,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        return False
    try:
        gate = state_gate(json.loads(result.stdout.decode("utf-8-sig", errors="replace")))
    except json.JSONDecodeError:
        return False
    if gate is None or gate.get("verdict") not in GATE_VERDICTS:
        return False
    recorded_ref = gate.get("comparisonCommit")
    if not isinstance(recorded_ref, str):
        return False
    recorded = _git(project, "rev-parse", "--verify", f"{recorded_ref}^{{commit}}", ok=False)
    return recorded.returncode == 0 and recorded.stdout.strip() == comparison_commit


def _target_reachability(project: Path, package_path: str, commit: str | None, target_commit: str) -> str | None:
    if commit is None:
        return None
    ancestor = _git(project, "merge-base", "--is-ancestor", commit, target_commit, ok=False)
    if ancestor.returncode == 0:
        return "ancestor"
    if ancestor.returncode != 1:
        raise CollectorError(ancestor.stderr.strip() or "cannot evaluate target branch reachability")
    if not _target_gate_matches(project, package_path, target_commit, commit):
        return None

    base = _git(project, "merge-base", target_commit, commit, ok=False)
    if base.returncode == 1:
        return None
    if base.returncode:
        raise CollectorError(base.stderr.strip() or "cannot find target/comparison merge base")
    merge_base = base.stdout.strip()
    if not merge_base:
        return None

    # shortcut: path-level evidence, since post-Gate fixes make content differ; compare patches if a false "squash" ever shows up.
    comparison_paths = _git_path_set(project, "diff", "--no-renames", "--name-only", "-z", merge_base, commit, "--")
    candidates = _git(project, "log", "--first-parent", "--diff-merges=first-parent", "--reverse", "--format=%H", f"-S{commit}", target_commit, "--", f"{package_path}/{STATE_REL}").stdout.splitlines()
    landing = next((candidate for candidate in candidates if _target_gate_matches(project, package_path, candidate, commit)), None)
    if landing is None:
        return None
    target_paths = _git_path_set(project, "diff-tree", "--root", "--first-parent", "--no-commit-id", "-r", "--no-renames", "--name-only", "-z", landing, "--")
    package_prefix = package_path.rstrip("/") + "/"
    comparison_outside_package = {
        path for path in comparison_paths
        if path != package_path and not path.startswith(package_prefix)
    }
    return "squash" if comparison_outside_package <= target_paths else None


def durable_deltas_from_gate(gate: dict[str, Any] | None) -> dict[str, Any]:
    """Read structured durable deltas from the state Gate record; flag unreadable entries."""
    if not isinstance(gate, dict):
        return {"status": "missing", "deltas": [], "unreadableLines": [], "reason": "state Gate record is absent"}
    entries = gate.get("durableDeltas")
    if not isinstance(entries, list):
        return {
            "status": "empty",
            "deltas": [],
            "unreadableLines": [],
            "reason": "Gate durableDeltas is not a list",
        }
    deltas: list[dict[str, str]] = []
    unreadable_lines: list[str] = []
    for item in entries:
        delta_id = item.get("deltaId") if isinstance(item, dict) else None
        statement = item.get("statement") if isinstance(item, dict) else None
        if (
            isinstance(delta_id, str)
            and isinstance(statement, str)
            and delta_id.strip()
            and not any(character.isspace() for character in delta_id.strip())
            and statement.strip()
        ):
            deltas.append({"deltaId": delta_id.strip(), "statement": statement.strip()})
        else:
            unreadable_lines.append(json.dumps(item, ensure_ascii=False, sort_keys=True))
    if deltas:
        return {"status": "ok", "deltas": deltas, "unreadableLines": unreadable_lines, "reason": None}
    if unreadable_lines:
        return {
            "status": "empty",
            "deltas": [],
            "unreadableLines": unreadable_lines,
            "reason": "Gate durableDeltas has no readable delta entries",
        }
    no_reason = gate.get("noDurableDeltaReason")
    if isinstance(no_reason, str) and no_reason.strip():
        return {"status": "none", "deltas": [], "unreadableLines": [], "reason": "Gate Durable Deltas is none"}
    return {
        "status": "empty",
        "deltas": [],
        "unreadableLines": [],
        "reason": "Gate records no durable deltas and no noDurableDeltaReason",
    }


def parse_pending_items(project: Path, pending: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract open pending-registry item IDs. Pending is optional and never suppresses gap-catching."""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in pending:
        if row["status"] != "ok":
            continue
        text = resolve_project_path(project, row["pendingPath"]).read_text(encoding="utf-8-sig")
        for line_no, raw in enumerate(text.splitlines(), start=1):
            if "~~" in raw and STRIKE_RE.sub("", raw).strip() == "":
                continue
            open_text = STRIKE_RE.sub("", raw)
            for match in ITEM_ID_RE.finditer(open_text):
                source = match.group("source").replace("\\", "/")
                delta_id = match.group("delta")
                try:
                    item_id = make_item_id(source, delta_id)
                except ValueError:
                    continue
                if item_id in seen:
                    continue
                seen.add(item_id)
                items.append({
                    "id": item_id,
                    "packagePath": source,
                    "deltaId": delta_id,
                    "pendingPath": row["pendingPath"],
                    "line": line_no,
                    "origin": "pending-registry",
                })
    return items


def _done_reason(match: dict[str, Any]) -> str:
    commit = match.get("comparisonCommit") or "unspecified-commit"
    disposition = match.get("disposition")
    base = f"matched records.done id={match.get('id')} comparisonCommit={commit}"
    if disposition:
        return f"{base} disposition={disposition}"
    return base


def collect_inventory(project_root: Path | str, config_path: Path | str | None = None) -> dict[str, Any]:
    invoked = _git_root(project_root)
    project = invoked
    config, metadata = load_repository_config(project, config_path)
    target_commit = resolve_target_branch(project, config["targetBranch"])
    preflight = run_preflight(project, config)
    pending = discover_pending_paths(project, config)
    pending_items = parse_pending_items(project, pending)
    done = load_done_records(project, config)

    packages: list[dict[str, Any]] = []
    inventory_items: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}

    def upsert_item(row: dict[str, Any]) -> None:
        existing = by_id.get(row["id"])
        if existing is None:
            by_id[row["id"]] = row
            inventory_items.append(row)
            return
        # Prefer pending-registry when both sources surface the same open item.
        if existing.get("origin") == "gap-catching" and row.get("origin") == "pending-registry":
            existing["origin"] = "pending-registry"
            existing["pendingPath"] = row.get("pendingPath")
            existing["line"] = row.get("line")
        if existing.get("status") == "candidate" and row.get("status") == "filtered-by-done":
            return
        if row.get("status") == "filtered-by-done" and existing.get("status") != "filtered-by-done":
            existing["status"] = "filtered-by-done"
            existing["doneFilterReason"] = row.get("doneFilterReason")

    package_index: dict[str, dict[str, Any]] = {}
    for package in package_paths(project, config):
        relative = package.relative_to(project).as_posix()
        gate = resolve_gate(package)
        terminal = gate["recognition"] == "current" and gate["verdict"] in TERMINAL_GATE_VERDICTS
        target_reachable_by = _target_reachability(project, relative, gate["comparisonCommit"], target_commit) if terminal else None
        target_reachable = target_reachable_by is not None if terminal and gate["comparisonCommit"] is not None else None
        durable = durable_deltas_from_gate(gate.get("gate"))
        package_row = {
            "packageId": package.name,
            "path": relative,
            "gateRecognition": gate["recognition"],
            "gateVerdict": gate["verdict"],
            "comparisonCommit": gate["comparisonCommit"],
            "targetReachable": target_reachable,
            "targetReachableBy": target_reachable_by,
            "durableDeltaStatus": durable["status"],
            "unreadableDeltaLines": durable["unreadableLines"],
            "durableDeltas": [],
            "pendingRegistered": False,
            "origin": None,
            "gapCatchingCandidate": False,
            "durableDeltaCandidate": False,
            "candidateItemIds": [],
            "doneFilteredItemIds": [],
            "reason": gate["reason"] or durable.get("reason"),
        }
        package_index[relative] = package_row
        packages.append(package_row)

        if not (terminal and target_reachable is True):
            continue
        for delta in durable["deltas"]:
            try:
                item_id = make_item_id(relative, delta["deltaId"])
            except ValueError:
                continue
            package_row["durableDeltas"].append({
                "deltaId": delta["deltaId"],
                "statement": delta["statement"],
                "itemId": item_id,
            })
            match = find_done_match(
                done,
                item_id=item_id,
                package_path=relative,
                delta_id=delta["deltaId"],
                comparison_commit=gate["comparisonCommit"],
            )
            if match is not None:
                reason = _done_reason(match)
                package_row["doneFilteredItemIds"].append(item_id)
                upsert_item({
                    "id": item_id,
                    "packageId": package.name,
                    "packagePath": relative,
                    "deltaId": delta["deltaId"],
                    "comparisonCommit": gate["comparisonCommit"],
                    "statement": delta["statement"],
                    "origin": "gap-catching",
                    "status": "filtered-by-done",
                    "doneFilterReason": reason,
                })
                continue
            package_row["candidateItemIds"].append(item_id)
            package_row["gapCatchingCandidate"] = True
            package_row["durableDeltaCandidate"] = True
            if package_row["origin"] is None:
                package_row["origin"] = "gap-catching"
            upsert_item({
                "id": item_id,
                "packageId": package.name,
                "packagePath": relative,
                "deltaId": delta["deltaId"],
                "comparisonCommit": gate["comparisonCommit"],
                "statement": delta["statement"],
                "origin": "gap-catching",
                "status": "candidate",
                "doneFilterReason": None,
            })

    for pending_item in pending_items:
        source = pending_item["packagePath"]
        package_row = package_index.get(source)
        package_id = package_row["packageId"] if package_row else Path(source).name
        comparison = package_row["comparisonCommit"] if package_row else None
        match = find_done_match(
            done,
            item_id=pending_item["id"],
            package_path=source,
            delta_id=pending_item["deltaId"],
            comparison_commit=comparison,
        )
        if package_row is not None:
            package_row["pendingRegistered"] = True
        if match is not None:
            reason = _done_reason(match)
            if package_row is not None and pending_item["id"] not in package_row["doneFilteredItemIds"]:
                package_row["doneFilteredItemIds"].append(pending_item["id"])
            upsert_item({
                "id": pending_item["id"],
                "packageId": package_id,
                "packagePath": source,
                "deltaId": pending_item["deltaId"],
                "comparisonCommit": comparison,
                "statement": None,
                "origin": "pending-registry",
                "pendingPath": pending_item["pendingPath"],
                "line": pending_item["line"],
                "status": "filtered-by-done",
                "doneFilterReason": reason,
            })
            continue
        if package_row is not None:
            if pending_item["id"] not in package_row["candidateItemIds"]:
                package_row["candidateItemIds"].append(pending_item["id"])
            package_row["durableDeltaCandidate"] = True
            if package_row["origin"] is None:
                package_row["origin"] = "pending-registry"
        upsert_item({
            "id": pending_item["id"],
            "packageId": package_id,
            "packagePath": source,
            "deltaId": pending_item["deltaId"],
            "comparisonCommit": comparison,
            "statement": None,
            "origin": "pending-registry",
            "pendingPath": pending_item["pendingPath"],
            "line": pending_item["line"],
            "status": "candidate",
            "doneFilterReason": None,
        })

    candidates = [row for row in inventory_items if row["status"] == "candidate"]
    done_filtered = [row for row in inventory_items if row["status"] == "filtered-by-done"]
    return {
        "project": {"targetBranch": config["targetBranch"], "targetBranchCommit": target_commit},
        "sourceWorktree": _worktree_context(project),
        "invokedWorktree": str(invoked),
        "config": metadata,
        "preflight": preflight,
        "pending": pending,
        "done": {
            "path": done["path"],
            "status": done["status"],
            "itemCount": done["itemCount"],
            "reason": done.get("reason"),
        },
        "ignored": config["ignore"],
        "packages": packages,
        "items": inventory_items,
        "packageCount": len(packages),
        "manualGateReviewCandidates": [row["packageId"] for row in packages if row["gateRecognition"] == "invalid"],
        "manualDurableDeltaReviewCandidates": [
            row["packageId"]
            for row in packages
            if row["gateRecognition"] == "current"
            and row["gateVerdict"] in TERMINAL_GATE_VERDICTS
            and (row["unreadableDeltaLines"] or row["durableDeltaStatus"] in {"empty", "missing"})
        ],
        "durableDeltaCandidates": [row["id"] for row in candidates],
        "pendingRegistryCandidates": [row["id"] for row in candidates if row["origin"] == "pending-registry"],
        "gapCatchingCandidates": [row["id"] for row in candidates if row["origin"] == "gap-catching"],
        "doneFilteredItems": [
            {"id": row["id"], "origin": row["origin"], "doneFilterReason": row["doneFilterReason"]}
            for row in done_filtered
        ],
        "targetUnreachablePackages": [row["packageId"] for row in packages if row["targetReachable"] is False],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        payload = collect_inventory(args.project_root, args.config)
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if args.output:
            project = Path(args.project_root).resolve()
            output = args.output if args.output.is_absolute() else project / args.output
            try:
                output.resolve().relative_to(project)
            except ValueError as error:
                raise CollectorError("output must be inside the repository") from error
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(text, encoding="utf-8", newline="\n")
        else:
            sys.stdout.write(text)
    except (CollectorError, ConfigError, OSError, json.JSONDecodeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
