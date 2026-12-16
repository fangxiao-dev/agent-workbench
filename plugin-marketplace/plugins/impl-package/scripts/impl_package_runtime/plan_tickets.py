"""3.7 plan/Ticket helpers: contract baseline, arrival paths and amendment findings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import package_model
from .state_core import (
    StateError,
    _read,
    _repo_relative,
    _run_git,
    _run_git_result,
)


def _package_relative(package: Path, path: Path) -> str:
    return path.resolve().relative_to(package.resolve()).as_posix()


def _validate_first_visible_step(plan: dict[str, Any], model: package_model.PackageModel) -> None:
    first = plan["harness"]["firstVisibleStep"]
    step = model.acceptance["steps"].get(first["step"])
    if step is None or step["entryType"] not in {"page", "file"}:
        raise StateError(
            f"First visible step {first['step']} 必须存在于 acceptance.yaml 且入口类型为 page 或 file"
        )
    if first["ticketId"] not in model.tickets_by_id:
        raise StateError(f"First visible step Ticket {first['ticketId']} 不存在")


def _plan_info(package: Path, repo: Path, plan_value: str) -> dict[str, Any]:
    plan_rel = _repo_relative(repo, plan_value, "plan", must_exist=False)
    plan_path = repo / plan_rel.split("#", 1)[0]
    if not plan_path.exists():
        raise StateError(
            f"plan does not exist: {plan_rel}；--plan 必须是相对仓库根的路径，"
            f"例如 {_package_relative(repo, package)}/<attempt>.patch-plan.yaml"
        )
    try:
        plan_path.resolve().relative_to(package.resolve())
    except ValueError as exc:
        raise StateError("current plan must be inside the package") from exc
    model = package_model.check_spec(package)
    loaded = model.plan.get("path")
    if loaded != plan_rel.split("#", 1)[0]:
        raise StateError(f"--plan {plan_rel} does not match the loaded plan {loaded}")
    return {
        "path": loaded,
        "attempt": model.plan["attemptId"],
        "predecessors": model.plan.get("predecessors", []),
        "releaseOrder": model.plan.get("releaseOrder"),
        "harness": model.plan["harness"],
        "model": model,
    }


def _ticket_documents(package: Path, attempt: str, errors: list[str] | None = None) -> list[dict[str, Any]]:
    """Load tickets/*.yaml belonging to one Attempt (used by archive-attempt)."""
    directory = package / "tickets"
    if not directory.is_dir():
        raise StateError("tickets/ is missing")
    result: list[dict[str, Any]] = []
    for child in sorted(directory.iterdir(), key=lambda item: item.name):
        if not child.is_file() or child.suffix.lower() != ".yaml":
            continue
        label = f"tickets/{child.name}"
        try:
            text = _read(child)
            raw, lines = package_model._parse_yaml(text, label)
            if raw.get("attemptId") != attempt:
                continue
            messages = package_model._schema_messages(raw, "ticket.schema.json", label, lines)
            if messages:
                raise StateError("; ".join(messages))
        except StateError as exc:
            if errors is None:
                raise
            errors.append(f"{label}: {exc}")
            continue
        raw["path"] = child
        result.append(raw)
    if not result and not errors:
        raise StateError(f"no Ticket belongs to Attempt {attempt}")
    return result


def _ticket_dependencies(documents: list[dict[str, Any]]) -> dict[str, list[tuple[str, str]]]:
    identifiers = {row["id"] for row in documents}
    result: dict[str, list[tuple[str, str]]] = {}
    for row in documents:
        dependencies: list[tuple[str, str]] = []
        for dependency in row.get("blockingDependencies", []):
            kind, target = dependency["kind"], dependency["ticketId"]
            if target not in identifiers:
                raise StateError(f"Ticket {row['id']} has unknown dependency: {target}")
            dependencies.append((kind, target))
        result[row["id"]] = dependencies
    _reject_cycles({key: [item for _, item in value] for key, value in result.items()}, "Ticket dependency graph")
    return result


def _reject_cycles(graph: dict[str, list[str]], label: str) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            raise StateError(f"{label} contains a cycle at {node}")
        if node in visited:
            return
        visiting.add(node)
        for dependency in graph.get(node, []):
            visit(dependency)
        visiting.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)


def _git_grep_symbol(repo: Path, commit: str, symbol: str, paths: list[str], excluded: list[str]) -> list[str]:
    args = ["grep", "-I", "-F", "-l", "-e", symbol, commit, "--"]
    args.extend(paths or ["."])
    args.extend(f":!(exclude){path}" for path in excluded)
    code, stdout, stderr = _run_git_result(repo, *args)
    if code == 1:
        return []
    if code != 0:
        raise StateError(stderr.strip() or f"cannot search comparison commit {commit}")
    return [line for line in stdout.splitlines() if line.strip()]


def _arrival_path_absent_findings(package: Path, model: package_model.PackageModel) -> list[dict[str, Any]]:
    del package
    return [
        {"code": "ticket-arrival-path-absent", "ticket": ticket["id"], "path": ticket["path"]}
        for ticket in model.tickets
        if not ticket["arrivalPaths"]
    ]


def _arrival_findings(repo: Path, package: Path, model: package_model.PackageModel, comparison_commit: str) -> list[dict[str, Any]]:
    package_rel = package.resolve().relative_to(repo.resolve()).as_posix()
    excluded = [package_rel, f"{package_rel}/**", "**/*.md"]
    predecessors = [
        str(item).strip().replace("\\", "/") for item in model.plan.get("predecessors", [])
    ]
    findings: list[dict[str, Any]] = []
    for ticket in model.tickets:
        for route in ticket["arrivalPaths"]:
            for node in route["nodes"]:
                if node["kind"] != "EXISTS":
                    continue
                symbol = node["symbol"]
                if predecessors and _git_grep_symbol(repo, comparison_commit, symbol, predecessors, excluded):
                    continue
                if _git_grep_symbol(repo, comparison_commit, symbol, [], excluded):
                    continue
                findings.append({
                    "code": "arrival-exists-symbol-not-found",
                    "ticket": ticket["id"],
                    "path": ticket["path"],
                    "symbol": symbol,
                    "comparisonCommit": comparison_commit,
                    "hint": "EXISTS symbol is matched literally with git grep at the comparison commit outside the package and *.md; write the bare identifier",
                })
    return findings


