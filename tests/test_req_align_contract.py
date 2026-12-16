from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin-marketplace/plugins/impl-package"
SPEC = PLUGIN / "skills/spec"


def read(relative: str) -> str:
    return (PLUGIN / relative).read_text(encoding="utf-8")


def test_req_align_routes_to_independent_decision_and_spec_entries() -> None:
    router = read("skills/req-align/SKILL.md")
    for route in ("no-contract fast path", "full", "decision-only", "spec-only", "follow-up"):
        assert route in router
    for name in ("decision", "spec"):
        assert f"../{name}/SKILL.md" in router
        entry = read(f"skills/{name}/SKILL.md")
        assert entry.startswith(f"---\nname: {name}\n")
        assert "../req-align/references/package-lifecycle.md" in entry
        assert "独立调用" in entry
    assert "两个 Gate 均通过且 lifecycle registration 有效时" in router
    assert "/impl-package:impl-planning" in router


def test_spec_gate_and_planning_backstop_enforce_contract_completion() -> None:
    gate = read("skills/spec/references/spec-gate.md")
    planning = read("skills/impl-planning/SKILL.md")

    assert "Spec Design Preflight" in gate
    assert "两个独立实施者" in gate
    assert "正式阶段迁移以该 bundle 记录为依据" in gate
    assert all(
        dimension in planning
        for dimension in (
            "可观察行为",
            "data identity",
            "permission",
            "concurrency",
            "recovery",
            "public shape",
        )
    )
    assert "不得创建或更新 Plan/state" in planning
    assert "不得在 Plan 中补第二套 DTO/schema" in planning


def test_scenario_risk_and_variant_links_resolve() -> None:
    import re

    files = [
        PLUGIN / "references/scenario-risk-patterns.md",
        SPEC / "references/acceptance-contract.md",
        SPEC / "SKILL.md",
        PLUGIN / "skills/review-code-by-spec/SKILL.md",
        ROOT / "skills/learn-lessons/SKILL.md",
        ROOT / "skills/run-acceptance/SKILL.md",
        ROOT / "skills/run-acceptance/references/controller.md",
        ROOT / "skills/run-acceptance/references/verifier.md",
    ]
    link = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
    for path in files:
        targets = [t for t in link.findall(path.read_text(encoding="utf-8")) if "://" not in t]
        for target in targets:
            assert (path.parent / target).exists(), f"{path.relative_to(ROOT)} -> {target}"
    assert "scenario-risk-patterns.md" in (SPEC / "references/acceptance-contract.md").read_text(encoding="utf-8")
