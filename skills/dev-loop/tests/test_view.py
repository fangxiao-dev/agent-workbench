"""Board view: status derivation, rich fixture, empty data and the CLI path."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
CLI = SKILL / "scripts" / "dev_loop.py"
FIXTURE = SKILL / "tests" / "fixtures" / "board-rich.json"

sys.path.insert(0, str(SKILL / "scripts"))
import dev_loop  # noqa: E402

view = dev_loop.view


def _embedded(html: str) -> dict:
    return json.loads(re.search(r'id="board-data">(.*?)</script>', html, re.DOTALL).group(1))


class TicketStatusTest(unittest.TestCase):
    def test_first_matching_rule_wins(self) -> None:
        cases = [
            (("SATISFIED", {"fix"}, True, True, True), "已通过"),
            (("RETIRED", set(), False, False, False), "已退役"),
            (("BLOCKED", {"implement"}, False, False, False), "阻塞"),
            (("PENDING", {"fix", "implement"}, True, False, False), "修复中"),
            (("PENDING", {"implement"}, True, False, False), "开发中"),
            (("PENDING", set(), True, True, False), "审阅中"),
            (("PENDING", {"verify"}, False, False, False), "审阅中"),
            (("NEEDS-REVALIDATION", set(), False, True, True), "修复中"),
            (("PENDING", set(), False, False, True), "审阅中"),
            (("PENDING", set(), False, False, False), "未开始"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(view.ticket_status(*args), expected)


class BoardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.status = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_rich_fixture(self) -> None:
        board = _embedded(view.render_html(self.status))
        tickets = {row["id"]: row for row in board["tickets"]}
        self.assertEqual([row["status"] for row in board["tickets"]],
                         ["已通过", "审阅中", "修复中", "修复中", "开发中", "阻塞", "未开始"])
        self.assertEqual((tickets["T01"]["roundCount"], tickets["T01"]["converged"]), (3, True))
        self.assertEqual({d["track"]: d["verdict"] for d in tickets["T02"]["dots"]},
                         {"A": "PASS", "C": "进行中"})
        self.assertEqual(board["bounces"], 2)
        targets = [f["tickets"] for f in board["finalRounds"][0]["findings"]]
        self.assertEqual(targets, [["T01"], ["T04"], []])
        grid = {run["id"]: [c["kind"] for c in run["cells"]] for run in board["journeys"][0]["runs"]}
        self.assertEqual(grid["r2-R1"], ["carried", "carried", "pass", "pass", "none"])
        self.assertEqual(grid["r3-R3"], ["pass"] * 5)

    def test_superseded_batch_rounds_are_hidden(self) -> None:
        self.status["batches"][-1]["status"] = "superseded"
        self.assertEqual(view.build_board(self.status)["finalRounds"], [])

    def test_plain_status_json_falls_back_to_latest_round(self) -> None:
        del self.status["view_extra"]
        board = view.build_board(self.status)
        self.assertEqual([r["round"] for r in board["finalRounds"]], [3])
        self.assertEqual(board["journeys"], [])

    def test_data_cannot_close_the_script_element(self) -> None:
        self.status["next_step"]["reason"] = "</script><script>alert(1)</script>"
        html = view.render_html(self.status)
        self.assertNotIn("<script>alert", html)
        self.assertEqual(_embedded(html)["nextStep"]["reason"], self.status["next_step"]["reason"])


class ViewCliTest(unittest.TestCase):
    def _view(self, *args: str) -> Path:
        result = subprocess.run([sys.executable, "-X", "utf8", str(CLI), "view", *args],
                                capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return Path(result.stdout.strip())

    def test_empty_package_and_saved_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp) / "empty-package"
            package.mkdir()
            out = Path(temp) / "empty.html"
            self.assertEqual(self._view("--package", str(package), "--out", str(out)), out)
            board = _embedded(out.read_text(encoding="utf-8"))
            self.assertEqual((board["tickets"], board["finalRounds"], board["journeys"]), ([], [], []))
            self.assertEqual(list(package.iterdir()), [])
            rich = self._view("--json", str(FIXTURE), "--out", str(Path(temp) / "rich.html"))
            self.assertEqual(len(_embedded(rich.read_text(encoding="utf-8"))["tickets"]), 7)

    def test_package_extra_reads_ledgers_and_journey_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp)
            reviews = package / "execution" / "attempt-1" / "reviews"
            reviews.mkdir(parents=True)
            ledger = reviews / "t01.rounds.json"
            ledger.write_text(json.dumps({"rounds": [{"round": 1}], "findings": []}), encoding="utf-8")
            (package / ".impl-package").mkdir()
            (package / ".impl-package" / "state.json").write_text(json.dumps({
                "attempt": {"id": "attempt-1"}, "tickets": {},
                "evidenceIndex": {"k": [{"kind": "journey-step"}, {"kind": "suite"}]}}), encoding="utf-8")
            extra = view.collect_extra(package, {"review_rounds": [{"path": str(ledger)}]})
            self.assertEqual([row["rounds"] for row in extra["ledgers"]], [[{"round": 1}]])
            self.assertEqual(extra["journey_steps"], [{"kind": "journey-step"}])


if __name__ == "__main__":
    unittest.main()
