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


def test_spec_accepts_lightweight_direction_but_returns_direction_changes() -> None:
    spec = read("skills/spec/SKILL.md")
    assert "当前已通过的 `decision.md`" in spec
    assert "Passed Decision Gate Record" in spec
    assert "同 session 已确认" in spec
    assert "不强制新建 Decision 文件" in spec
    assert "不重跑初始 Gate，但仍须核对方向适用" in spec
    assert "暂停受影响合同" in spec and "../decision/SKILL.md" in spec


def test_spec_template_has_current_design_scope_and_required_subordinate_contract() -> None:
    spec = read("skills/spec/assets/templates/spec.md")
    detail = read("skills/spec/assets/templates/contract-design.md")

    assert "## Spec 设计范围" in spec
    assert all(
        surface in spec
        for surface in (
            "API operations",
            "Persistence models",
            "Cross-module seams",
            "Public read models",
        )
    )
    assert "Spec Revision：S<n>" not in detail
    assert "没有独立 Status、revision、approval 或 Gate" in detail
    assert "状态（Status）：" not in detail
    assert "Disposition: detailed | not-required" in detail
    assert "not-required" in spec
    assert "Reason:" in detail
    assert all(section in spec for section in ("### Journeys", "### Rule Matrix", "### Required Suites"))
    assert "Ticket 的 Coverage 认领 step 与套件" in spec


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


def test_contract_design_is_subordinate_to_one_spec_lifecycle() -> None:
    lifecycle = read("skills/req-align/references/package-lifecycle.md")
    composition = read("references/impl-package-composition-contract.md")

    for text in (lifecycle, composition):
        assert "contract-design.md" in text
        assert "没有独立 alias、revision、状态" in text
        assert "Disposition: detailed" in text
        assert "Disposition: not-required" in text


def test_touched_spec_requires_contract_design_but_untouched_legacy_is_not_migrated() -> None:
    lifecycle = read("skills/req-align/references/package-lifecycle.md")
    spec = read("skills/spec/SKILL.md")

    for text in (lifecycle, spec):
        assert "未触及的既有 Spec" in text
    assert "本次创建或修订 Spec 时补齐从属文件" in spec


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
