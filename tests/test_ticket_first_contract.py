from __future__ import annotations

import json
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "impl-package-state"
PLUGIN = ROOT / "plugin-marketplace" / "plugins" / "impl-package"
CLI = PLUGIN / "scripts" / "impl_package_state.py"


def run(command: list[str], cwd: Path, *, ok: bool = True, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, cwd=cwd, input=input_text, capture_output=True, text=True, check=False)
    if ok and result.returncode:
        raise AssertionError(result.stderr or result.stdout)
    return result


def git(repo: Path, *args: str) -> str:
    return run(["git", *args], repo).stdout.strip()


class TicketFirstContractTests(unittest.TestCase):
    def test_grouped_router_help_and_flat_aliases_removed(self) -> None:
        runtime = ROOT / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "impl_package_runtime"
        self.assertTrue((runtime / "command_groups.py").is_file())
        for adapter in ("package_commands.py", "ticket_commands.py", "evidence_commands.py", "recovery_commands.py", "gate_commands.py", "cli_support.py"):
            self.assertFalse((runtime / adapter).exists(), adapter)

        root_help = run([sys.executable, str(CLI), "--package", "fixture", "--help"], ROOT).stdout
        for group in ("package", "ticket", "evidence", "recovery", "gate"):
            self.assertIn(group, root_help)
        for legacy in ("set-state", "evidence-add", "checkpoint", "er-add"):
            self.assertNotIn(legacy, root_help)

        ticket_help = run([sys.executable, str(CLI), "--package", "fixture", "ticket", "satisfy", "--help"], ROOT).stdout
        self.assertIn("--revision", ticket_help)
        self.assertIn("--environment", ticket_help)
        self.assertNotIn("--successor", ticket_help)

        package_help = run([sys.executable, str(CLI), "--package", "fixture", "package", "--help"], ROOT).stdout
        self.assertIn("init", package_help)
        self.assertIn("refresh-progress", package_help)
        evidence_help = run([sys.executable, str(CLI), "--package", "fixture", "evidence", "--help"], ROOT).stdout
        self.assertIn("add", evidence_help)
        self.assertIn("invalidate", evidence_help)
        recovery_help = run([sys.executable, str(CLI), "--package", "fixture", "recovery", "--help"], ROOT).stdout
        self.assertIn("checkpoint", recovery_help)
        self.assertIn("judgment", recovery_help)
        gate_help = run([sys.executable, str(CLI), "--package", "fixture", "gate", "--help"], ROOT).stdout
        self.assertIn("pass", gate_help)
        gate_pass_help = run([sys.executable, str(CLI), "--package", "fixture", "gate", "pass", "--help"], ROOT).stdout
        self.assertIn("--comparison-commit", gate_pass_help)
        legacy_gate_help = run(
            [sys.executable, str(CLI), "--package", "fixture", "gate", "--comparison-commit", "abc", "--reason", "r", "pass", "--help"],
            ROOT,
        )
        self.assertEqual(legacy_gate_help.returncode, 0)
        self.assertIn("--comparison-commit", legacy_gate_help.stdout)
        abbreviated_gate_help = run(
            [
                sys.executable,
                str(CLI),
                "--package",
                "fixture",
                "gate",
                "--reas",
                "r",
                "--comparison-commit",
                "abc",
                "pass",
                "--help",
            ],
            ROOT,
        )
        self.assertEqual(abbreviated_gate_help.returncode, 0)
        self.assertIn("--comparison-commit", abbreviated_gate_help.stdout)

        spec = importlib.util.spec_from_file_location("ticket_first_cli", CLI)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIn("compositionPattern", module.CONFIG["documents"])

    def test_fixture_declares_ticket_only_edges_and_journey_coverage(self) -> None:
        plan = (FIXTURE / "plan.md").read_text(encoding="utf-8")
        self.assertIn("Composition：tickets=true, dag=false", plan)
        self.assertIn("Acceptance: journey", plan)
        self.assertNotIn("dag.md", plan)

        typed_edges: set[str] = set()
        ticket_ids: set[str] = set()
        for path in sorted((FIXTURE / "tickets").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            identifier = re.search(r"\*\*Ticket ID：\*\*\s*(\S+)", text)
            self.assertIsNotNone(identifier, path)
            ticket_ids.add(identifier.group(1))
            self.assertNotIn("Stable claim ID", text, path)
            for label in ("Journey steps", "Suites", "Required review"):
                self.assertRegex(text, rf"(?m)^- {label}: \S+", path)
            for edge in re.findall(r"^- (implementation|acceptance|release):\s*(\S+)$", text, re.MULTILINE):
                typed_edges.add(edge[0])
                self.assertIn(edge[1], {"TKT-01", "TKT-02", "TKT-03", "TKT-04"})

        self.assertEqual(ticket_ids, {"TKT-01", "TKT-02", "TKT-03", "TKT-04"})
        self.assertEqual(typed_edges, {"implementation", "acceptance", "release"})

if __name__ == "__main__":
    unittest.main()
