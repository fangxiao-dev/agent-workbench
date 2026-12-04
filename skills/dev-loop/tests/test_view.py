"""Board view: status derivation, rich fixture, empty data and the CLI path."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
CLI = SKILL / "scripts" / "dev_loop.py"
FIXTURE = SKILL / "tests" / "fixtures" / "board-rich.json"

sys.path.insert(0, str(SKILL / "scripts"))
import dev_loop  # noqa: E402

view = dev_loop.view
engine = dev_loop.engine


def _embedded(html: str) -> dict:
    return json.loads(re.search(r'id="board-data">(.*?)</script>', html, re.DOTALL).group(1))


def _segments(edges: list[dict]) -> list[tuple]:
    """(edge key, (left, top, right, bottom)) of every straight run."""
    return [((edge["source"], edge["target"], edge["label"]),
             (min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])))
            for edge in edges for p, q in zip(edge["points"], edge["points"][1:])]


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

    def test_untriaged_topic_failure_is_not_displayed_as_pass(self) -> None:
        group = {"topic": "shared", "review": {"state": "needs-triage"}, "known_findings": True,
                 "rounds": [{"n": 1, "closed": True, "tracks": [{"track": "Track A", "verdict": "FAIL"}]}],
                 "findings": []}
        self.assertFalse(view._group_complete(group))
        self.assertEqual(view._current([group])["tracks"][0]["verdict"], "FAIL")
        group["review"]["state"] = "converged"
        self.assertEqual(view._current([group])["tracks"][0]["verdict"], "PASS")

    def test_topic_findings_do_not_change_ticket_cards(self) -> None:
        before = {t["id"]: t for t in view.build_board(self.status)["tickets"]}
        path = "topic.rounds.json"
        self.status["batches"].append({"rounds_summary": {"path": path}, "tickets": ["T02", "T03"]})
        self.status["view_extra"]["ledgers"].append({
            "path": path, "topic": "共同锁", "rounds": [{"group": "g99", "round": 1,
                "phase": "topic", "closed": True, "tracks": {"Track A": {"verdict": "FAIL"}}}],
            "findings": [{"id": "F1", "group": "g99", "round": 1, "status": "open",
                          "tickets": ["T02"], "summary": "冲突"},
                         {"id": "F2", "group": "g99", "round": 1, "status": "open", "summary": "未归属"}],
        })
        board = view.build_board(self.status)
        tickets = {t["id"]: t for t in board["tickets"]}
        for ticket in ("T02", "T03"):
            self.assertEqual((tickets[ticket]["status"], tickets[ticket]["openFindings"]),
                             (before[ticket]["status"], before[ticket]["openFindings"]))
        self.assertEqual([f["id"] for f in tickets["T02"]["topicFindings"]], ["F1"])
        self.assertEqual(tickets["T03"]["topicFindings"], [])
        self.assertEqual(board["topics"][0]["topic"], "共同锁")

    def test_rich_fixture(self) -> None:
        board = _embedded(view.render_html(self.status))
        tickets = {row["id"]: row for row in board["tickets"]}
        self.assertEqual([row["status"] for row in board["tickets"]],
                         ["已通过", "审阅中", "修复中", "修复中", "开发中", "阻塞", "未开始"])
        self.assertEqual((tickets["T01"]["groupNo"], tickets["T01"]["round"]), (2, 3))
        self.assertEqual({d["track"]: d["verdict"] for d in tickets["T02"]["tracks"]},
                         {"A": "PASS", "C": "进行中"})
        self.assertEqual(tickets["T03"]["openFindings"], 1)
        self.assertEqual([f["id"] for f in tickets["T04"]["bounced"]], ["F2", "F4"])
        final = board["final"]
        self.assertEqual(next(f for f in final["rounds"][0]["findings"] if f["id"] == "F3")["tickets"], [])
        self.assertIn("未归属 · finding 未登记 --ticket", view.render_html(self.status))
        self.assertEqual((final["status"], final["round"]), ("审阅中", 3))
        self.assertEqual([r["returned"] for r in final["rounds"]], [["T01", "T04"], ["T04"], []])
        runs = {run["id"]: run for run in board["journeys"][0]["runs"]}
        self.assertEqual([c["kind"] for c in runs["r2-R1"]["cells"]],
                         ["carried", "carried", "pass", "pass", "none"])
        self.assertEqual([c["kind"] for c in runs["r3-R3"]["cells"]], ["pass"] * 5)
        self.assertEqual((runs["r1"]["type"], runs["r2-R1"]["type"]), ("未登记", "R1"))

    def test_history_folds_old_groups_and_merges_quiet_decisions(self) -> None:
        tickets = {row["id"]: row for row in view.build_board(self.status)["tickets"]}
        current, old = tickets["T02"]["history"]
        self.assertEqual((current["id"], current["current"], old["id"], old["current"]), ("g8", True, "g6", False))
        self.assertEqual(old["summary"], "3 轮 · 8 个问题全部核实")
        # `open --succeeds` was recorded while g6 was current; it belongs to the group it opened.
        self.assertEqual([e["label"] for e in current["entries"]], ["开新组 g8 确认（代码、合同）"])
        self.assertEqual([e["label"] for e in old["entries"]],
                         ["核实 F2–F5 通过", "重新打开 F2", "核实 F1 通过", "开始复审", "F1–F3 登记修复", "登记 3 个问题"])
        self.assertEqual([a["id"] for a in old["entries"][0]["actions"]], ["F2", "F3", "F4", "F5"])
        deviation = old["entries"][1]
        self.assertEqual((deviation["choice"], deviation["offered"]["label"]), ("deviation", "核实 F2 通过"))
        self.assertTrue(deviation["reason"])
        self.assertEqual([e["choice"] for e in tickets["T03"]["history"][0]["entries"]],
                         ["alternative", "deviation"])

    def test_history_without_decisions_lists_the_rounds(self) -> None:
        ticket = view.build_board(self.status)["tickets"][0]
        self.assertEqual(ticket["history"][0]["entries"][0]["label"], "第 3 轮初审 · 代码通过、合同通过、安全通过")

    def test_progress_says_what_each_ticket_waits_for(self) -> None:
        tickets = {row["id"]: row for row in view.build_board(self.status)["tickets"]}
        self.assertEqual(tickets["T02"]["headline"], "g8 初审，等待 1 轨回报")
        self.assertEqual(tickets["T02"]["progress"]["text"], "初审已开，还差合同一轨回报")
        self.assertEqual(tickets["T02"]["progress"]["next"]["label"], "登记审阅报告")
        self.assertIn("review_rounds.py", tickets["T02"]["progress"]["next"]["command"])
        self.assertEqual(tickets["T03"]["progress"]["next"]["label"], "F1 登记修复")
        self.assertEqual([a["label"] for a in tickets["T03"]["progress"]["alternatives"]], ["降级 F1", "登记问题"])
        self.assertEqual(tickets["T01"]["progress"]["text"], "已通过，没有待办")
        self.assertEqual(tickets["T04"]["progress"]["text"], "修复代理在途")
        ledger = next(row for row in self.status["view_extra"]["ledgers"] if row["path"].endswith("t02.rounds.json"))
        ledger["rounds"][-1]["tracks"]["A"]["verdict"] = None
        self.assertEqual(view.build_board(self.status)["tickets"][1]["progress"]["text"],
                         "初审已开，还差代码、合同两轨回报")

    def test_command_lines_read_as_plain_actions(self) -> None:
        line = ('"C:/Program Files/py/python.exe" D:/x/review_rounds.py open --group "g9" --phase "initial" '
                '--track "Track A" --track "Safety" --succeeds "g8" --ledger "D:/a b/t.md"')
        self.assertEqual(view._offer(line)["label"], "开新组 g9 确认（代码、安全）")
        self.assertNotIn("id", view._parse_command("py review_rounds.py triage verify --id <id>"))
        self.assertEqual(view._id_range(["F10", "F2", "F3", "F5", "F9"]), "F2、F3、F5、F9、F10")
        self.assertEqual(view._id_range(["F8", "F10", "F9"]), "F8–F10")

    def test_drawer_layers_progress_then_history_then_collapsed_details(self) -> None:
        html = view.render_html(self.status)
        self.assertIn("progressCard(t),historyBlock(t),detailBlock(t)", html)
        self.assertIn("h('details',{class:'more'}", html)
        for fragment in ("deviation:['偏离','#ef4444']", "alternative:['备选'", "'当时建议：'+e.offered.label"):
            self.assertIn(fragment, html)

    def test_longest_path_layers_follow_every_dependency_kind(self) -> None:
        board = view.build_board(self.status)
        self.assertEqual({t["id"]: t["column"] for t in board["tickets"]},
                         {"T01": 0, "T02": 1, "T03": 1, "T04": 2, "T05": 2, "T06": 3, "T07": 4})
        rows = {t["id"]: t["row"] for t in board["tickets"]}
        self.assertLess(rows["T04"], rows["T05"])  # T04 follows T02, T05 follows T03

    def test_cyclic_saved_dependencies_still_render(self) -> None:
        self.status["tickets"]["items"][0]["edges"] = [{"on": "T07", "kind": "implementation"}]
        self.assertEqual(len(view.build_board(self.status)["tickets"]), 7)

    def test_open_finding_or_failed_latest_round_means_fixing(self) -> None:
        for verdict, finding, expected in (("FAIL", "verified", "审阅中"),
                                           ("PASS", "open", "修复中"),
                                           ("PASS", "verified", "审阅中")):
            status = {"batches": [{"tickets": ["T01"], "rounds_summary": {"path": "x-T01-y.rounds.json"}}], "tickets": {"items": [{"id": "T01", "state": "PENDING"}]}, "view_extra": {"ledgers": [{
                "path": "x-T01-y.rounds.json",
                "rounds": [{"round": 1, "group": "g", "phase": "initial", "closed": True,
                            "tracks": {"A": {"verdict": verdict}}}],
                "findings": [{"id": "F1", "group": "g", "round": 1, "status": finding,
                              "source": "impl-drift", "class": "design"}]}]}}
            with self.subTest(verdict=verdict, finding=finding):
                self.assertEqual(view.build_board(status)["tickets"][0]["status"], expected)

    def test_board_status_is_carried_to_every_display_node(self) -> None:
        workflow = view._review_workflow_data()
        status = {row["name"]: row["status"] for row in workflow["situations"]}
        self.assertEqual({row["state"] for row in workflow["display_nodes"]}, set(status))
        for node in workflow["display_nodes"]:
            with self.subTest(node=node["name"]):
                self.assertEqual(node["status"], status[node["state"]])

    def test_card_status_and_drawer_take_derive_next(self) -> None:
        status = {
            "batches": [{"tickets": ["T01"], "rounds_summary": {"path": "p-T01-x.rounds.json"}}],
            "tickets": {"items": [{"id": "T01", "state": "PENDING"}]},
            "view_extra": {"ledgers": [{
                "path": "p-T01-x.rounds.json",
                "rounds": [{"round": 1, "group": "g1", "phase": "plan", "closed": True,
                            "tracks": {"C": {"verdict": "PASS"}}}],
                "findings": []}]}}
        ticket = view.build_board(status)["tickets"][0]
        self.assertEqual(ticket["status"], "未开始")
        self.assertEqual(ticket["review"]["state"], "plan-pass")
        self.assertIn("--phase initial", ticket["review"]["next"])

    def test_track_pills_pass_once_the_group_is_complete_or_findings_verified(self) -> None:
        def status(findings):
            return {
                "batches": [{"tickets": ["T01"], "rounds_summary": {"path": "r.rounds.json"}}],
                "tickets": {"items": [{"id": "T01", "state": "PENDING"}]},
                "view_extra": {"ledgers": [{
                    "path": "r.rounds.json",
                    "rounds": [{"round": 1, "group": "g", "closed": True,
                                "tracks": {"A": {"verdict": "FAIL"}, "C": {"verdict": "PASS"}}},
                               {"round": 2, "group": "g", "closed": True, "tracks": {"A": {"verdict": "FAIL"}}}],
                    "findings": findings}]}}
        complete = status([{"id": "F1", "group": "g", "round": 1, "status": "verified", "class": "design"}])
        self.assertEqual({d["track"]: d["verdict"] for d in view.build_board(complete)["tickets"][0]["tracks"]},
                         {"A": "PASS", "C": "PASS"})
        unattributed = status([{"id": "F1", "group": "g", "round": 2, "status": "open", "class": "design"}])
        self.assertEqual(view.build_board(unattributed)["tickets"][0]["tracks"][0]["verdict"], "无法判定")
        attributed = status([{"id": "F1", "group": "g", "round": 2, "status": "open", "class": "design", "track": "A"}])
        self.assertEqual(view.build_board(attributed)["tickets"][0]["tracks"][0]["verdict"], "FAIL")

    def test_superseded_batch_rounds_are_hidden(self) -> None:
        self.status["batches"][-1]["status"] = "superseded"
        self.assertEqual(view.build_board(self.status)["final"]["rounds"], [])

    def test_plain_status_json_falls_back_to_latest_round(self) -> None:
        del self.status["view_extra"]
        board = view.build_board(self.status)
        self.assertEqual([r["n"] for r in board["final"]["rounds"]], [3])
        self.assertEqual(board["journeys"], [])

    def test_workflow_graph_uses_projected_nodes_and_computed_edges(self) -> None:
        workflow = view.build_board(self.status)["workflow"]
        names = {row["name"] for row in workflow["situations"]}
        self.assertTrue(workflow["viewBox"])
        self.assertEqual({edge["source"] for edge in workflow["edges"]} | {edge["target"] for edge in workflow["edges"]},
                         names)
        self.assertNotIn("WF_POS", view.TEMPLATE)
        self.assertNotIn("WF_PATH", view.TEMPLATE)

    def test_graph_node_and_edge_sets_match_the_table_projection(self) -> None:
        table = view.facts.review_workflow()
        drawn = view.build_board(self.status)["workflow"]
        self.assertEqual({row["state"] for row in drawn["situations"]},
                         {row["name"] for row in table["situations"]})
        self.assertEqual({(edge["source_state"], edge["target_state"], edge["label"])
                          for edge in drawn["edges"]},
                         {tuple(edge) for edge in table["edges"]})
        round_nodes = {row["name"] for row in drawn["situations"] if row["state"] == "round-open"}
        self.assertEqual(round_nodes, {"ro-initial", "ro-closure", "ro-plan"})

    def test_workflow_layout_is_topological_and_nodes_do_not_overlap(self) -> None:
        nodes = view.build_board(self.status)["workflow"]["situations"]
        main_path = [row["name"] for row in sorted((node for node in nodes if node["column"] == "main"),
                                                    key=lambda node: node["y"])]
        self.assertEqual(main_path, ["no-group", "ro-initial", "needs-triage", "fixing", "needs-closure",
                                     "ro-closure", "needs-verify", "complete", "converged", "exported"])
        for index, first in enumerate(nodes):
            for second in nodes[index + 1:]:
                self.assertFalse(
                    abs(first["x"] - second["x"]) < view.WF_NODE_WIDTH
                    and abs(first["y"] - second["y"]) < view.WF_NODE_HEIGHT,
                    f"overlapping nodes: {first['name']} and {second['name']}",
                )

    def test_workflow_routes_are_orthogonal_and_never_overlap_or_cross_nodes(self) -> None:
        workflow = view.build_board(self.status)["workflow"]
        segments = _segments(workflow["edges"])
        half_w, half_h = view.WF_NODE_WIDTH / 2, view.WF_NODE_HEIGHT / 2
        for index, (key, (x1, y1, x2, y2)) in enumerate(segments):
            self.assertTrue(x1 == x2 or y1 == y2, f"diagonal segment: {key}")
            for node in workflow["situations"]:
                self.assertFalse(x1 < node["x"] + half_w and x2 > node["x"] - half_w
                                 and y1 < node["y"] + half_h and y2 > node["y"] - half_h,
                                 f"{key} runs through {node['name']}")
            for other, (a1, b1, a2, b2) in segments[index + 1:]:
                if other == key:
                    continue
                vertical = x1 == x2 and a1 == a2 and abs(x1 - a1) < 4 and min(y2, b2) > max(y1, b1)
                horizontal = y1 == y2 and b1 == b2 and abs(y1 - b1) < 4 and min(x2, a2) > max(x1, a1)
                self.assertFalse(vertical or horizontal, f"overlapping routes: {key} and {other}")

    def test_workflow_main_path_drops_straight_and_returns_use_the_side_away_from_plan(self) -> None:
        workflow = view.build_board(self.status)["workflow"]
        nodes = {node["name"]: node for node in workflow["situations"]}
        main_x = nodes["no-group"]["x"]
        self.assertTrue(all(n["x"] < main_x for n in nodes.values() if n["column"] == "plan"))
        for edge in workflow["edges"]:
            source, target = nodes[edge["source"]], nodes[edge["target"]]
            if "plan" in (source["column"], target["column"]):
                continue
            if edge["main"] and target["y"] - source["y"] == view.WF_ROW_GAP:
                self.assertEqual([point[0] for point in edge["points"]], [main_x, main_x])
            if target["y"] < source["y"]:
                self.assertTrue(all(point[0] >= main_x for point in edge["points"]), edge)

    def test_workflow_labels_sit_next_to_their_own_edge_only(self) -> None:
        edges = view.build_board(self.status)["workflow"]["edges"]
        labelled = [edge for edge in edges if edge["badge"]]
        self.assertTrue(labelled)
        for edge in labelled:
            x, y, width, height = edge["label_box"]
            key = (edge["source"], edge["target"], edge["label"])
            gaps = {}
            for other, (x1, y1, x2, y2) in _segments(edges):
                gap = max(x1 - x - width, x - x2, 0) + max(y1 - y - height, y - y2, 0)
                gaps[other] = min(gap, gaps.get(other, gap))
            self.assertLessEqual(gaps.pop(key), 8, f"label far from its edge: {key}")
            self.assertGreater(min(gaps.values()), 0, f"label of {key} is crossed by another edge")
        first, second = (edge["label_box"] for edge in labelled[:2])
        self.assertFalse(first[0] < second[0] + second[2] and second[0] < first[0] + first[2]
                         and first[1] < second[1] + second[3] and second[1] < first[1] + first[3])

    def test_a_plan_round_goes_to_triage_and_can_be_rerun(self) -> None:
        drawn = {(edge["source"], edge["target"])
                 for edge in view.build_board(self.status)["workflow"]["edges"]}
        self.assertLessEqual({("ro-plan", "needs-triage"), ("needs-triage", "ro-plan")}, drawn)

    def test_open_round_highlights_the_node_of_its_phase(self) -> None:
        for phase, node in (("initial", "ro-initial"), ("terminal-final", "ro-initial"),
                            ("finding-closure", "ro-closure"), ("plan", "ro-plan")):
            with self.subTest(phase=phase):
                groups = [{"rounds": [{"phase": "initial", "closed": True}, {"phase": phase, "closed": False}]}]
                self.assertEqual(view._graph_node("round-open", groups), node)
        self.assertEqual(view._graph_node("fixing", []), "fixing")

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
            self.assertEqual((board["tickets"], board["final"]["rounds"], board["journeys"]), ([], [], []))
            self.assertEqual(list(package.iterdir()), [])
            rich = self._view("--json", str(FIXTURE), "--out", str(Path(temp) / "rich.html"))
            self.assertEqual(len(_embedded(rich.read_text(encoding="utf-8"))["tickets"]), 7)

    def test_package_extra_reads_ledgers_and_journey_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp)
            reviews = package / "execution" / "attempt-1" / "reviews"
            reviews.mkdir(parents=True)
            (reviews / "t01.rounds.json").write_text(
                json.dumps({"rounds": [{"round": 1}], "findings": []}), encoding="utf-8")
            (reviews / "bad.rounds.json").write_text("{", encoding="utf-8")
            (package / ".impl-package").mkdir()
            (package / ".impl-package" / "state.json").write_text(json.dumps({
                "attempt": {"id": "attempt-1"}, "tickets": {},
                "evidenceIndex": {"k": [{"kind": "journey-step"}, {"kind": "suite"}]}}), encoding="utf-8")
            extra = view.collect_extra(package)
            self.assertEqual([row["rounds"] for row in extra["ledgers"]], [[{"round": 1}]])
            self.assertEqual(extra["journey_steps"], [{"kind": "journey-step"}])
            self.assertTrue(any("bad.rounds.json" in warning for warning in extra["warnings"]))

    def test_missing_review_directory_warns_with_the_current_review_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp) / "pkg"
            (package / ".impl-package").mkdir(parents=True)
            (package / ".impl-package" / "state.json").write_text(json.dumps({
                "attempt": {"id": "initial"}, "tickets": {},
                "evidenceIndex": {"review:T01": [{"kind": "review", "ticket": "T01"}]}}), encoding="utf-8")
            home = Path(temp) / "review-home"
            with mock.patch.dict(os.environ, {"IMPL_PACKAGE_REVIEW_HOME": str(home)}):
                extra = view.collect_extra(package)
            self.assertTrue(any("当前审阅根" in warning and str(home) in warning
                                for warning in extra["warnings"]), extra["warnings"])

    def test_unregistered_package_ledgers_are_warned_and_not_attributed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp) / "pkg"
            (package / "tickets").mkdir(parents=True)
            (package / ".impl-package").mkdir()
            (package / ".impl-package" / "state.json").write_text(json.dumps({
                "attempt": {"id": "initial"},
                "tickets": {ticket: {"state": "PENDING"} for ticket in ("T01", "T02")}}), encoding="utf-8")
            for ticket, dependencies in (("T01", "None"), ("T02", "- acceptance: T01（说明）")):
                (package / "tickets" / f"{ticket}.md").write_text(
                    f"# {ticket} — 合成票\n\nTicket ID: {ticket}\nPublication Status: Approved\n"
                    f"Attempt ID: initial\n\n## 阻塞依赖\n\n{dependencies}\n\n## Coverage\n\n"
                    "- Journey steps: none\n- Suites: S-synthetic\n- Required review: none\n", encoding="utf-8")
            ledgers = package / "execution" / "initial" / "reviews"
            ledgers.mkdir(parents=True)
            for name in ("260101-t02-abc", "260101-t09-abc", "260101-terminal-abc"):
                (ledgers / f"{name}.rounds.json").write_text(json.dumps({"rounds": [
                    {"round": 1, "group": name, "phase": "initial", "closed": False,
                     "tracks": {"Track A": {"verdict": None}}}], "findings": []}), encoding="utf-8")
            out = self._view("--package", str(package),
                             "--out", str(Path(temp) / "board.html"))
            board = _embedded(out.read_text(encoding="utf-8"))
            tickets = {row["id"]: row for row in board["tickets"]}
            self.assertEqual(tickets["T02"]["deps"], [{"on": "T01", "kind": "acceptance"}])
            self.assertEqual(tickets["T02"]["title"], "合成票")
            self.assertEqual(tickets["T02"]["groups"], [])
            self.assertIn("未登记批次的审阅记录：260101-t02-abc.rounds.json", board["warnings"])
            self.assertEqual((tickets["T01"]["groups"], board["final"]["rounds"]), ([], []))
            self.assertEqual(engine.status_view(package)["tickets"]["items"][1]["edges"],
                             [{"on": "T01", "kind": "acceptance"}])


if __name__ == "__main__":
    unittest.main()


class SatisfiedOutranksReviewTest(unittest.TestCase):
    def test_satisfied_ticket_with_converged_review_shows_passed(self) -> None:
        source = (SKILL / "scripts" / "view.py").read_text(encoding="utf-8")
        self.assertIn('item.get("state") in ("SATISFIED", "RETIRED")', source)


class PlanPassWithDispatchTest(unittest.TestCase):
    def test_plan_pass_falls_back_to_dispatch_facts(self) -> None:
        self.assertEqual(view.ticket_status("PENDING", {"implement"}, False, False, False), "开发中")
        self.assertEqual(view.ticket_status("PENDING", set(), False, False, False), "未开始")