def _working_tree_blobs(repo: Path, package: Path, relatives: list[str] | tuple[str, ...]) -> dict[str, str]:
    existing = [relative for relative in relatives if (package / relative).is_file()]
    if not existing:
        return {}
    package_rel = package.resolve().relative_to(repo.resolve()).as_posix()
    paths = [f"{package_rel}/{relative}" for relative in existing]
    hashes = _run_git(repo, "hash-object", "--", *paths).splitlines()
    if len(hashes) != len(paths):
        raise StateError("Git returned an unexpected number of working-tree blob IDs")
    return dict(zip(existing, hashes, strict=True))


def _contract_baseline(package: Path, repo: Path) -> dict[str, Any]:
    head = _run_git(repo, "rev-parse", "HEAD")
    files = _working_tree_blobs(repo, package, package_model.CONTRACT_FILES)
    for required in package_model.REQUIRED_BASELINE_FILES:
        if required not in files:
            raise StateError(f"contractBaseline requires {required}")
    return {"head": head, "files": files}


def _pending_amendments(amendments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """PENDING amendments that no later amendment supersedes; superseded ones no longer block the Gate."""
    superseded = {item for row in amendments for item in row.get("supersedes", [])}
    return [row for row in amendments if row["status"] == "PENDING" and row["id"] not in superseded]


def _contract_amendment_findings(package: Path, repo: Path, acceptance: dict[str, Any]) -> list[dict[str, Any]]:
    baseline = acceptance["contractBaseline"]["files"]
    amendments = acceptance["amendments"]
    findings = []
    current_blobs = _working_tree_blobs(repo, package, package_model.CONTRACT_FILES)
    for name in package_model.CONTRACT_FILES:
        current = current_blobs.get(name)
        if current == baseline.get(name):
            continue
        if any(row.get("affectedBlobs", {}).get(name) == current for row in amendments):
            continue
        findings.append({"code": "contract-amendment-unregistered", "path": name, "baseline": baseline.get(name), "current": current})
    return findings


def _post_gate_pending_findings(summary: dict[str, Any]) -> list[dict[str, Any]]:
    if not summary["_lifecycle"].frozen or summary["_lifecycle"].gate_verdict != "pass":
        return []
    return [{"code": "post-gate-amendment-pending", "id": row["id"]} for row in _pending_amendments(summary["_acceptance"]["amendments"])]
