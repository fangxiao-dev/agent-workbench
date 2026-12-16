from __future__ import annotations

import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
IMPL = ROOT / "plugin-marketplace/plugins/impl-package"


def files_under(root: Path):
    for current, directories, files in os.walk(root):
        directories[:] = [name for name in directories if name != "__pycache__" and "workspace" not in name]
        for name in files:
            yield Path(current) / name


def state_runtime_files(root: Path):
    entrypoint = root / "scripts" / "impl_package_state.py"
    if entrypoint.is_file():
        yield entrypoint
    yield from files_under(root / "scripts" / "impl_package_runtime")


def test_stage_evals_are_valid_and_nonempty() -> None:
    paths = [
        IMPL / "skills/req-align/evals/evals.json",
        IMPL / "skills/impl-planning/evals/evals.json",
        IMPL / "skills/dev-with-track/evals/evals.json",
    ]
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["skill_name"]
        assert payload["evals"]


def test_impl_planning_evals_cover_v36_journey_failure_cases() -> None:
    path = IMPL / "skills/impl-planning/evals/evals.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    by_id = {case.get("id"): case for case in payload["evals"] if case.get("id") in {10, 11, 12}}
    assert set(by_id) == {10, 11, 12}
    combined = "\n".join(json.dumps(case, ensure_ascii=False) for case in by_id.values())
    for marker in ("局部 evidence", "harness", "Journey steps 和 suites 不能同时为 none"):
        assert marker in combined


def test_active_package_files_have_no_retired_state_mechanisms() -> None:
    retired_state = (
        "revision-bindings.json",
        "runtime-state.json",
        "contractVersion",
        "contentSha256",
    )
    for path in files_under(IMPL):
        if path.suffix.lower() not in {".md", ".py", ".json"}:
            continue
        text = path.read_text(encoding="utf-8")
        for token in retired_state:
            assert token not in text, f"{path.relative_to(ROOT)} contains {token}"

    engine = chr(10).join(path.read_text(encoding="utf-8") for path in sorted((IMPL / "scripts/impl_package_runtime").glob("*.py")))
    # 3.6 uses Git blob ids only for contract files, through one helper.
    blob_helper = engine.split("def _working_tree_blob", 1)[1].split(chr(10) + "def ", 1)[0]
    assert engine.count('_run_git(repo, "hash-object"') == 1
    assert blob_helper.count('"hash-object"') == 1

    # These tokens guarded the old state engine's wildcard package discovery.
    # Profile installation is a separate surface and may enumerate its own inputs.
    retired_state_discovery = (
        ".rglob(",
        "fnmatch",
    )
    for path in state_runtime_files(IMPL):
        if path.suffix.lower() not in {".md", ".py", ".json"}:
            continue
        text = path.read_text(encoding="utf-8")
        for token in retired_state_discovery:
            assert token not in text, f"{path.relative_to(ROOT)} contains {token}"


def test_deleted_audit_artifacts_stay_deleted() -> None:
    for relative in (
        "scripts/impl_package_apply.py",
        "assets/impl-package-state-config.json",
        "assets/templates/revision-bindings.json",
        "assets/templates/runtime-state.json",
    ):
        assert not (IMPL / relative).exists()
