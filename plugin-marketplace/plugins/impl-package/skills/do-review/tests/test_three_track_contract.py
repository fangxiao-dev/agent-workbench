from __future__ import annotations

import importlib.util
import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


DO_REVIEW_DIR = Path(__file__).resolve().parents[1]
ROOT = DO_REVIEW_DIR.parents[1]
REGISTRY_PATH = DO_REVIEW_DIR / "references" / "reviewer-registry.json"
SKILL_PATH = DO_REVIEW_DIR / "SKILL.md"
BRIEFS_PATH = DO_REVIEW_DIR / "references" / "subagent-briefs.md"
TEMPLATES_PATH = DO_REVIEW_DIR / "references" / "output-templates.md"
TOPOLOGY_PATH = DO_REVIEW_DIR / "references" / "review-topology.md"
RUBRIC_PATH = DO_REVIEW_DIR / "rubric.md"
SCRIPT_PATH = DO_REVIEW_DIR / "scripts" / "verify-reviewer-skills.py"


def load_preflight_module():
    spec = importlib.util.spec_from_file_location("verify_reviewer_skills", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def markdown_section(text: str, heading: str) -> str:
    match = re.search(rf"(?ms)^## {re.escape(heading)}\s*$\n(.*?)(?=^## |\Z)", text)
    if not match:
        raise AssertionError(f"missing Markdown section: {heading}")
    return match.group(1)


class ThreeTrackContractTests(unittest.TestCase):
    def test_registry_defines_lean_initial_default_and_full_terminal_tracks(self) -> None:
        registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(
            registry["default_tracks"],
            [
                {"label": "Track A", "skill": "review-code"},
                {"label": "Track C", "skill": "review-code-by-spec"},
            ],
        )
        self.assertEqual(
            registry["terminal_tracks"],
            [
                {"label": "Track A", "skill": "review-code"},
                {"label": "Track C", "skill": "review-code-by-spec"},
            ],
        )
        self.assertEqual(
            set(registry["reviewers"]),
            {"review-code", "review-code-by-spec", "safety-review", "review-architecture"},
        )
        for name, record in registry["reviewers"].items():
            self.assertEqual(record["canonical_skill_path"], f"skills/{name}/SKILL.md")
        self.assertNotIn("safety-review", [track["skill"] for track in registry["default_tracks"]])
        self.assertNotIn("safety-review", [track["skill"] for track in registry["terminal_tracks"]])

    def test_standards_review_is_owned_by_track_a_and_terminal_final_does_not_inherit_initial_selection(self) -> None:
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        self.assertIn("Track B admission", topology)
        self.assertNotIn("review-code-by-standards", topology)
        self.assertIn("Standards and maintainability review belongs to Track A", topology)
        self.assertFalse((ROOT / "skills" / "review-code-by-standards").exists())
        self.assertTrue((ROOT / "skills" / "review-code" / "references" / "strict-maintainability.md").is_file())

        safety = markdown_section(topology, "Safety admission")
        self.assertRegex(safety, r"(?s)`initial`.*default_tracks.*Track A/C")
        phases = markdown_section(topology, "Review phase")
        terminal = f"{safety}\n{phases}"
        self.assertRegex(
            terminal,
            r"(?s)`terminal-final`.*terminal_tracks.*Track A/C.*run the resolved applicable topology on its pinned `HEAD`.*Tracks B, C and Safety.*earlier `HEAD`.*PASS for that track.*delta from that PASS `HEAD` to this `HEAD`.*admission condition.*reuse that PASS and skip.*Track C's admission range.*Ticket's section-level contract references.*record which PASS `HEAD` is reused.*delta used for the admission decision.*deltaReviews.*contiguous PASS chain.*Restart the whole terminal-final or re-walk the Journey from step 1.*closeout principles live in dev-with-track Verify and Gate",
        )
        self.assertIn("independent of which tracks `initial`", safety)

        self.assertIn("terminal_tracks", phases)
        self.assertNotIn("reactivate every applicable selected track", phases)

    def test_reviewer_verifier_uses_registry_defaults_and_rejects_escaping_custom_path(self) -> None:
        module = load_preflight_module()
        registry = module.load_registry()
        self.assertEqual(
            module.registry_default_skill_names(registry),
            [track["skill"] for track in registry["default_tracks"]],
        )
        self.assertEqual(
            module.selected_registry_names(
                registry, None, ["custom-review=skills/custom-review/SKILL.md"]
            ),
            [],
        )
        with TemporaryDirectory() as temp_dir:
            outside_skill = Path(temp_dir) / "SKILL.md"
            outside_skill.write_text("---\nname: outside-review\n---\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "escapes plugin root"):
                module.verify_custom_skill(ROOT, f"outside-review={outside_skill}")

    def test_main_skill_is_a_compact_path_with_existing_conditional_references(self) -> None:
        skill = SKILL_PATH.read_text(encoding="utf-8")
        self.assertLessEqual(len(skill.splitlines()), 120)
        references = set(re.findall(r"\]\((references/[^)]+)\)", skill))
        self.assertEqual(
            references,
            {
                "references/reviewer-registry.json",
                "references/review-topology.md",
                "references/subagent-briefs.md",
                "references/output-templates.md",
                "references/report-mode.md",
            },
        )
        for reference in references:
            self.assertTrue((DO_REVIEW_DIR / reference).is_file())
        self.assertNotIn("review_scope_preflight.py", skill)
        # ReviewRun creation is a mechanism pointer (command details live in the
        # orchestrator / review_ledger.py), not inline text anymore.
        self.assertIn("review_ledger.py", skill)
        self.assertTrue((DO_REVIEW_DIR / "scripts" / "review_ledger.py").is_file())

    def test_leaf_brief_enforces_same_round_isolation_and_immutable_contract_reads(self) -> None:
        briefs = BRIEFS_PATH.read_text(encoding="utf-8")
        leaf = markdown_section(briefs, "Generic Leaf Reviewer Brief").lower()
        for prohibited in (
            "do not invoke do-review",
            "do not dispatch subagents",
            "do not re-evaluate reviewer topology or capacity",
            "other tracks in the current round",
        ):
            self.assertIn(prohibited, leaf)
        self.assertIn("git show <resolved-head>:<path>", leaf)
        self.assertIn("working tree", leaf)
        self.assertIn("do not recompute its hash", leaf)
        self.assertIn("parent-verified canonical context", leaf)
        self.assertIn("later round", leaf)

    def test_safety_topology_is_conditional_and_explicit_selection_stays_exact(self) -> None:
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        safety = markdown_section(topology, "Safety admission")
        for boundary in (
            "authentication",
            "authorization",
            "data integrity",
            "concurrency",
            "migration",
            "external side effects",
        ):
            self.assertIn(boundary, safety)
        self.assertRegex(safety, r"(?s)no explicit reviewer list.*append `safety-review`")
        self.assertRegex(safety, r"(?s)`initial`.*Track B admission")
        self.assertRegex(safety, r"(?s)`terminal-final`.*Track B admission")
        self.assertRegex(safety, r"(?s)explicit selections for full reviews.*exactly as stated")
        self.assertIn("omitted applicable Safety risk", safety)

    def test_finding_closure_is_incremental_but_terminal_final_rechecks_final_head(self) -> None:
        skill = SKILL_PATH.read_text(encoding="utf-8")
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        phases = markdown_section(topology, "Review phase")
        self.assertRegex(phases, r"(?s)`finding-closure`.*one independent `reviewer` leaf.*named findings")
        self.assertRegex(
            phases,
            r"(?s)`terminal-final`: resolve topology from `terminal_tracks`.*deltaReviews.*contiguous PASS chain",
        )
        self.assertIn("cannot stand in for the terminal-final review", phases)
        # Slim skill keeps the closure≠terminal judgment; host-specific worker
        # names ($grok-worker) moved to providers/presets.
        self.assertIn("Closure ≠ terminal", skill)
        self.assertIn(
            "沿用已 PASS 的轨不等于用 closure 顶替终审：closure 只核对点名 findings；沿用 PASS 的依据是该轨输入未变、结论继续成立。两者依据不同，不可互相替代。",
            skill,
        )
        self.assertIn("finding-closure", skill)
        self.assertIn("terminal-final", skill)
        self.assertNotIn("$grok-worker", skill)

    def test_finding_closure_uses_one_independent_reviewer_without_track_split(self) -> None:
        skill = SKILL_PATH.read_text(encoding="utf-8")
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        briefs = BRIEFS_PATH.read_text(encoding="utf-8")
        closure = markdown_section(topology, "Review phase")
        self.assertIn("one independent `reviewer` leaf", closure)
        self.assertIn("do not split the closure into code, spec, or Safety tracks", closure)
        self.assertIn("one independent reviewer for the whole named-finding set", briefs)
        # Slim skill keeps the single-reviewer closure judgment.
        self.assertIn("finding-closure", skill)
        self.assertIn("reviewer lifecycle", skill)
        self.assertIn("$dispatcher", skill)
        self.assertIn("named findings", skill)
        self.assertNotIn("$grok-worker", skill)
        self.assertNotIn("Uses Grok", skill)

    def test_accepted_track_c_finding_gets_one_scoped_source_recheck(self) -> None:
        skill = SKILL_PATH.read_text(encoding="utf-8")
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        briefs = BRIEFS_PATH.read_text(encoding="utf-8")
        templates = TEMPLATES_PATH.read_text(encoding="utf-8")

        # Slim skill keeps the Track C recheck judgment (wording compressed).
        self.assertIn("Track C source recheck", skill)
        self.assertIn("accepted", skill)
        self.assertIn("Spec fidelity", skill)
        self.assertIn("fresh independent reviewer", skill)
        self.assertRegex(skill, r"source recheck 不可用或 incomplete.*阻断 handoff")
        self.assertIn("不能再派第二次", skill)
        self.assertIn("本身不是 gap", skill)
        self.assertIn("Accepted Track C Source Recheck Brief", briefs)
        self.assertIn("do not inspect the implementation broadly", briefs.lower())
        self.assertIn("absence alone is not a gap", briefs)
        self.assertIn("Design-source recheck:", templates)
        self.assertNotIn("source recheck", markdown_section(topology, "Review phase").lower())

    def test_group_ownership_replaces_the_track_lifecycle(self) -> None:
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        skill = SKILL_PATH.read_text(encoding="utf-8")
        self.assertNotIn("Loop track lifecycle", topology)
        group = markdown_section(topology, "Review group continuation")
        for needle in ("plan-gap", "impl-drift", "triage fixed", "triage verify", "--root-cut", "Group complete", "at most 5 code rounds", "no total round cap across groups"):
            self.assertIn(needle, group)
        for retired in ("dormant", "probation", "consecutive clean", "two clean"):
            self.assertNotIn(retired, (group + skill + topology).lower())

    def test_topology_states_are_the_states_the_modules_derive(self) -> None:
        group = markdown_section(TOPOLOGY_PATH.read_text(encoding="utf-8"), "Review group continuation")
        scripts = DO_REVIEW_DIR / "scripts"
        state = (scripts / "review_state.py").read_text(encoding="utf-8")
        rules = (scripts / "review_rules.py").read_text(encoding="utf-8")
        for value in ("plan-open", "plan-pass", "code-open", "code-closed", "converged"):
            self.assertIn(f"`{value}`", group)
            self.assertIn(f'"{value}"', state)
        for value in ("open", "fixed", "verified", "downgraded"):
            self.assertIn(f"`{value}`", group)
            self.assertIn(f'"{value}"', rules)
        self.assertIn("capReached", group)
        self.assertIn("capReached", state)

    def test_skill_triggers_on_final_review_and_gates_fixes_on_a_closed_round(self) -> None:
        skill = SKILL_PATH.read_text(encoding="utf-8")
        description = skill.split("description:", 1)[1].split("\n", 1)[0]
        for needle in ("终审", "final review", "terminal-final", "多轮审阅", "派修复"):
            self.assertIn(needle, description)
        for needle in ("review_rounds.py open", "record", "close", "不得派修复", "Track A=<subagent_type>", "不另起流程", "不得把两条轨合并"):
            self.assertIn(needle, skill)
        briefs = (DO_REVIEW_DIR / "references" / "subagent-briefs.md").read_text(encoding="utf-8")
        self.assertIn("Caller-Assigned Leaf", briefs)

    def test_review_group_continuation_rules_apply_to_every_review(self) -> None:
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        skill = SKILL_PATH.read_text(encoding="utf-8")
        group = markdown_section(topology, "Review group continuation")
        for needle in ("at most 5 code rounds", "fresh group", "重新分析", "只核实关闭", "design-type", "control-type", "original implementer", "principal engineer", "rule → test table"):
            self.assertIn(needle, group)
        self.assertIn("Review group continuation", skill)

    def test_track_b_admission_rules_and_applicability_field_match_safety_style(self) -> None:
        topology = TOPOLOGY_PATH.read_text(encoding="utf-8")
        skill = SKILL_PATH.read_text(encoding="utf-8")
        templates = TEMPLATES_PATH.read_text(encoding="utf-8")
        admission = markdown_section(topology, "Track B admission")
        for surface in (
            "pages or routes",
            "external APIs or DTOs",
            "persistence models or schema",
            "cross-module seams or public read models",
            "orchestration layer or new modules and dependencies",
            "shared components used across entry points",
        ):
            self.assertIn(surface, admission)
        self.assertIn("triggers more readily than Safety", admission)
        self.assertIn("when uncertain, treat it as applicable", admission)
        self.assertIn("initial", admission)
        self.assertIn("terminal-final", admission)
        self.assertIn("ledger", admission)
        self.assertIn("terminal_summary", admission)
        self.assertIn("INCOMPLETE", admission)
        self.assertIn("**Track B admission**", skill)
        self.assertIn("terminal_summary", skill)
        self.assertIn('"architectureApplicable": false', templates)
        self.assertIn('"safetyApplicable": false', templates)

    def test_output_structure_preserves_per_track_fail_closed_and_terminal_coverage(self) -> None:
        templates = TEMPLATES_PATH.read_text(encoding="utf-8")
        report = templates.split("## Normal Review Report", 1)[1].split(
            "## Closure Verification Report", 1
        )[0]
        self.assertIn("## Track Verdicts", report)
        self.assertIn("| Track | Verdict | Coverage / note |", report)
        self.assertRegex(
            report,
            r"(?s)custom full-review selection.*selected Track label/skill pairs.*one verdict row per selected reviewer",
        )
        self.assertIn("| Audit record | retained internally |", report)
        self.assertNotIn("Canonical ledger artifact", report)
        self.assertIn("Independent closure reviewer", templates)
        self.assertIn("INCOMPLETE", templates)

    def test_rubric_records_atomic_review_run_without_stale_round_scope(self) -> None:
        rubric = RUBRIC_PATH.read_text(encoding="utf-8")
        self.assertIn("ReviewRun", rubric)
        self.assertIn("Git blob", rubric)
        self.assertNotIn("本轮只调整 Ownership 与拓扑", rubric)


if __name__ == "__main__":
    unittest.main()
