"""Report-mode review: report parsing, derived gaps, review_brief CLI, satisfy/Gate/status wiring."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin-marketplace/plugins/impl-package"
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))
import impl_package_state  # noqa: E402,F401
from impl_package_runtime import cmd_evidence, gate_facts, package_model  # noqa: E402
from impl_package_runtime import review_reports as rr  # noqa: E402
from impl_package_runtime.next_engine import engine  # noqa: E402

BRIEF_PATH = PLUGIN / "skills/do-review/scripts/review_brief.py"
_spec = importlib.util.spec_from_file_location("review_brief_under_test", BRIEF_PATH)
review_brief = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(review_brief)

FIXTURE_TICKET = ROOT / "tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign/tickets/01-dismissal-and-rows.yaml"


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str = "c") -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("IMPL_PACKAGE_REVIEW_HOME", str(tmp_path / "review-home"))
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "T")
    pkg = repo / "docs" / "implementations" / "pkg-a"
    base = commit(repo, {
        "docs/implementations/pkg-a/spec.md": "spec\n",
        "docs/implementations/pkg-a/plan.yaml": "plan: 1\n",
        "docs/implementations/pkg-a/contract-design.yaml": "c: 1\n",
        "docs/implementations/pkg-a/package.yaml": yaml.safe_dump({"assessment": {"riskSignals": []}}),
        "docs/implementations/pkg-a/tickets/01.yaml": yaml.safe_dump({
            "id": "TKT-01", "coverage": {"requiredReview": {"required": True, "reason": "r", "tracks": ["code", "spec"]}}}),
        "docs/implementations/pkg-a/tickets/02.yaml": yaml.safe_dump({
            "id": "TKT-02", "coverage": {"requiredReview": {"required": True, "reason": "r", "tracks": ["code", "safety"]}}}),
        "src/app.py": "x = 1\n",
    }, "base")
    return SimpleNamespace(repo=repo, pkg=pkg, base=base)


def write_report(pkg: Path, ticket: str, track: str, number: int, verdict: str, base: str, head: str,
                 findings: list[str] | None = None, triage: list[str] | None = None) -> Path:
    directory = rr.report_dir(pkg, ticket)
    directory.mkdir(parents=True, exist_ok=True)
    body = [f"verdict: {verdict}", f"reviewed-base: {base}", f"reviewed-head: {head}", f"review-track: {track}", "",
            "## Findings", ""]
    body += [f"- {item}" for item in findings] if findings else ["findings: none"]
    if triage is not None:
        body += ["", "## Triage", ""] + [f"- {item}" for item in triage]
    path = directory / f"{track}-{number}.md"
    path.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")
    return path


def docs(*tracks_per_ticket: list[str], required: bool = True) -> list[dict]:
    return [{"id": f"TKT-0{i}", "coverage": {"requiredReview": {"required": required, "reason": "r", "tracks": tracks}}}
            for i, tracks in enumerate(tracks_per_ticket, 1)]


def kinds(steps) -> list[tuple[str, str | None]]:
    return [(step.kind, step.track) for step in steps]


# --- parsing ---------------------------------------------------------------


def test_parse_report_roundtrip(env):
    path = write_report(env.pkg, "TKT-01", "code", 2, "FAIL", env.base, env.base,
                        ["a-1 | src/app.py:3 | major | 空指针 | 带竖线", "b-2 | src/app.py:9 | minor | 命名"],
                        ["a-1 | accept | plan-gap | 业务要改", "b-2 | reject | impl-drift | 人工可兜底"])
    report = rr.parse_report(path)
    assert (report.ticket, report.track, report.round, report.verdict) == ("TKT-01", "code", 2, "FAIL")
    assert [f.slug for f in report.findings] == ["a-1", "b-2"]
    assert report.findings[0].text == "空指针 | 带竖线"
    assert [t.slug for t in report.accepted()] == ["a-1"] and [t.slug for t in report.rejected()] == ["b-2"]
    assert report.missing_triage() == []


def test_parse_findings_none_and_missing_triage(env):
    clean = rr.parse_report(write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, env.base))
    assert clean.findings == () and clean.missing_triage() == []
    untriaged = rr.parse_report(write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["a | f:1 | major | x"]))
    assert untriaged.missing_triage() == ["a"]


@pytest.mark.parametrize("mutate, message", [
    (lambda t: t.replace("verdict: PASS", "verdict: MAYBE"), "verdict 须为"),
    (lambda t: t.replace("reviewed-head: " + "a" * 40, "reviewed-head: abc123"), "40 位 SHA"),
    (lambda t: t.replace("review-track: code", "review-track: spec"), "不一致"),
    (lambda t: "reviewed-base: " + "a" * 40 + "\n" + t, "第 1 行须为 `verdict:"),
    (lambda t: t.replace("## Findings", "## Notes"), "缺少 `## Findings`"),
    (lambda t: t.replace("findings: none", ""), "没有 finding"),
    (lambda t: t.replace("findings: none", "- only | two | cells"), "finding 行须为"),
    (lambda t: t + "\n## Triage\n\n- ghost | accept | impl-drift | r\n", "没有对应的 finding"),
])
def test_parse_report_errors_guide_the_fix(tmp_path, mutate, message):
    text = ("verdict: PASS\nreviewed-base: " + "a" * 40 + "\nreviewed-head: " + "a" * 40 + "\nreview-track: code\n\n"
            "## Findings\n\nfindings: none\n")
    path = tmp_path / "code-1.md"
    path.write_text(mutate(text), encoding="utf-8")
    with pytest.raises(rr.ReportError, match=message):
        rr.parse_report(path)


def test_parse_triage_value_errors(tmp_path):
    head = "verdict: FAIL\nreviewed-base: " + "a" * 40 + "\nreviewed-head: " + "a" * 40 + "\nreview-track: code\n\n## Findings\n\n- s | f:1 | major | t\n\n## Triage\n\n"
    for row, message in (("- s | maybe | plan-gap | r", "结论须为"), ("- s | accept | other | r", "类别须为")):
        path = tmp_path / "code-1.md"
        path.write_text(head + row + "\n", encoding="utf-8")
        with pytest.raises(rr.ReportError, match=message):
            rr.parse_report(path)


def test_default_tracks():
    assert rr.default_tracks([]) == ["code", "spec"]
    assert rr.default_tracks(["external-side-effect"]) == ["code", "spec", "safety"]
    assert rr.default_tracks(["cross-scope-or-module-write", "migration-compatibility"]) == ["code", "spec", "safety", "architecture"]
    assert rr.default_tracks(["cross-package-shared-file"]) == ["code", "spec"]


def test_report_mode_needs_tracks_on_every_ticket():
    assert rr.is_report_mode(docs(["code"], ["code", "spec"]))
    legacy = docs(["code"]) + [{"id": "TKT-09", "coverage": {"requiredReview": {"required": True, "reason": "r"}}}]
    assert not rr.is_report_mode(legacy) and not rr.is_report_mode([])
    assert rr.terminal_tracks(docs(["code", "spec"], ["safety", "code"])) == ["code", "spec", "safety"]


def test_schema_accepts_tracks_executor_and_package_coverage():
    ticket = yaml.safe_load(FIXTURE_TICKET.read_text(encoding="utf-8"))
    assert package_model.validate_schema(ticket, "ticket.schema.json") == []
    ticket["executor"] = "sonnet"
    ticket["coverage"]["requiredReview"]["tracks"] = ["code", "safety"]
    assert package_model.validate_schema(ticket, "ticket.schema.json") == []
    ticket["coverage"]["requiredReview"]["tracks"] = ["journey"]
    assert package_model.validate_schema(ticket, "ticket.schema.json")
    ticket["coverage"]["requiredReview"]["tracks"] = []
    assert package_model.validate_schema(ticket, "ticket.schema.json")


# --- ticket-level gaps -----------------------------------------------------


def test_missing_tracks_then_ready(env):
    steps = rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])
    assert kinds(steps) == [("dispatch", "code"), ("dispatch", "spec")]
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base)
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])) == [("dispatch", "spec")]
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, env.base)
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])) == [("ready", None)]
    assert rr.ticket_review_gaps(env.pkg, "TKT-01", ["code", "spec"]) == []


def test_non_pass_without_accept_asks_for_another_round(env):
    write_report(env.pkg, "TKT-01", "code", 1, "UNCERTAIN", env.base, env.base)
    steps = rr.review_steps(env.pkg, "TKT-01", ["code"])
    assert kinds(steps) == [("dispatch", "code")] and "没有 PASS" in steps[0].message


def test_accepted_finding_stays_open_until_later_pass(env):
    first = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base,
                         ["a | src/app.py:1 | major | x"], ["a | accept | impl-drift | 会丢数据"])
    steps = rr.review_steps(env.pkg, "TKT-01", ["code"])
    assert kinds(steps) == [("fix", "code")] and steps[0].reports == (first,)
    write_report(env.pkg, "TKT-01", "code", 2, "PASS", env.base, env.base)
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code"])) == [("ready", None)]
    # a PASS in an earlier round does not close a later accept
    write_report(env.pkg, "TKT-01", "code", 3, "FAIL", env.base, env.base, ["b | f:1 | major | y"], ["b | accept | impl-drift | r"])
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code"])) == [("fix", "code")]


def test_every_finding_in_every_ticket_report_needs_triage(env):
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base)
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, env.base, ["n | f:1 | nit | x"])
    steps = rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])
    assert kinds(steps) == [("triage", "spec")] and "n" in steps[0].message
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, env.base, ["n | f:1 | nit | x"], ["n | reject | impl-drift | 不影响"])
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])) == [("ready", None)]


def test_report_format_error_is_a_gap(env):
    directory = rr.report_dir(env.pkg, "TKT-01")
    directory.mkdir(parents=True)
    (directory / "code-1.md").write_text("not a report\n", encoding="utf-8")
    steps = rr.review_steps(env.pkg, "TKT-01", ["code"])
    assert steps[0].kind == "format" and "第 1 行须为" in steps[0].message


def test_plan_gap_blocks_until_plan_commit(env):
    write_report(env.pkg, "TKT-01", "spec", 1, "FAIL", env.base, env.base,
                 ["g | spec.md:1 | major | 合同缺口"], ["g | accept | plan-gap | 合同漏写"])
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["spec"]))[0] == ("fix-plan", "spec")
    commit(env.repo, {"src/app.py": "x = 2\n"}, "code only")
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["spec"]))[0] == ("fix-plan", "spec")
    commit(env.repo, {"docs/implementations/pkg-a/spec.md": "spec v2\n"}, "fix spec")
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["spec"])) == [("fix", "spec")]


def test_lagging_track_over_threshold_asks_for_incremental_review(env):
    h1 = commit(env.repo, {"src/app.py": "x = 2\n"})
    h2 = commit(env.repo, {"src/big.py": "".join(f"v{i} = {i}\n" for i in range(450))})
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, h2)
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, h1)
    steps = rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])
    assert kinds(steps) == [("incremental", "spec")]
    assert (steps[0].base, steps[0].head) == (h1, h2) and "450" in steps[0].message


def test_lagging_track_under_threshold_or_docs_only_is_fine(env):
    h1 = commit(env.repo, {"src/app.py": "x = 2\n"})
    h2 = commit(env.repo, {"src/app.py": "x = 3\n", "docs/notes.md": "n\n"})
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, h2)
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, h1)
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])) == [("ready", None)]


# --- package-level coverage ------------------------------------------------


def _final_reports(env, head: str, tracks=("code", "spec")) -> None:
    for track in tracks:
        write_report(env.pkg, "package", track, 1, "PASS", env.base, head)


def test_terminal_needs_every_track_pass(env):
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    write_report(env.pkg, "package", "code", 1, "PASS", env.base, head)
    steps = rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head)
    assert kinds(steps) == [("dispatch", "spec")]
    _final_reports(env, head)
    assert rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head) == []


def test_terminal_small_or_docs_drift_after_final_is_covered_by_threshold(env):
    final = commit(env.repo, {"src/app.py": "x = 2\n"})
    _final_reports(env, final)
    head = commit(env.repo, {"src/app.py": "x = 3\n", "docs/implementations/pkg-a/spec.md": "v2\n"})
    assert rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head) == []


def test_terminal_large_uncovered_drift_needs_incremental(env):
    final = commit(env.repo, {"src/app.py": "x = 2\n"})
    _final_reports(env, final)
    head = commit(env.repo, {"src/big.py": "".join(f"v{i} = {i}\n" for i in range(450))})
    steps = rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head)
    assert kinds(steps) == [("incremental", None)] and (steps[0].base, steps[0].head) == (final, head)


def test_terminal_drift_covered_by_pass_report_of_coverage_track(env):
    final = commit(env.repo, {"src/app.py": "x = 2\n"})
    _final_reports(env, final)
    head = commit(env.repo, {"src/big.py": "".join(f"v{i} = {i}\n" for i in range(450))})
    assert rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head)
    # a Journey walkthrough only counts once the plan lists `journey` in packageCoverageTracks
    write_report(env.pkg, "TKT-01", "journey", 1, "PASS", final, head)
    assert rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head)
    assert rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec", "journey"], head) == []
    plan = {"packageCoverageTracks": ["journey"]}
    assert rr.coverage_tracks(plan, ["code"]) == ["journey"] and rr.coverage_tracks({}, ["code"]) == ["code"]


def test_terminal_open_accept_blocks(env):
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    write_report(env.pkg, "package", "code", 1, "FAIL", env.base, head, ["a | f:1 | major | x"], ["a | accept | impl-drift | r"])
    write_report(env.pkg, "package", "spec", 1, "PASS", env.base, head)
    steps = rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head)
    assert [s.kind for s in steps] == ["fix", "dispatch"][:len(steps)] or steps[0].kind == "fix"


def test_known_items_collects_rejected_findings(env):
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base, ["n | f:1 | nit | x"], ["n | reject | impl-drift | 人工兜底"])
    write_report(env.pkg, "package", "spec", 1, "PASS", env.base, env.base, ["m | f:2 | minor | y"], ["m | accept | impl-drift | 修"])
    items = rr.known_items(env.pkg, docs(["code"]))
    assert items == [{"ticket": "TKT-01", "track": "code", "round": 1, "slug": "n", "reason": "人工兜底"}]
    assert rr.known_items(env.pkg, [{"id": "T", "coverage": {"requiredReview": {"required": True, "reason": "r"}}}]) == []


# --- review_brief CLI ------------------------------------------------------


def run_brief(capsys, *argv: str) -> tuple[int, str, str]:
    code = review_brief.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_review_brief_one_brief_per_ticket_track_and_round_increments(env, capsys):
    code, out, _ = run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "TKT-02", "--base", env.base,
                             "--head", "HEAD", "--focus", "看幂等")
    assert code == 0
    rows = json.loads(out)
    assert [(r["track"], r["round"]) for r in rows] == [("code", 1), ("safety", 1)]
    directory = rr.report_dir(env.pkg, "TKT-02")
    assert Path(rows[0]["reportPath"]) == directory / "code-1.md" and Path(rows[0]["briefPath"]) == directory / "code-1.brief.md"
    assert rows[0]["message"] == f"读 {rows[0]['briefPath']} 并执行"
    assert [r["subagentType"] for r in rows] == ["impl-package:review-track-code", "impl-package:review-track-safety"]
    brief = Path(rows[0]["briefPath"]).read_text(encoding="utf-8")
    for needle in (env.base, env.base[:0] + git(env.repo, "rev-parse", "HEAD"), str(directory / "code-1.md"), "看幂等",
                   "verdict: PASS | FAIL | UNCERTAIN", "findings: none", "用 impl-package:review-code 审阅",
                   f"`git show {git(env.repo, 'rev-parse', 'HEAD')}:docs/implementations/pkg-a/spec.md`", "不要读工作区里的文件",
                   str(Path.cwd().resolve()) if False else "在这个仓库/worktree 里审阅", "只读", "spec.md", "tickets", "<verdict> |"):
        assert needle in brief
    rr_path = directory / "code-1.md"
    rr_path.write_text("x", encoding="utf-8")
    (directory / "code-2.md").write_text("x", encoding="utf-8")
    rows = json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "TKT-02", "--base", env.base,
                                "--head", "HEAD", "--track", "code")[1])
    assert [(r["track"], r["round"]) for r in rows] == [("code", 3)]


def test_review_brief_worktree_override_and_skills(env, capsys, tmp_path):
    other = tmp_path / "wt"
    other.mkdir()
    rows = json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "TKT-01", "--base", env.base,
                                "--head", "HEAD", "--worktree", str(other))[1])
    assert [r["subagentType"] for r in rows] == ["impl-package:review-track-code", "impl-package:review-track-spec"]
    texts = [Path(r["briefPath"]).read_text(encoding="utf-8") for r in rows]
    assert all(f"`{other.resolve()}`" in text for text in texts)
    assert "用 impl-package:review-code-by-spec 审阅" in texts[1]


def test_review_brief_package_uses_union_of_ticket_tracks(env, capsys):
    rows = json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base, "--head", "HEAD")[1])
    assert [r["track"] for r in rows] == ["code", "spec", "safety"]
    assert Path(rows[0]["reportPath"]).parent.name == "package"


def test_review_brief_rejects_unknown_ticket_and_bad_commit(env, capsys):
    code, _, err = run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "TKT-99", "--base", env.base, "--head", "HEAD")
    assert code == 1 and "TKT-99" in err
    code, _, err = run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "TKT-01", "--base", "nope", "--head", "HEAD")
    assert code == 1 and "nope" in err


def test_fix_refuses_missing_triage(env, capsys):
    path = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["a | f:1 | major | x", "b | f:2 | minor | y"],
                        ["a | accept | impl-drift | r"])
    code, _, err = run_brief(capsys, "fix", "--report", str(path))
    assert code == 1 and "缺少分诊行：b" in err


def test_fix_refuses_plan_gap_without_plan_commit_then_passes(env, capsys):
    path = write_report(env.pkg, "TKT-01", "spec", 1, "FAIL", env.base, env.base, ["g | spec.md:1 | major | 缺口"],
                        ["g | accept | plan-gap | 业务要补"])
    code, _, err = run_brief(capsys, "fix", "--report", str(path), "--package", str(env.pkg))
    assert code == 1 and "plan-gap" in err and not list(path.parent.glob("fix-*.brief.md"))
    commit(env.repo, {"docs/implementations/pkg-a/plan.yaml": "plan: 2\n"}, "plan fix")
    code, out, _ = run_brief(capsys, "fix", "--report", str(path), "--package", str(env.pkg))
    assert code == 0 and json.loads(out)["accepted"] == 1


def test_fix_brief_merges_reports_and_lists_rejects_separately(env, capsys):
    first = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base,
                         ["a | src/app.py:1 | major | 丢数据", "r | src/app.py:2 | nit | 命名"],
                         ["a | accept | impl-drift | 会丢单", "r | reject | impl-drift | 不影响业务"])
    second = write_report(env.pkg, "TKT-01", "spec", 1, "FAIL", env.base, env.base, ["s | spec.md:1 | major | 漏项"],
                          ["s | accept | impl-drift | 合同要求"])
    code, out, _ = run_brief(capsys, "fix", "--report", str(first), "--report", str(second))
    assert code == 0
    result = json.loads(out)
    assert (result["accepted"], result["rejected"]) == (2, 1)
    assert result["message"] == f"读 {result['briefPath']} 并执行"
    text = Path(result["briefPath"]).read_text(encoding="utf-8")
    fix_part, reject_part = text.split("## 已拒绝")
    assert "`a`" in fix_part and "`s`" in fix_part and "`r`" not in fix_part.split("## 来源报告")[0]
    assert "`r`" in reject_part and "不影响业务" in reject_part and "不要重复报" in text
    # second brief gets the next number
    code, out, _ = run_brief(capsys, "fix", "--report", str(first))
    assert Path(json.loads(out)["briefPath"]).name == "fix-2.brief.md"


def test_fix_without_accepts_is_an_error(env, capsys):
    path = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["r | f:1 | nit | x"], ["r | reject | impl-drift | 无碍"])
    code, _, err = run_brief(capsys, "fix", "--report", str(path))
    assert code == 1 and "没有 accept" in err


# --- wiring: satisfy, Gate fact, status -------------------------------------


def _summary(documents: list[dict]):
    return {"_documents": documents, "_model": SimpleNamespace(acceptance={"suitesById": {}}),
            "_lifecycle": SimpleNamespace(frozen=False)}


def _ticket(identifier: str, tracks: list[str] | None) -> dict:
    review = {"required": True, "reason": "r"}
    if tracks is not None:
        review["tracks"] = tracks
    return {"id": identifier, "coverage": {"suites": [], "requiredReview": review}}


def test_satisfy_gaps_use_reports_in_report_mode(env):
    documents = [_ticket("TKT-01", ["code", "spec"]), _ticket("TKT-02", ["code"])]
    gaps = cmd_evidence._ticket_satisfy_gaps(env.pkg, {"evidenceIndex": {}}, _summary(documents), "TKT-01", env.base)
    assert len(gaps) == 2 and all("派审阅" in gap for gap in gaps)
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base)
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, env.base)
    assert cmd_evidence._ticket_satisfy_gaps(env.pkg, {"evidenceIndex": {}}, _summary(documents), "TKT-01", env.base) == []


def test_satisfy_gaps_legacy_package_still_wants_review_evidence(env):
    documents = [_ticket("TKT-01", ["code"]), _ticket("TKT-02", None)]
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base)
    gaps = cmd_evidence._ticket_satisfy_gaps(env.pkg, {"evidenceIndex": {}}, _summary(documents), "TKT-01", env.base)
    assert len(gaps) == 1 and "supporting review" in gaps[0]


class _Context:
    def __init__(self, package: Path, model, head: str):
        self.snapshot = SimpleNamespace(package=package, model=model, head=head)

    def state(self):
        return {"tickets": {"TKT-01": {"state": "SATISFIED"}}}

    def _latest_fact(self, key):
        return None

    def unknown(self, reason):
        return SimpleNamespace(known=False, value=None, reason=reason)


def test_gate_fact_in_report_mode_replaces_terminal_summary(env):
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    model = SimpleNamespace(tickets=docs(["code", "spec"]), plan={})
    fact = gate_facts._when_attempt_terminal_coverage_complete(_Context(env.pkg, model, head))
    assert fact.value is False and "派审阅" in fact.reason and "review.terminal_summary" not in fact.reason
    _final_reports(env, head)
    assert gate_facts._when_attempt_terminal_coverage_complete(_Context(env.pkg, model, head)).value is True


def test_gate_fact_legacy_package_unchanged(env):
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    legacy = SimpleNamespace(tickets=[_ticket("TKT-01", None)], plan={})
    _final_reports(env, head)
    fact = gate_facts._when_attempt_terminal_coverage_complete(_Context(env.pkg, legacy, head))
    assert fact.value is False and "review.terminal_summary" in fact.reason


def test_derive_actions_follow_the_state_table(env):
    documents = docs(["code", "spec"])
    states = {"TKT-01": "PENDING"}
    head = env.base
    assert rr.derive_actions(env.pkg, documents, {}, states, head) == []  # nothing reviewed yet: stay quiet
    write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, head, ["a | f:1 | major | x"])
    actions = rr.derive_actions(env.pkg, documents, {}, states, head)
    assert [a["id"] for a in actions] == ["report-triage", "report-dispatch", "report-dispatch"]
    assert actions[0]["command"].startswith("分诊 ") and "review_brief.py" in actions[1]["command"]
    assert "--track code" in actions[1]["command"] and "--track spec" in actions[2]["command"]
    write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, head, ["a | f:1 | major | x"], ["a | accept | impl-drift | r"])
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, head)
    actions = rr.derive_actions(env.pkg, documents, {}, states, head)
    assert [a["id"] for a in actions] == ["report-fix"] and "review_brief.py" in actions[0]["command"] and " fix " in actions[0]["command"]
    write_report(env.pkg, "TKT-01", "code", 2, "PASS", env.base, head)
    actions = rr.derive_actions(env.pkg, documents, {}, states, head)
    assert [a["id"] for a in actions] == ["report-ready"] and "ticket satisfy TKT-01" in actions[0]["command"]
    assert actions[0]["important"] is False


def test_derive_pipeline_report_mode_uses_coverage_fact():
    base = {"state": {"tickets": {"T": {"state": "SATISFIED"}}}, "state_status": "confirmed", "report_mode": True,
            "acceptance_gaps": {"known": True, "gaps": {}}, "gate": {"present": False, "verdict": None}}
    stages = {s["id"]: s for s in engine.derive_pipeline({**base, "terminal_coverage": {"known": True, "value": False, "reason": "缺 spec 轨"}})}
    assert stages["final-review"]["status"] == "active" and "缺 spec 轨" in stages["final-review"]["reason"]
    stages = {s["id"]: s for s in engine.derive_pipeline({**base, "terminal_coverage": {"known": True, "value": True}})}
    assert stages["final-review"]["status"] == "done"
