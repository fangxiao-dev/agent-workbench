from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugin-marketplace/plugins/impl-package/scripts"
CLI = SCRIPTS / "impl_package_state.py"
FIXTURE = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign"
sys.path.insert(0, str(SCRIPTS))
from impl_package_runtime import package_model  # noqa: E402
from impl_package_runtime.state_core import StateError  # noqa: E402


def _read_yaml(path: Path) -> dict:
    data, _lines = package_model._parse_yaml(path.read_text(encoding="utf-8"), path.name)
    return data


def _write_yaml(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        if args and args[0] == "commit" and "nothing to commit" in (result.stdout + result.stderr):
            return result.stdout.strip()
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()


class PackageModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="pkg37-")
        self.root = Path(self._temp.name)
        self.pkg = self.root / FIXTURE.name
        shutil.copytree(FIXTURE, self.pkg)
        _git(self.root, "init")
        _git(self.root, "config", "user.email", "test@example.com")
        _git(self.root, "config", "user.name", "Package Model Test")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-m", "fixture")

    def tearDown(self) -> None:
        self._temp.cleanup()

    # -- helpers -----------------------------------------------------------
    def _yaml(self, relative: str) -> dict:
        return _read_yaml(self.pkg / relative)

    def _save(self, relative: str, data: dict) -> None:
        _write_yaml(self.pkg / relative, data)

    def _expect_error(self, needle: str | list[str], *, loader=package_model.load) -> str:
        with self.assertRaises(StateError) as ctx:
            loader(self.pkg)
        message = str(ctx.exception)
        needles = [needle] if isinstance(needle, str) else needle
        for item in needles:
            self.assertIn(item, message)
        return message

    def _expect_ok(self, *, loader=package_model.load):
        return loader(self.pkg)

    def _head(self) -> str:
        return _git(self.root, "rev-parse", "HEAD")

    def _blob(self, name: str) -> str:
        return _git(self.root, "hash-object", str(self.pkg / name))

    def _state(self) -> dict:
        repo_plan = f"{self.pkg.name}/plan.yaml"
        files = {
            name: self._blob(name)
            for name in ("spec.md", "package.yaml", "acceptance.yaml", "contract-design.yaml", "decision.md")
        }
        return {
            "formatVersion": "3.7",
            "attempt": {"id": "initial", "plan": repo_plan},
            "attemptHistory": [
                {
                    "id": "initial",
                    "plan": repo_plan,
                    "gate": None,
                    "executionRecord": "execution/initial/execution-record.jsonl",
                }
            ],
            "tickets": {"aci-01": {"state": "PENDING"}, "aci-02": {"state": "PENDING"}},
            "evidenceIndex": {},
            "activeCheckpoints": {},
            "acceptance": {
                "contractBaseline": {
                    "head": self._head(),
                    "files": files,
                },
                "amendments": [],
            },
        }

    def _write_state(self, state: dict) -> None:
        path = self.pkg / ".impl-package" / "state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _drop_contract_design_refs(self) -> None:
        relative = "tickets/01-dismissal-and-rows.yaml"
        ticket = self._yaml(relative)
        ticket["contractReferences"] = [
            reference for reference in ticket["contractReferences"]
            if reference["file"] != "contract-design.yaml"
        ]
        self._save(relative, ticket)

    def _evidence(self, kind: str, **fields) -> dict:
        record = {
            "kind": kind,
            "artifact": "artifacts/evidence.md",
            "revision": self._head(),
            "environment": "local-test",
            "conclusion": "supporting",
        }
        record.update(fields)
        return record

    # -- happy path / CLI --------------------------------------------------
    def test_fixture_loads_with_normalized_objects(self) -> None:
        model = package_model.load(self.pkg)
        self.assertEqual(model.package["packageId"], FIXTURE.name)
        self.assertEqual(model.package["schemaVersion"], "3.7")
        self.assertEqual(len(model.acceptance["journeys"]), 4)
        self.assertEqual(len(model.acceptance["steps"]), 14)
        self.assertEqual(len(model.acceptance["rules"]), 15)
        self.assertEqual(len(model.acceptance["suites"]), 6)
        self.assertEqual(model.acceptance["steps"]["J1-S1"]["journeyId"], "J1")
        self.assertEqual(model.acceptance["suitesById"]["S-dismiss-int"]["kind"], "safety")
        self.assertEqual(model.acceptance["rulesById"]["R15"]["source"], ["§7"])
        self.assertEqual(len(model.tickets), 2)
        self.assertIn("aci-01", model.tickets_by_id)
        self.assertEqual(model.tickets_by_id["aci-01"]["path"], "tickets/01-dismissal-and-rows.yaml")
        self.assertEqual(model.plan["attemptId"], "initial")
        self.assertEqual(model.plan["packagePath"], "plan.yaml")
        self.assertEqual(model.contract_design["apiOperations"][0]["id"], "ListActionItems")
        self.assertIsNone(model.state)
        self.assertEqual(model.dependencies, {"aci-01": [], "aci-02": []})
        self.assertEqual(model.spec["path"], "spec.md")

    def test_cli_check_spec_passes_on_fixture(self) -> None:
        result = subprocess.run(
            [sys.executable, str(CLI), "--package", str(self.pkg), "package", "check-spec", "--no-situation"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["journeys"], 4)
        self.assertEqual(payload["steps"], 14)
        self.assertEqual(payload["rules"], 15)
        self.assertEqual(payload["suites"], 6)

    def test_check_spec_acceptance_argument(self) -> None:
        alt = self.pkg / "alt-acceptance.yaml"
        shutil.copy2(self.pkg / "acceptance.yaml", alt)
        model = package_model.check_spec(
            self.pkg,
            spec=f"{self.pkg.name}/spec.md",
            acceptance=f"{self.pkg.name}/alt-acceptance.yaml",
        )
        self.assertEqual(model.spec["acceptancePath"], "alt-acceptance.yaml")

    def test_check_spec_ignores_invalid_state_and_state_plan(self) -> None:
        state_dir = self.pkg / ".impl-package"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text("{ not valid json", encoding="utf-8")
        model = package_model.check_spec(self.pkg)
        self.assertEqual(model.package["schemaVersion"], "3.7")
        self.assertIsNone(model.state)
        with self.assertRaises(StateError):
            package_model.load(self.pkg)

    def test_at_commit_reads_frozen_version(self) -> None:
        _git(self.root, "init")
        _git(self.root, "config", "user.email", "test@example.com")
        _git(self.root, "config", "user.name", "Package Model Test")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-m", "fixture")
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        ticket["coverage"]["journeySteps"].remove("J1-S1")
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        with self.assertRaises(StateError):
            package_model.load(self.pkg)
        frozen = package_model.load(self.pkg, at="HEAD")
        self.assertEqual(len(frozen.acceptance["steps"]), 14)
        self.assertTrue(
            any("J1-S1" in step for journey in frozen.acceptance["journeys"] for step in [s["id"] for s in journey["steps"]])
        )
        with self.assertRaises(StateError) as ctx:
            package_model.load(self.pkg, at="does-not-exist")
        self.assertIn("cannot resolve revision", str(ctx.exception))

    def test_at_commit_works_without_workspace_package_directory(self) -> None:
        _git(self.root, "init")
        _git(self.root, "config", "user.email", "test@example.com")
        _git(self.root, "config", "user.name", "Package Model Test")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-m", "fixture")
        shutil.rmtree(self.pkg)
        self.assertFalse(self.pkg.exists())
        frozen = package_model.load(self.pkg, at="HEAD")
        self.assertEqual(frozen.package["packageId"], self.pkg.name)
        specs = package_model.check_spec(self.pkg, at="HEAD")
        self.assertEqual(len(specs.acceptance["journeys"]), 4)

    # -- schema / parse locations -----------------------------------------
    def test_schema_error_has_file_line_and_json_path(self) -> None:
        text = (self.pkg / "package.yaml").read_text(encoding="utf-8")
        text = text.replace("route: initial", "route: bogus")
        (self.pkg / "package.yaml").write_text(text, encoding="utf-8")
        message = self._expect_error(["package.yaml:", "assessment.decision.route"])
        self.assertRegex(message, r"package\.yaml:\d+")

    def test_duplicate_yaml_key_and_empty_document_are_rejected(self) -> None:
        with (self.pkg / "package.yaml").open("a", encoding="utf-8") as stream:
            stream.write("slug: duplicate\n")
        self._expect_error(["package.yaml:", "duplicate key 'slug'"])
        (self.pkg / "package.yaml").write_text("", encoding="utf-8")
        self._expect_error(["package.yaml:", "YAML document is empty"])

    # -- cross-file: spec chapter coverage --------------------------------
    def test_unclassified_chapter_is_located(self) -> None:
        spec = self.pkg / "spec.md"
        spec.write_text(spec.read_text(encoding="utf-8") + "\n## 9. 未分类章节\n\n- text\n", encoding="utf-8")
        self._expect_error(["spec.md", "§9 (9. 未分类章节)", "未分类"])

    def test_parent_child_chapter_coverage_rules(self) -> None:
        spec = self.pkg / "spec.md"
        spec.write_text(
            spec.read_text(encoding="utf-8") + "\n## 9. 父节\n\n### 9.1 子节\n\n- text\n",
            encoding="utf-8",
        )
        self._expect_error(["spec.md", "§9.1 (9.1 子节)"])
        acceptance = self._yaml("acceptance.yaml")
        acceptance["rules"][0]["source"].append("§9.1")
        self._save("acceptance.yaml", acceptance)
        self._expect_ok()

    def test_unaccepted_section_removal_and_duplicates(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        acceptance["unacceptedSections"] = []
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["spec.md", "§8 (8. 合同一致性)", "未分类"])
        acceptance["unacceptedSections"] = ["§8", "§8"]
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "unacceptedSections[1]", "duplicate"])
        acceptance["unacceptedSections"] = ["§99"]
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "unacceptedSections[0]", "§99"])

    def test_section_seven_subtree_is_skipped_but_other_journeys_headings_are_not(self) -> None:
        spec = self.pkg / "spec.md"
        original = spec.read_text(encoding="utf-8")
        spec.write_text(
            original.replace(
                "## 7. 验收语义 / 验证证据\n",
                "## 7. 验收语义 / 验证证据\n\n### Journeys\n\n- 仅在 §7 子树内\n",
            ),
            encoding="utf-8",
        )
        self._expect_ok()
        # An unclassified heading named Journeys under §3 must be reported.
        spec.write_text(
            original.replace(
                "## 3. 行为 / 状态机 / 工作流\n",
                "## 3. 行为 / 状态机 / 工作流\n\n### Journeys\n\n- 未分类的行为标题\n",
            ),
            encoding="utf-8",
        )
        acceptance = self._yaml("acceptance.yaml")
        for rule in acceptance["rules"]:
            sources = [source for source in rule["source"] if source != "§3"]
            rule["source"] = sources or ["§1"]
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["spec.md", "§3 (3. 行为 / 状态机 / 工作流)", "“Journeys”", "未分类"])

    def test_spec_requires_retained_section_seven_heading(self) -> None:
        spec = self.pkg / "spec.md"
        text = spec.read_text(encoding="utf-8")
        text = text.replace("## 7. 验收语义 / 验证证据", "## 七. 验收占位")
        spec.write_text(text, encoding="utf-8")
        self._expect_error(["spec.md", "§7", "must retain the §7 heading"])

    def test_invalid_rule_source_reference_is_located(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        acceptance["rules"][0]["source"].append("§9.9")
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "rules[0].source[2]", "§9.9"])

    # -- cross-file: ticket claim / references -----------------------------
    def test_missing_step_claim_is_located(self) -> None:
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        ticket["coverage"]["journeySteps"].remove("J1-S1")
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        self._expect_error(["acceptance.yaml", "J1-S1", "no Ticket Coverage"])

    def test_missing_ticket_scope_suite_claim_is_located(self) -> None:
        ticket = self._yaml("tickets/02-done-page-entry-and-seed.yaml")
        ticket["coverage"]["suites"] = []
        self._save("tickets/02-done-page-entry-and-seed.yaml", ticket)
        self._expect_error(["acceptance.yaml", "S-web-cash", "no Ticket Coverage"])

    def test_unknown_step_suite_rule_references_are_located(self) -> None:
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        ticket["coverage"]["journeySteps"].append("J9-S9")
        ticket["coverage"]["suites"].append("S-unknown")
        ticket["coverage"]["rules"].append("R99")
        ticket["acceptanceCriteria"][0]["rules"].append("R99")
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        message = self._expect_error([
            "tickets/01-dismissal-and-rows.yaml",
            "coverage.journeySteps[12]",
            "J9-S9",
            "coverage.suites[4]",
            "S-unknown",
            "coverage.rules[13]",
            "R99",
            "acceptanceCriteria[0].rules[3]",
        ])
        self.assertIn("unknown acceptance rule: R99", message)

    def test_ticket_coverage_cannot_be_both_empty(self) -> None:
        ticket = self._yaml("tickets/02-done-page-entry-and-seed.yaml")
        ticket["coverage"]["journeySteps"] = []
        ticket["coverage"]["suites"] = []
        self._save("tickets/02-done-page-entry-and-seed.yaml", ticket)
        self._expect_error(["tickets/02-done-page-entry-and-seed.yaml", "coverage", "cannot both be empty"])

    def test_ticket_contract_references_entry_point_and_section(self) -> None:
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        ticket["contractReferences"][4]["entryPoint"] = "MissingOperation"
        ticket["contractReferences"][0]["section"] = "§99"
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        self._expect_error([
            "tickets/01-dismissal-and-rows.yaml",
            "contractReferences[4].entryPoint",
            "MissingOperation",
            "contractReferences[0].section",
            "§99",
        ])
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        ticket["contractReferences"][0]["entryPoint"] = "DismissActionItem"
        ticket["contractReferences"][4]["entryPoint"] = "DismissActionItem"
        ticket["contractReferences"][0]["section"] = "§3"
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        self._expect_error(["contractReferences[0].entryPoint", "must be omitted for file=spec.md"])

    def test_ticket_contract_reference_requires_section_and_entry_point(self) -> None:
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        del ticket["contractReferences"][0]["section"]
        del ticket["contractReferences"][4]["entryPoint"]
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        self._expect_error([
            "contractReferences[0].section",
            "file=spec.md requires a section reference",
            "contractReferences[4].entryPoint",
            "file=contract-design.yaml requires a non-empty entryPoint",
        ])

    def test_ticket_dependencies_unknown_and_cycle(self) -> None:
        first = self._yaml("tickets/01-dismissal-and-rows.yaml")
        second = self._yaml("tickets/02-done-page-entry-and-seed.yaml")
        second["blockingDependencies"] = [{"kind": "implementation", "ticketId": "missing"}]
        self._save("tickets/02-done-page-entry-and-seed.yaml", second)
        self._expect_error(["tickets/02-done-page-entry-and-seed.yaml", "blockingDependencies[0].ticketId", "missing"])
        second["blockingDependencies"] = [{"kind": "implementation", "ticketId": "aci-01"}]
        self._save("tickets/02-done-page-entry-and-seed.yaml", second)
        first["blockingDependencies"] = [{"kind": "release", "ticketId": "aci-02"}]
        self._save("tickets/01-dismissal-and-rows.yaml", first)
        self._expect_error(["blockingDependencies", "cycle"])

    # -- acceptance conditional rules --------------------------------------
    def test_playwright_requires_reason_and_steps(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        journey = acceptance["journeys"][0]
        journey["evidence"] = {"mode": "playwright", "playwrightReason": None, "playwrightSteps": []}
        self._save("acceptance.yaml", acceptance)
        self._expect_error([
            "acceptance.yaml",
            "journeys[0].evidence.playwrightReason",
            "journeys[0].evidence.playwrightSteps",
        ])
        journey["evidence"] = {
            "mode": "playwright",
            "playwrightReason": "测量 J1-S2 的响应时间",
            "playwrightSteps": ["J1-S2"],
        }
        self._save("acceptance.yaml", acceptance)
        self._expect_ok()
        journey["evidence"]["playwrightSteps"] = ["J1-S2", "J9-S9"]
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeys[0].evidence.playwrightSteps[1]", "J9-S9"])
        journey["evidence"]["playwrightSteps"] = ["J1-S2"]
        journey["evidence"]["playwrightReason"] = "测量响应时间"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["playwrightReason must name at least one step"])

    def test_step_ids_order_entry_type_and_control(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeys"][0]["steps"][1]["id"] = "J1-S9"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "journeys[0].steps[1].id", "J1-S2"])
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeys"][0]["steps"][0]["entryType"] = "record"
        acceptance["journeys"][0]["steps"][0]["control"] = None
        acceptance["journeys"][0]["steps"][0]["handoff"] = "待办 ID"
        self._save("acceptance.yaml", acceptance)
        self._expect_error([
            "journeys[0].steps[0].entryType",
            "不能是 record",
            "journeys[0].steps[0].handoff",
            "handoff 必须为 null",
        ])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeys"][0]["steps"][0]["control"] = None
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeys[0].steps[0].control", "page 步 J1-S1 必须填写非空 control"])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        step = acceptance["journeys"][0]["steps"][0]
        step["entryType"] = "file"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeys[0].steps[0].control", "control 必须为 null"])

    def test_duplicate_journey_step_rule_suite_ids(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        acceptance["rules"][1]["id"] = "R1"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "rules[1].id", "duplicate Rule ID 'R1'"])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        acceptance["suites"][4]["id"] = "S-web-todos"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "suites[4].id", "duplicate suite ID 'S-web-todos'"])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeys"][1]["steps"][0]["id"] = "J1-S1"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeys[1].steps[0].id", "duplicate Journey step ID", "J2-S1"])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeys"][1]["id"] = "J1"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeys[1].id", "duplicate Journey ID 'J1'"])

    def test_journey_variants_rules(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeyVariants"][2]["stepId"] = "J9-S9"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeyVariants[2].stepId", "J9-S9"])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeyVariants"][2]["variants"] = [
            {
                "actor": "a",
                "precondition": "p",
                "expected": "complete",
                "observable": "o",
                "mustVerify": True,
            }
        ]
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeyVariants[2]", "mutually exclusive"])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        del acceptance["journeyVariants"][2]["notApplicableReason"]
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeyVariants[2]", "either variants or notApplicableReason"])
        shutil.copy2(FIXTURE / "acceptance.yaml", self.pkg / "acceptance.yaml")
        acceptance = self._yaml("acceptance.yaml")
        acceptance["journeyVariants"][3]["stepId"] = "J1-S2"
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["journeyVariants[3].stepId", "duplicate journeyVariants"])

    def test_rule_changes_conditions(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        acceptance["ruleChanges"] = {"mode": "changes", "changes": []}
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "ruleChanges.changes", "non-empty"])
        acceptance["ruleChanges"] = {
            "mode": "none",
            "changes": [{"id": "RC-1", "action": "add", "collection": "x"}],
        }
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "ruleChanges.changes", "empty or omitted"])

    # -- contract-design / surfaces / §6 triggers --------------------------
    def test_surface_ids_must_be_unique_and_match_contract_design(self) -> None:
        package = self._yaml("package.yaml")
        package["assessment"]["surfaces"]["publicReadModels"].append(
            {"id": "ListActionItems", "summary": "duplicate"}
        )
        self._save("package.yaml", package)
        self._expect_error(["package.yaml", "assessment.surfaces.publicReadModels[3].id", "duplicated"])
        package = self._yaml("package.yaml")
        del package["assessment"]["surfaces"]["apiOperations"][0]
        self._save("package.yaml", package)
        self._expect_error(["contract-design.yaml", "missing surface ID 'ListActionItems'"])
        package = self._yaml("package.yaml")
        package["assessment"]["surfaces"]["apiOperations"].append(
            {"id": "ExtraOperation", "summary": "extra"}
        )
        self._save("package.yaml", package)
        self._expect_error(["contract-design.yaml", "missing surface ID 'ExtraOperation'"])
        contract = self._yaml("contract-design.yaml")
        contract["apiOperations"].append(dict(contract["apiOperations"][0], id="NotDeclared"))
        self._save("contract-design.yaml", contract)
        self._expect_error(["contract-design.yaml", "NotDeclared", "not declared in package.yaml"])

    def test_contract_design_existence_and_not_required(self) -> None:
        (self.pkg / "contract-design.yaml").unlink()
        self._expect_error(["contract-design.yaml", "file is required"])
        # Restore and mark not-required: file must be removed.
        shutil.copy2(FIXTURE / "contract-design.yaml", self.pkg / "contract-design.yaml")
        package = self._yaml("package.yaml")
        design = package["assessment"]["contractDesign"]
        design["disposition"] = "not-required"
        design["reason"] = "全部精确语义已在 spec.md 完整承担"
        design["specSections"] = ["§3"]
        self._save("package.yaml", package)
        self._expect_error(["contract-design.yaml", "must not exist"])
        (self.pkg / "contract-design.yaml").unlink()
        self._drop_contract_design_refs()
        self._expect_ok()

    def test_not_required_requires_reason_and_resolving_spec_sections(self) -> None:
        package = self._yaml("package.yaml")
        design = package["assessment"]["contractDesign"]
        design["disposition"] = "not-required"
        design["reason"] = None
        design["specSections"] = []
        self._save("package.yaml", package)
        (self.pkg / "contract-design.yaml").unlink()
        self._expect_error([
            "package.yaml",
            "assessment.contractDesign.reason",
            "assessment.contractDesign.specSections",
        ])
        design["reason"] = "全部精确语义在 spec.md"
        design["specSections"] = ["§99"]
        self._save("package.yaml", package)
        self._expect_error(["package.yaml", "assessment.contractDesign.specSections[0]", "§99"])

    def test_empty_surfaces_cannot_be_detailed(self) -> None:
        package = self._yaml("package.yaml")
        for category in ("apiOperations", "persistenceModels", "crossModuleSeams", "publicReadModels"):
            package["assessment"]["surfaces"][category] = []
        self._save("package.yaml", package)
        self._expect_error([
            "package.yaml",
            "assessment.contractDesign.disposition",
            "surfaces are all empty",
        ])

    def test_risk_signals_nonempty_rejects_admission(self) -> None:
        plan = self._yaml("plan.yaml")
        plan["bundleReview"]["mode"] = "admission"
        self._save("plan.yaml", plan)
        self._expect_error([
            "plan.yaml",
            "bundleReview.mode",
            "riskSignals 非空",
            "assessment.riskSignals",
            "full-review",
        ])
        package = self._yaml("package.yaml")
        package["assessment"]["riskSignals"] = []
        self._save("package.yaml", package)
        self._expect_ok()

    def test_decision_route_combinations_and_decision_md(self) -> None:
        package = self._yaml("package.yaml")
        package["assessment"]["decision"]["route"] = "no-contract"
        self._save("package.yaml", package)
        self._expect_error(["package.yaml", "assessment.decision.route", "no-contract"])
        package = self._yaml("package.yaml")
        decision = package["assessment"]["decision"]
        decision.update({
            "route": "spec-only",
            "directionChanged": True,
            "productPromiseDelta": "none",
            "viableDirections": [],
            "currentProductDefinition": "product-definition.md",
        })
        self._save("package.yaml", package)
        self._expect_error(["package.yaml", "assessment.decision.directionChanged", "spec-only"])
        # Full PRD condition without decision.md.
        decision.update({"directionChanged": False, "productPromiseDelta": "modify"})
        self._save("package.yaml", package)
        (self.pkg / "decision.md").unlink()
        self._expect_error(["package.yaml", "assessment.decision", "decision.md does not exist"])

    def test_lightweight_decision_requires_existing_product_definition(self) -> None:
        package = self._yaml("package.yaml")
        decision = package["assessment"]["decision"]
        decision.update({
            "route": "spec-only",
            "directionChanged": False,
            "productPromiseDelta": "none",
            "viableDirections": [{"id": "A", "summary": "唯一方向"}],
            "currentProductDefinition": None,
        })
        self._save("package.yaml", package)
        self._expect_error(["package.yaml", "assessment.decision.currentProductDefinition"])
        decision["currentProductDefinition"] = "missing/product.md"
        self._save("package.yaml", package)
        self._expect_error([
            "package.yaml",
            "assessment.decision.currentProductDefinition",
            "does not exist",
        ])
        (self.root / "product.md").write_text("# 产品定义\n", encoding="utf-8")
        decision["currentProductDefinition"] = "product.md"
        self._save("package.yaml", package)
        self._expect_ok()
        decision["currentProductDefinition"] = "#section"
        self._save("package.yaml", package)
        self._expect_ok()

    def test_safety_suite_triggers_and_rationale(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        for suite in acceptance["suites"]:
            if suite["id"] == "S-dismiss-int":
                suite["kind"] = "rule"
        self._save("acceptance.yaml", acceptance)
        self._expect_error([
            "acceptance.yaml",
            "suites",
            "permission-tenant-privacy",
            "idempotency-data-integrity",
            "kind=safety, scope=package",
            "S-dismiss-int",
        ][:5])
        # With no trigger and no package safety suite, rationale is required.
        package = self._yaml("package.yaml")
        package["assessment"]["riskSignals"] = []
        self._save("package.yaml", package)
        acceptance["safetyRationale"] = None
        self._save("acceptance.yaml", acceptance)
        self._expect_error(["acceptance.yaml", "safetyRationale"])
        acceptance["safetyRationale"] = "无包级 safety 风险：仅展示改动"
        self._save("acceptance.yaml", acceptance)
        self._expect_ok()

    def test_not_required_surface_allowed_with_reason_and_sections(self) -> None:
        package = self._yaml("package.yaml")
        design = package["assessment"]["contractDesign"]
        design["disposition"] = "not-required"
        design["reason"] = "精确语义全部在行为正文"
        design["specSections"] = ["§2", "§3"]
        self._save("package.yaml", package)
        (self.pkg / "contract-design.yaml").unlink()
        self._drop_contract_design_refs()
        self._expect_ok()

    def test_not_required_rejects_ticket_contract_design_reference(self) -> None:
        package = self._yaml("package.yaml")
        design = package["assessment"]["contractDesign"]
        design["disposition"] = "not-required"
        design["reason"] = "精确语义全部在行为正文"
        design["specSections"] = ["§2", "§3"]
        self._save("package.yaml", package)
        (self.pkg / "contract-design.yaml").unlink()
        self._expect_error([
            "tickets/01-dismissal-and-rows.yaml",
            "contractReferences[4].file",
            "contract-design.yaml 不存在",
            "disposition=not-required",
        ])
        self._drop_contract_design_refs()
        self._expect_ok()

    # -- plan / ticket conditions ------------------------------------------
    def test_plan_cross_references_and_conditions(self) -> None:
        plan = self._yaml("plan.yaml")
        plan["schedule"][0]["ticketId"] = "missing-ticket"
        plan["plannedVerification"][0]["evidenceOwners"] = ["missing-owner"]
        plan["harness"]["firstVisibleStep"]["ticketId"] = "missing-visible-ticket"
        plan["harness"]["firstVisibleStep"]["step"] = "J9-S9"
        plan["predecessors"] = ["does/not/exist"]
        self._save("plan.yaml", plan)
        self._expect_error([
            "plan.yaml",
            "schedule[0].ticketId",
            "missing-ticket",
            "plannedVerification[0].evidenceOwners[0]",
            "missing-owner",
            "harness.firstVisibleStep.ticketId",
            "missing-visible-ticket",
            "harness.firstVisibleStep.step",
            "J9-S9",
            "predecessors[0]",
            "existing repository-relative directory",
        ])

    def test_plan_first_visible_step_must_be_page_or_file(self) -> None:
        acceptance = self._yaml("acceptance.yaml")
        step = acceptance["journeys"][0]["steps"][1]
        step["entryType"] = "record"
        step["control"] = None
        self._save("acceptance.yaml", acceptance)
        plan = self._yaml("plan.yaml")
        plan["harness"]["firstVisibleStep"]["step"] = "J1-S2"
        self._save("plan.yaml", plan)
        self._expect_error([
            "plan.yaml",
            "harness.firstVisibleStep.step",
            "必须为 page 或 file",
        ])

    def test_plan_predecessors_self_and_duplicate(self) -> None:
        plan = self._yaml("plan.yaml")
        plan["predecessors"] = [self.pkg.name, self.pkg.name]
        self._save("plan.yaml", plan)
        self._expect_error(["plan.yaml", "predecessors[0]", "cannot declare itself"])

    def test_plan_bundle_review_owner_approval(self) -> None:
        plan = self._yaml("plan.yaml")
        plan["bundleReview"]["ownerApproval"]["status"] = "approved"
        plan["bundleReview"]["ownerApproval"]["statement"] = None
        self._save("plan.yaml", plan)
        self._expect_error([
            "plan.yaml",
            "bundleReview.ownerApproval.statement",
            "non-empty statement",
        ])

    def test_plan_harness_schema_constraints(self) -> None:
        plan = self._yaml("plan.yaml")
        plan["harness"]["isolation"] = "shared"
        plan["additionalGateCriteria"] = [""]
        self._save("plan.yaml", plan)
        self._expect_error([
            "plan.yaml",
            "harness.isolation",
            "additionalGateCriteria[0]",
        ])

    def test_ticket_batch_estimate_and_arrival_symbol(self) -> None:
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        ticket["batchEstimate"]["batches"] = 2
        ticket["batchEstimate"]["cutPoints"] = []
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        self._expect_error([
            "tickets/01-dismissal-and-rows.yaml",
            "batchEstimate.cutPoints",
            "batches > 1",
        ])
        ticket["batchEstimate"]["batches"] = 1
        ticket["arrivalPaths"][0]["nodes"][0]["symbol"] = "not a bare identifier"
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        self._expect_error([
            "tickets/01-dismissal-and-rows.yaml",
            "arrivalPaths[0].nodes[0].symbol",
        ])

    def test_ticket_acceptance_criteria_ids_and_arrival_reference(self) -> None:
        ticket = self._yaml("tickets/01-dismissal-and-rows.yaml")
        ticket["acceptanceCriteria"][1]["id"] = "AC-1"
        ticket["arrivalPaths"][0]["acceptanceCriterionId"] = "AC-99"
        self._save("tickets/01-dismissal-and-rows.yaml", ticket)
        self._expect_error([
            "tickets/01-dismissal-and-rows.yaml",
            "acceptanceCriteria[1].id",
            "duplicate acceptance criterion ID 'AC-1'",
            "arrivalPaths[0].acceptanceCriterionId",
            "AC-99",
        ])

    def test_non_current_attempt_ticket_is_ignored(self) -> None:
        ticket = self._yaml("tickets/02-done-page-entry-and-seed.yaml")
        ticket["attemptId"] = "p1"
        ticket["id"] = "aci-old"
        ticket["coverage"]["journeySteps"] = []
        ticket["coverage"]["suites"] = []
        self._save("tickets/02-done-page-entry-and-seed.yaml", ticket)
        # Only the ignored old-attempt file remains for J4 -> claim error from current tickets.
        self._expect_error(["acceptance.yaml", "J4-S1", "no Ticket Coverage"])

    # -- state -------------------------------------------------------------
    def test_validate_does_not_require_progress_projection(self) -> None:
        _git(self.root, "init")
        _git(self.root, "config", "user.email", "test@example.com")
        _git(self.root, "config", "user.name", "Package Model Test")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-m", "fixture")
        for ticket_path in (self.pkg / "tickets").glob("*.yaml"):
            ticket_path.write_text(
                ticket_path.read_text(encoding="utf-8").replace("publicationStatus: draft", "publicationStatus: approved"),
                encoding="utf-8",
            )
        self._write_state(self._state())
        self.assertFalse((self.pkg / "progress.md").exists())
        result = subprocess.run(
            [sys.executable, str(CLI), "--package", str(self.pkg), "package", "validate", "--no-situation"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["active"])
        self.assertEqual(payload["formatVersion"], "3.7")
        self.assertEqual(payload["attempt"], "initial")
        self.assertIn("findings", payload)
        self.assertNotIn("progress", result.stderr.lower())

    def test_state_loads_normalized_lifecycle_and_refs(self) -> None:
        artifacts = self.pkg / "artifacts"
        artifacts.mkdir()
        (artifacts / "evidence.md").write_text("fixture evidence\n", encoding="utf-8")
        (artifacts / "setup.txt").write_text("setup\n", encoding="utf-8")
        (artifacts / "J1-S1.png").write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        state = self._state()
        state["evidenceIndex"] = {
            "journey:run-1:J1-S1": [self._evidence(
                "journey-step",
                runId="run-1",
                journeyId="J1",
                stepId="J1-S1",
                actor="店长 A",
                entry="/workspace/todos",
                surface="page",
                artifact="artifacts/J1-S1.png",
                manualBy="walker",
            )],
            "run-setup:run-1": [self._evidence(
                "run-setup", runId="run-1", artifact="artifacts/setup.txt",
            )],
            "suite:S-dismiss-unit": [self._evidence(
                "suite",
                suiteId="S-dismiss-unit",
                environment="vitest 单元（无数据库）",
            )],
            "review:aci-01": [self._evidence(
                "review", ticket="aci-01", artifact="review-home:reports/r1.md",
            )],
            "release": [self._evidence("release")],
        }
        self._write_state(state)
        model = package_model.load(self.pkg)
        self.assertEqual(model.state["lifecycle"], "active")
        self.assertEqual(model.state["gateVerdict"], "open")
        self.assertEqual(model.state["attempt"]["plan"], f"{self.pkg.name}/plan.yaml")

    def test_state_evidence_missing_fields_rejected(self) -> None:
        state = self._state()
        state["evidenceIndex"] = {
            "suite:S-dismiss-unit": [{
                "kind": "suite",
                "suiteId": "S-dismiss-unit",
                "environment": "vitest 单元（无数据库）",
            }],
        }
        self._write_state(state)
        self._expect_error([
            ".impl-package/state.json",
            "evidenceIndex.suite:S-dismiss-unit[0]",
            "artifact",
            "revision",
            "conclusion",
        ])
        state = self._state()
        state["evidenceIndex"] = {
            "journey:run-1:J1-S1": [{
                **self._evidence("journey-step", stepId="J1-S1", journeyId="J1"),
            }],
        }
        self._write_state(state)
        self._expect_error([
            ".impl-package/state.json",
            "evidenceIndex.journey:run-1:J1-S1[0]",
            "runId",
            "actor",
            "entry",
            "surface",
        ])

    def test_state_evidence_missing_or_unknown_kind_rejected(self) -> None:
        state = self._state()
        state["evidenceIndex"] = {
            "suite:S-dismiss-unit": [
                self._evidence("mystery", suiteId="S-dismiss-unit"),
            ],
        }
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "kind"])
        record = self._evidence("suite", suiteId="S-dismiss-unit")
        del record["kind"]
        state["evidenceIndex"] = {"suite:S-dismiss-unit": [record]}
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "kind", "is a required property"])

    def test_state_evidence_key_mismatch_rejected(self) -> None:
        state = self._state()
        state["evidenceIndex"] = {
            "suite:wrong": [self._evidence(
                "suite",
                suiteId="S-dismiss-unit",
                environment="vitest 单元（无数据库）",
            )],
            "journey:run-9:J1-S1": [self._evidence(
                "journey-step",
                runId="run-1",
                journeyId="J1",
                stepId="J1-S1",
                actor="店长 A",
                entry="/workspace/todos",
                surface="page",
            )],
        }
        self._write_state(state)
        self._expect_error([
            ".impl-package/state.json",
            "evidenceKey mismatch",
            "suite:wrong",
            "suite:S-dismiss-unit",
            "journey:run-9:J1-S1",
            "journey:run-1:J1-S1",
        ])

    def test_state_schema_version_and_lifecycle_field_rejected(self) -> None:
        state = self._state()
        state["formatVersion"] = "3.6"
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "formatVersion"])
        state = self._state()
        state["attemptHistory"][0]["lifecycle"] = "active"
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "lifecycle"])

    def test_state_gate_requires_no_delta_reason_and_derives_frozen(self) -> None:
        state = self._state()
        state["attemptHistory"][0]["gate"] = {
            "verdict": "pass",
            "comparisonCommit": self._head(),
            "reason": "all evidence green",
            "environment": None,
            "evidence": [],
            "durableDeltas": [],
            "noDurableDeltaReason": None,
        }
        self._write_state(state)
        self._expect_error([
            ".impl-package/state.json",
            "attemptHistory[0].gate.noDurableDeltaReason",
        ])
        state["attemptHistory"][0]["gate"]["noDurableDeltaReason"] = "无长期行为增量"
        self._write_state(state)
        model = package_model.load(self.pkg)
        self.assertEqual(model.state["lifecycle"], "frozen")
        self.assertEqual(model.state["currentGate"]["verdict"], "pass")

    def test_state_evidence_references_are_checked(self) -> None:
        state = self._state()
        state["evidenceIndex"] = {
            "journey:run-1:J1-S1": [self._evidence(
                "journey-step",
                runId="run-1",
                stepId="J1-S1",
                journeyId="J1",
                actor="wrong",
                entry="/wrong",
                surface="file",
            )],
            "suite:S-missing": [self._evidence(
                "suite", suiteId="S-missing", environment="x",
            )],
            "review:nope": [self._evidence(
                "review", ticket="nope", artifact="review-home:reports/r.md",
            )],
        }
        self._write_state(state)
        self._expect_error([
            ".impl-package/state.json",
            "evidenceIndex.journey:run-1:J1-S1[0].actor",
            "evidenceIndex.journey:run-1:J1-S1[0].entry",
            "evidenceIndex.journey:run-1:J1-S1[0].surface",
            "evidenceIndex.suite:S-missing[0].suiteId",
            "evidenceIndex.review:nope[0].ticket",
        ])

    def test_state_ticket_keys_must_match_current_attempt(self) -> None:
        state = self._state()
        state["tickets"] = {"aci-01": {"state": "PENDING"}}
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "tickets.aci-02", "missing"])
        state = self._state()
        state["tickets"]["ghost"] = {"state": "PENDING"}
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "tickets.ghost", "does not exist"])

    def test_state_attempt_plan_and_attempt_id_cross_check(self) -> None:
        state = self._state()
        state["attempt"]["plan"] = "elsewhere/plan.yaml"
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "attempt.plan"])
        state = self._state()
        state["attemptHistory"][0]["executionRecord"] = "execution/initial/execution-record.md"
        self._write_state(state)
        self._expect_error([
            ".impl-package/state.json",
            "attemptHistory[0].executionRecord",
            "execution/initial/execution-record.jsonl",
        ])

    def test_state_contract_baseline_files(self) -> None:
        state = self._state()
        del state["acceptance"]["contractBaseline"]["files"]["package.yaml"]
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "contractBaseline.files", "package.yaml"])
        state = self._state()
        state["acceptance"]["contractBaseline"]["files"]["plan.yaml"] = "a" * 40
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "contractBaseline.files"])

    def test_state_amendments_affected_and_status(self) -> None:
        state = self._state()
        state["acceptance"]["amendments"] = [{
            "id": "AMD-1",
            "summary": "text fix",
            "affected": ["spec.md"],
            "artifact": "spec.md",
            "status": "CONFIRMED",
        }]
        self._write_state(state)
        self._expect_error([
            ".impl-package/state.json",
            "acceptance.amendments[0].confirmedBy",
            "acceptance.amendments[0].confirmedRevision",
        ])
        state = self._state()
        state["acceptance"]["amendments"] = [{
            "id": "AMD-1",
            "summary": "text fix",
            "affected": ["plan.md"],
            "artifact": "plan.md",
            "status": "PENDING",
        }]
        self._write_state(state)
        self._expect_error([".impl-package/state.json", "acceptance.amendments[0].affected"])

    def test_execution_record_and_findings_schemas(self) -> None:
        state = self._state()
        self._write_state(state)
        record_path = self.pkg / "execution/initial/execution-record.jsonl"
        record_path.parent.mkdir(parents=True, exist_ok=True)
        record_path.write_text(
            json.dumps({
                "id": "initial-ER-1",
                "seq": 1,
                "purpose": "judgment",
                "subject": "attempt",
                "title": "Decision",
                "content": "Keep the narrow path.",
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        findings = self.pkg / "execution-findings.yaml"
        findings.write_text(yaml.safe_dump({
            "schemaVersion": "3.7",
            "status": "active",
            "created": "2026-12-06",
            "findings": [{
                "id": "F1",
                "date": "2026-12-06",
                "attempt": "initial",
                "summary": "note",
                "promotion": "none",
            }],
        }, allow_unicode=True, sort_keys=False), encoding="utf-8")
        package_model.load(self.pkg)
        record_path.write_text(
            json.dumps({
                "id": "initial-ER-2",
                "seq": 2,
                "purpose": "judgment",
                "subject": "attempt",
                "title": "Decision",
                "content": "x",
                "lifecycle": "active",
            }) + "\n",
            encoding="utf-8",
        )
        self._expect_error(["execution/initial/execution-record.jsonl", "lifecycle"])
        record_path.write_text(
            json.dumps({
                "id": "initial-ER-1",
                "seq": 2,
                "purpose": "judgment",
                "subject": "attempt",
                "title": "Decision",
                "content": "x",
            }) + "\n",
            encoding="utf-8",
        )
        self._expect_error(["execution/initial/execution-record.jsonl", "seq", "expected 1"])
        record_path.unlink()
        findings.write_text(yaml.safe_dump({
            "schemaVersion": "3.7",
            "status": "weird",
            "created": "2026-12-06",
            "findings": [],
        }), encoding="utf-8")
        self._expect_error(["execution-findings.yaml", "status"])


if __name__ == "__main__":
    unittest.main()
