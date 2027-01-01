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
                 findings: list[str] | None = None, triage: list[str] | None = None, confirm: bool = False,
                 coverage: str | None = None, executor: str | None = None) -> Path:
    directory = rr.report_dir(pkg, ticket)
    directory.mkdir(parents=True, exist_ok=True)
    body = [f"verdict: {verdict}", f"reviewed-base: {base}", f"reviewed-head: {head}", f"review-track: {track}"]
    body += [f"{key}: {value}" for key, value in (("coverage", coverage), ("executor", executor)) if value]
    body += ["", "## Findings", ""]
    body += [f"- {item}" for item in findings] if findings else ["findings: none"]
    if triage is not None:
        body += ["", "## Triage", ""] + [f"- {item}" for item in triage]
    path = directory / f"{track}{'-confirm' if confirm else ''}-{number}.md"
    path.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")
    return path


def set_plan(env, **fields) -> None:
    (env.pkg / "plan.yaml").write_text(yaml.safe_dump({"plan": 1, **fields}), encoding="utf-8")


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
    assert rr.terminal_tracks(docs(["code", "spec"], ["safety", "code"]), ROOT) == ["code", "spec", "safety"]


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
        write_report(env.pkg, "package", track, 1, "PASS", env.base, head, confirm=True)


def test_terminal_needs_every_track_pass(env):
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    write_report(env.pkg, "package", "code", 1, "PASS", env.base, head, confirm=True)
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
    set_plan(env, reviewExecutors="inherit")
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
    set_plan(env, reviewExecutors="inherit")
    other = tmp_path / "wt"
    other.mkdir()
    rows = json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "TKT-01", "--base", env.base,
                                "--head", "HEAD", "--worktree", str(other))[1])
    assert [r["subagentType"] for r in rows] == ["impl-package:review-track-code", "impl-package:review-track-spec"]
    texts = [Path(r["briefPath"]).read_text(encoding="utf-8") for r in rows]
    assert all(f"`{other.resolve()}`" in text for text in texts)
    assert "用 impl-package:review-code-by-spec 审阅" in texts[1]


def test_review_brief_package_uses_union_of_ticket_tracks(env, capsys):
    set_plan(env, reviewExecutors="inherit")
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
                        ["g | accept | plan-gap | new | 业务要补"])
    code, _, err = run_brief(capsys, "fix", "--report", str(path), "--package", str(env.pkg))
    assert code == 1 and "plan-gap" in err and not list(path.parent.glob("fix-*.brief.md"))
    commit(env.repo, {"docs/implementations/pkg-a/plan.yaml": "plan: 2\n"}, "plan fix")
    code, out, _ = run_brief(capsys, "fix", "--report", str(path), "--package", str(env.pkg))
    assert code == 0 and json.loads(out)["accepted"] == 1


def test_fix_brief_merges_reports_and_lists_rejects_separately(env, capsys):
    first = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base,
                         ["a | src/app.py:1 | major | 丢数据", "r | src/app.py:2 | nit | 命名"],
                         ["a | accept | impl-drift | new | 会丢单", "r | reject | impl-drift | 不影响业务"])
    second = write_report(env.pkg, "TKT-01", "spec", 1, "FAIL", env.base, env.base, ["s | spec.md:1 | major | 漏项"],
                          ["s | accept | impl-drift | new | 合同要求"])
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


# --- record -----------------------------------------------------------------


def report_text(base: str, head: str, verdict: str = "PASS", findings: str = "findings: none", track: str = "code") -> str:
    return (f"verdict: {verdict}\nreviewed-base: {base}\nreviewed-head: {head}\nreview-track: {track}\ncoverage: full\n\n"
            f"## Findings\n\n{findings}\n")


def record(capsys, env, tmp_path, report: Path, body: str) -> tuple[int, str, str]:
    source = tmp_path / "reply.txt"
    source.write_text(body, encoding="utf-8")
    return run_brief(capsys, "record", "--report", str(report), "--from", str(source), "--package", str(env.pkg))


def test_record_saves_fenced_reply_and_prints_next_step(env, capsys, tmp_path):
    directory = rr.report_dir(env.pkg, "TKT-01")
    directory.mkdir(parents=True)
    body = "\n```text\n" + report_text(env.base, env.base, "FAIL", "- a | f:1 | major | x") + "```\n\n"
    code, out, err = record(capsys, env, tmp_path, directory / "code-1.md", body)
    assert code == 0, err
    result = json.loads(out)
    assert result["next"]["kind"] == "triage" and str(directory / "code-1.md") in result["next"]["command"]
    assert (directory / "code-1.md").read_text(encoding="utf-8").startswith("verdict: FAIL\n")


def test_record_reads_stdin(env, capsys, monkeypatch):
    directory = rr.report_dir(env.pkg, "TKT-01")
    directory.mkdir(parents=True)
    body = report_text(env.base, env.base).encode("utf-8")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=SimpleNamespace(read=lambda: body)))
    code, out, err = run_brief(capsys, "record", "--report", str(directory / "code-1.md"), "--package", str(env.pkg))
    assert code == 0, err
    result = json.loads(out)
    assert result["next"]["kind"] == "dispatch" and "--track spec" in result["next"]["command"]


def test_record_refuses_bad_format_existing_target_and_bad_name(env, capsys, tmp_path):
    directory = rr.report_dir(env.pkg, "TKT-01")
    directory.mkdir(parents=True)
    bad = report_text(env.base, env.base, "FAIL", "- only | two")
    code, _, err = record(capsys, env, tmp_path, directory / "code-1.md", bad)
    assert code == 1 and "第 9 行：finding 行须为 `- <slug> | <文件:行>" in err and not (directory / "code-1.md").exists()
    good = report_text(env.base, env.base)
    for name in ("notes.md", "journey-confirm-1.md"):
        assert record(capsys, env, tmp_path, directory / name, good)[0] == 1 and not (directory / name).exists()
    assert record(capsys, env, tmp_path, tmp_path / "code-1.md", good)[0] == 1 and not (tmp_path / "code-1.md").exists()
    existing = write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base)
    before = existing.read_bytes()
    code, _, err = record(capsys, env, tmp_path, existing, good)
    assert code == 1 and "已存在" in err and existing.read_bytes() == before


def test_parse_errors_name_the_line(env):
    path = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["a | f:1 | major | x"],
                        ["a | accept | impl-drift | recur:b | r"])
    with pytest.raises(rr.ReportError, match="第 12 行：复发栏须为"):
        rr.parse_report(path)
    path = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["a | f:1 | major | x"],
                        ["a | accept | impl-drift | new"])
    with pytest.raises(rr.ReportError, match="第 12 行：triage 行须为"):
        rr.parse_report(path)


# --- confirm group ----------------------------------------------------------


def test_plan_gap_needs_a_confirm_group_and_another_after_a_second_gap(env):
    tracks = ["code", "spec"]
    gap = ["g | spec.md:1 | major | 缺口"], ["g | accept | plan-gap | new | 合同漏写"]
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base)
    write_report(env.pkg, "TKT-01", "spec", 1, "FAIL", env.base, env.base, *gap)
    # fix pending: not yet time for a confirm group
    assert "confirm" not in [s.kind for s in rr.review_steps(env.pkg, "TKT-01", tracks)]
    head = commit(env.repo, {"docs/implementations/pkg-a/spec.md": "v2\n"})
    write_report(env.pkg, "TKT-01", "spec", 2, "PASS", env.base, head)
    steps = rr.review_steps(env.pkg, "TKT-01", tracks)
    assert kinds(steps) == [("confirm", None)] and "code, spec" in steps[0].message and steps[0].base == env.base
    assert rr.ticket_review_gaps(env.pkg, "TKT-01", tracks)
    # a confirm report at the plan-gap's own reviewed-head does not count
    write_report(env.pkg, "TKT-01", "code", 2, "PASS", env.base, env.base, confirm=True)
    assert "code, spec" in rr.review_steps(env.pkg, "TKT-01", tracks)[0].message
    write_report(env.pkg, "TKT-01", "code", 3, "PASS", env.base, head, confirm=True)
    write_report(env.pkg, "TKT-01", "spec", 3, "UNCERTAIN", env.base, head, confirm=True)
    assert "的 spec 轨缺确认组" in rr.review_steps(env.pkg, "TKT-01", tracks)[0].message
    write_report(env.pkg, "TKT-01", "spec", 4, "FAIL", env.base, head, *gap, confirm=True)
    head2 = commit(env.repo, {"docs/implementations/pkg-a/spec.md": "v3\n"})
    write_report(env.pkg, "TKT-01", "spec", 5, "PASS", env.base, head2)
    steps = rr.review_steps(env.pkg, "TKT-01", tracks)
    assert kinds(steps) == [("confirm", None)] and head[:9] in steps[0].message
    for track, number in (("code", 4), ("spec", 6)):
        write_report(env.pkg, "TKT-01", track, number, "PASS", env.base, head2, confirm=True)
    assert kinds(rr.review_steps(env.pkg, "TKT-01", tracks)) == [("ready", None)]


def test_package_always_needs_a_confirm_group(env, capsys):
    set_plan(env, reviewExecutors="inherit")
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    tracks = ["code", "spec"]
    assert [s.kind for s in rr.terminal_steps(env.pkg, tracks, tracks, head)] == ["dispatch", "dispatch"]
    for track in tracks:
        write_report(env.pkg, "package", track, 1, "PASS", env.base, head, executor="inherit")
    assert [s.kind for s in rr.terminal_steps(env.pkg, tracks, tracks, head)] == ["confirm"]
    action = rr.next_action(env.pkg, "package", docs(tracks), {}, head)
    assert f"--base {env.base} --head {head} --confirm" in action["command"] and "--track" not in action["command"]
    rows = json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base,
                                "--head", "HEAD", "--confirm")[1])
    assert [Path(r["reportPath"]).name for r in rows] == ["code-confirm-2.md", "spec-confirm-2.md", "safety-confirm-1.md"]
    brief = Path(rows[0]["briefPath"]).read_text(encoding="utf-8")
    assert "你是全新确认组，不读本包已有的审阅报告和修复简报" in brief
    for needle in ("一次审完整个范围", "跨模块边界 > 安全面 > 实现细节", "从 `verdict:` 行起"):
        assert needle in brief
    for track in tracks:
        write_report(env.pkg, "package", track, 2, "PASS", env.base, head, confirm=True, executor="inherit")
    assert rr.terminal_steps(env.pkg, tracks, tracks, head) == []


# --- recurrence -------------------------------------------------------------


def test_recurs_must_name_an_earlier_finding_and_gets_its_own_fix_section(env, capsys):
    write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["a | f:1 | major | x"], ["a | accept | impl-drift | new | r"])
    path = write_report(env.pkg, "TKT-01", "code", 2, "FAIL", env.base, env.base, ["b | f:2 | major | y"],
                        ["b | accept | impl-drift | recurs:ghost | r"])
    assert rr.review_steps(env.pkg, "TKT-01", ["code"])[0].kind == "format"
    code, _, err = run_brief(capsys, "fix", "--report", str(path), "--package", str(env.pkg))
    assert code == 1 and "recurs:ghost" in err and "第 12 行" in err
    path = write_report(env.pkg, "TKT-01", "code", 2, "FAIL", env.base, env.base, ["b | f:2 | major | y"],
                        ["b | accept | impl-drift | recurs:a | r"])
    code, out, err = run_brief(capsys, "fix", "--report", str(path), "--package", str(env.pkg))
    assert code == 0, err
    brief = Path(json.loads(out)["briefPath"]).read_text(encoding="utf-8")
    assert "## 同类问题复发" in brief and "须从根上收窄，不只修这一处" in brief and "复发自 `a`" in brief
    assert "## 要修的" not in brief


def test_recurs_across_tracks_needs_an_older_reviewed_head(env):
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, env.base, ["a | f:1 | nit | x"], ["a | reject | impl-drift | new | r"])
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    for reviewed, expected in ((env.base, 1), (head, 0)):
        path = write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, reviewed, ["b | f:2 | nit | y"],
                            ["b | reject | impl-drift | recurs:a | r"])
        assert len(rr.recurrence_errors(rr.parse_report(path), rr.load_reports(path.parent)[0], lambda: env.repo)) == expected


def test_fix_refuses_triage_without_recurrence_column(env, capsys):
    path = write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["a | f:1 | major | x"],
                        ["a | accept | impl-drift | 理由 | 带竖线"])
    assert rr.parse_report(path).triage["a"].recurrence is None
    code, _, err = run_brief(capsys, "fix", "--report", str(path))
    assert code == 1 and "缺复发栏" in err and "new|recurs:<之前的slug>" in err


# --- semantic ---------------------------------------------------------------


def test_journeys_make_semantic_a_terminal_track(env, capsys):
    documents = docs(["code", "spec"])
    (env.pkg / "acceptance.yaml").write_text("journeys: []\n", encoding="utf-8")
    assert rr.terminal_tracks(documents, env.pkg) == ["code", "spec"]
    (env.pkg / "acceptance.yaml").write_text("journeys:\n- id: J1\n", encoding="utf-8")
    tracks = rr.terminal_tracks(documents, env.pkg)
    assert tracks == ["code", "spec", "semantic"] and rr.coverage_tracks({}, tracks) == ["code", "spec"]
    head = git(env.repo, "rev-parse", "HEAD")
    _final_reports(env, head)
    assert rr.terminal_gaps(env.pkg, documents, {}, head) == [f"package 的 semantic 轨没有审阅报告；派审阅"]
    write_report(env.pkg, "package", "semantic", 1, "PASS", env.base, head)
    assert rr.terminal_gaps(env.pkg, documents, {}, head) == []  # no confirm group for semantic
    set_plan(env, reviewExecutors="inherit")
    rows = json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base, "--head", "HEAD")[1])
    assert [r["track"] for r in rows] == ["code", "spec", "safety"]  # semantic is dispatched on its own
    assert run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base, "--head", "HEAD",
                     "--track", "semantic")[0] == 1  # needs --screenshots
    rows = json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base, "--head", "HEAD",
                                "--confirm")[1])
    assert [r["track"] for r in rows] == ["code", "spec", "safety"]
    code, _, err = run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base, "--head", "HEAD",
                             "--track", "semantic", "--confirm")
    assert code == 1 and "--confirm" in err


def test_semantic_brief_reads_no_code_and_needs_screenshots():
    import importlib.util, pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "plugin-marketplace/plugins/impl-package/skills/do-review/scripts/review_brief.py"
    spec = importlib.util.spec_from_file_location("review_brief_semantic", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    text = module._semantic_brief(pathlib.Path("pkg"), "package", "a" * 40, "b" * 40, pathlib.Path("semantic-1.md"),
                                  ["`git show x:spec.md`"], None, ["J1"], "out/qa/shots")
    assert "semantic-reviewer.md" in text and "不读代码" in text and "git diff" not in text
    assert "review-track: semantic" in text and "out/qa/shots" in text and "J1" in text


# --- executors, terminal base, coverage --------------------------------------

EXECUTORS = {"default": {"code": "terra-high", "spec": "sol-high", "safety": "sol-high"}, "terminal": {"code": "sol-xhigh"}}


def brief_rows(capsys, env, ticket: str, *extra: str) -> list[dict]:
    code, out, err = run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", ticket, "--head", "HEAD", *extra)
    assert code == 0, err
    return json.loads(out)


def test_executor_per_level_with_fallback_and_agent_dispatch(env, capsys, tmp_path, monkeypatch):
    config = tmp_path / "claude"
    (config / "agents").mkdir(parents=True)
    (config / "agents" / "magpie-sol-xhigh.md").write_text("x", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    set_plan(env, reviewExecutors=EXECUTORS)
    rows = brief_rows(capsys, env, "TKT-01", "--base", env.base)
    assert [(r["model"], r["subagentType"], r.get("dispatch")) for r in rows] == [
        ("terra-high", None, "cli"), ("sol-high", None, "cli")]
    rows = brief_rows(capsys, env, "package", "--base", env.base)
    assert [(r["track"], r["model"], r["subagentType"]) for r in rows] == [
        ("code", "sol-xhigh", "magpie-sol-xhigh"), ("spec", "sol-high", None), ("safety", "sol-high", None)]
    assert "dispatch" not in rows[0]
    brief = Path(rows[0]["briefPath"]).read_text(encoding="utf-8")
    for needle in ("执行模型：sol-xhigh", "executor: sol-xhigh", "coverage: full | partial", "用 impl-package:review-code 审阅"):
        assert needle in brief


def test_executor_inherit_keeps_review_track_agent(env, capsys):
    set_plan(env, reviewExecutors="inherit")
    rows = brief_rows(capsys, env, "TKT-01", "--base", env.base)
    assert [(r["model"], r["subagentType"]) for r in rows] == [
        ("inherit", "impl-package:review-track-code"), ("inherit", "impl-package:review-track-spec")]
    assert "executor: inherit" in Path(rows[0]["briefPath"]).read_text(encoding="utf-8")


def test_review_brief_requires_executors(env, capsys):
    args = ("review", "--package", str(env.pkg), "--ticket", "TKT-01", "--base", env.base, "--head", "HEAD")
    code, _, err = run_brief(capsys, *args)
    assert code == 1 and "reviewExecutors.default 下补 code, spec" in err and "inherit" in err
    set_plan(env, reviewExecutors={"default": {"code": "sol-high"}})
    code, _, err = run_brief(capsys, *args)
    assert code == 1 and "下补 spec。" in err and not list(rr.report_dir(env.pkg, "TKT-01").glob("*.md"))


def test_wrong_or_missing_executor_is_not_a_pass(env):
    set_plan(env, reviewExecutors=EXECUTORS)
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", env.base, env.base, executor="sol-high")
    write_report(env.pkg, "TKT-01", "spec", 1, "PASS", env.base, env.base)
    steps = rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])
    assert kinds(steps) == [("dispatch", "code"), ("dispatch", "spec")]
    assert "期望执行模型 terra-high，实际 sol-high" in steps[0].message and "缺 executor 行" in steps[1].message
    write_report(env.pkg, "TKT-01", "code", 2, "PASS", env.base, env.base, executor="terra-high")
    write_report(env.pkg, "TKT-01", "spec", 2, "PASS", env.base, env.base, executor="sol-high")
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code", "spec"])) == [("ready", None)]
    write_report(env.pkg, "TKT-01", "journey", 1, "PASS", env.base, env.base)  # journey needs no executor
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["journey"])) == [("ready", None)]


def test_partial_report_satisfies_nothing(env):
    write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, ["a | f:1 | major | x"], ["a | accept | impl-drift | r"])
    write_report(env.pkg, "TKT-01", "code", 2, "PASS", env.base, env.base, coverage="partial")
    steps = rr.review_steps(env.pkg, "TKT-01", ["code"])
    assert kinds(steps) == [("fix", "code")] and "coverage: partial" in steps[0].message
    write_report(env.pkg, "package", "code", 1, "PASS", env.base, env.base, confirm=True, coverage="partial")
    assert kinds(rr.review_steps(env.pkg, "package", ["code"])) == [("dispatch", "code")]


def test_partial_report_covers_no_commits(env):
    final = commit(env.repo, {"src/app.py": "x = 2\n"})
    _final_reports(env, final)
    head = commit(env.repo, {"src/big.py": "".join(f"v{i} = {i}\n" for i in range(450))})
    write_report(env.pkg, "TKT-01", "code", 1, "PASS", final, head, coverage="partial")
    assert kinds(rr.terminal_steps(env.pkg, ["code", "spec"], ["code", "spec"], head)) == [("incremental", None)]


def test_terminal_base_from_integration_branch(env, capsys):
    set_plan(env, reviewExecutors="inherit")
    args = ("review", "--package", str(env.pkg), "--ticket", "package", "--head", "HEAD")
    code, _, err = run_brief(capsys, *args)
    assert code == 1 and "integrationBranch" in err
    assert " --base " not in rr.next_action(env.pkg, "package", docs(["code"]), {}, env.base)["command"]
    git(env.repo, "branch", "develop", env.base)
    set_plan(env, reviewExecutors="inherit", integrationBranch="develop")
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    rows = brief_rows(capsys, env, "package")
    assert f"git diff {env.base}..{head}" in Path(rows[0]["briefPath"]).read_text(encoding="utf-8")
    assert f"--base {env.base} --head {head}" in rr.next_action(env.pkg, "package", docs(["code"]), {}, head)["command"]
    code, _, err = run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "TKT-01", "--head", "HEAD")
    assert code == 1 and "--base" in err


def test_record_requires_coverage_and_parser_rejects_bad_value(env, capsys, tmp_path):
    directory = rr.report_dir(env.pkg, "TKT-01")
    directory.mkdir(parents=True)
    target = directory / "code-1.md"
    good = report_text(env.base, env.base)
    code, _, err = record(capsys, env, tmp_path, target, good.replace("coverage: full\n", ""))
    assert code == 1 and "coverage" in err and not target.exists()
    code, _, err = record(capsys, env, tmp_path, target, good.replace(": full", ": full | partial"))
    assert code == 1 and "第 5 行" in err and not target.exists()


def test_schema_accepts_review_executors():
    plan = yaml.safe_load((FIXTURE_TICKET.parents[1] / "plan.yaml").read_text(encoding="utf-8"))
    for value in ("inherit", EXECUTORS):
        document = {**plan, "reviewExecutors": value, "integrationBranch": "develop"}
        assert package_model.validate_schema(document, "plan.schema.json") == []
    for value in ("sol-high", {"default": {"journey": "x"}}, {}):
        assert package_model.validate_schema({**plan, "reviewExecutors": value}, "plan.schema.json")


def test_terminal_base_prefers_remote_tracking_branch(env, capsys):
    git(env.repo, "branch", "develop", env.base)  # stale local integration branch
    newer = commit(env.repo, {"src/upstream.py": "u = 1\n"})
    git(env.repo, "update-ref", "refs/remotes/origin/develop", newer)
    set_plan(env, reviewExecutors="inherit", integrationBranch="develop")
    head = commit(env.repo, {"src/app.py": "x = 2\n"})
    rows = brief_rows(capsys, env, "package")
    assert f"git diff {newer}..{head}" in Path(rows[0]["briefPath"]).read_text(encoding="utf-8")
    assert f"--base {newer} " in rr.next_action(env.pkg, "package", docs(["code"]), {}, head)["command"]


# --- review scope: a PASS only counts for what it reviewed --------------------


def two_journeys(env) -> None:
    (env.pkg / "acceptance.yaml").write_text(yaml.safe_dump({"journeys": [{"id": "J1"}, {"id": "J2"}]}), encoding="utf-8")


def semantic(env, number: int, journeys: str | None, verdict: str, head: str | None = None, **fields) -> None:
    write_report(env.pkg, "package", "semantic", number, verdict, env.base, head or env.base, **fields)
    if journeys:
        (rr.report_dir(env.pkg, "package") / f"semantic-{number}.brief.md").write_text(
            f"## 复审对象\n- Journey：{journeys}\n", encoding="utf-8")


J1_OPEN = {"findings": ["bad-copy | J1-S2 | major | 文案错"], "triage": ["bad-copy | accept | impl-drift | new | 客户会看错"]}


def semantic_steps(env):
    return rr.review_steps(env.pkg, "package", ["semantic"])


def test_other_journey_pass_does_not_close_a_finding(env):
    two_journeys(env)
    semantic(env, 1, "J1", "FAIL", **J1_OPEN)
    semantic(env, 2, "J2", "PASS")
    assert kinds(semantic_steps(env)) == [("fix", "semantic")]


def test_semantic_needs_every_journey_passed(env):
    two_journeys(env)
    semantic(env, 1, "J1", "PASS")
    (step,) = semantic_steps(env)
    assert (step.kind, step.track) == ("dispatch", "semantic") and "J2" in step.message
    semantic(env, 2, "J2", "PASS")
    assert kinds(semantic_steps(env)) == [("ready", None)]


def test_pass_on_the_finding_journey_closes_it(env):
    two_journeys(env)
    semantic(env, 1, "J1, J2", "FAIL", **J1_OPEN)
    semantic(env, 2, "J1", "PASS")  # J1 fixed; J2 still has no PASS
    assert kinds(semantic_steps(env)) == [("dispatch", "semantic")]
    semantic(env, 3, "J2", "PASS")
    assert kinds(semantic_steps(env)) == [("ready", None)]


def test_reports_without_journey_scope_keep_package_wide_meaning(env):
    two_journeys(env)
    semantic(env, 1, None, "FAIL", **J1_OPEN)
    semantic(env, 2, None, "PASS")
    assert kinds(semantic_steps(env)) == [("ready", None)]


def test_pass_that_cannot_have_seen_the_fix_does_not_close(env):
    later = commit(env.repo, {"src/app.py": "x = 2\n"})
    open_finding = {"findings": ["bug | src/app.py:1 | major | x"], "triage": ["bug | accept | impl-drift | new | r"]}
    write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, later, **open_finding)
    write_report(env.pkg, "TKT-01", "code", 2, "PASS", env.base, env.base)  # older code
    write_report(env.pkg, "TKT-01", "code", 3, "PASS", env.base, later, confirm=True)  # never read the finding
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code"])) == [("fix", "code")]


def test_brief_records_journeys_and_lists_open_findings(env, capsys):
    two_journeys(env)
    args = ("review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base, "--head", env.base,
            "--worktree", str(env.repo), "--track", "semantic", "--screenshots", "out/shots")
    set_plan(env, reviewExecutors="inherit")
    first = json.loads(run_brief(capsys, *args)[1])
    assert "- Journey：J1, J2" in Path(first[0]["briefPath"]).read_text(encoding="utf-8")
    second = json.loads(run_brief(capsys, *args, "--journey", "J1")[1])
    assert second[0]["round"] == first[0]["round"] + 1  # a pending brief keeps its scope
    semantic(env, 1, None, "FAIL", **J1_OPEN)
    again = json.loads(run_brief(capsys, *args, "--journey", "J1")[1])
    assert "bad-copy" in Path(again[0]["briefPath"]).read_text(encoding="utf-8")
    assert run_brief(capsys, *args, "--journey", "J9")[0] == 1


def brief_for(env, ticket: str, capsys, *extra: str) -> dict:
    set_plan(env, reviewExecutors="inherit")
    return json.loads(run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", ticket, "--base", env.base,
                                "--head", env.base, "--worktree", str(env.repo), *extra)[1])[0]


def test_pass_briefed_before_a_finding_was_accepted_does_not_close_it(env, capsys):
    args = ("--track", "code")
    brief_for(env, "TKT-01", capsys, *args)  # becomes code-1
    (rr.report_dir(env.pkg, "TKT-01") / "code-1.md").write_text("x", encoding="utf-8")
    brief_for(env, "TKT-01", capsys, *args)  # code-2, dispatched while code-1 has not returned
    finding = {"findings": ["bug | src/app.py:1 | major | x"], "triage": ["bug | accept | impl-drift | new | r"]}
    write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, env.base, executor="inherit", **finding)
    write_report(env.pkg, "TKT-01", "code", 2, "PASS", env.base, env.base, executor="inherit")
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code"])) == [("fix", "code")]
    third = brief_for(env, "TKT-01", capsys, *args)
    assert "`bug`（code-1.md）" in Path(third["briefPath"]).read_text(encoding="utf-8")
    write_report(env.pkg, "TKT-01", "code", third["round"], "PASS", env.base, env.base, executor="inherit")
    assert kinds(rr.review_steps(env.pkg, "TKT-01", ["code"])) == [("ready", None)]


def test_unreadable_brief_is_reported_not_treated_as_package_wide(env):
    two_journeys(env)
    semantic(env, 1, "J1", "PASS")
    (rr.report_dir(env.pkg, "package") / "semantic-1.brief.md").write_bytes(b"\xff\xfe\xff")
    assert [step.kind for step in semantic_steps(env)][0] == "format"


def test_fix_brief_leaves_out_findings_already_closed(env, capsys):
    two_journeys(env)
    semantic(env, 1, "J1, J2", "FAIL", findings=["one | J1-S1 | major | a", "two | J2-S1 | major | b"],
             triage=["one | accept | impl-drift | new | r", "two | accept | impl-drift | new | r"])
    semantic(env, 2, "J1", "PASS")
    report = rr.report_dir(env.pkg, "package") / "semantic-1.md"
    out = json.loads(run_brief(capsys, "fix", "--package", str(env.pkg), "--report", str(report))[1])
    text = Path(out["briefPath"]).read_text(encoding="utf-8")
    assert "`two`" in text and "`one`" not in text and out["accepted"] == 1


BUG = {"findings": ["bug | src/app.py:1 | major | x"], "triage": ["bug | accept | impl-drift | new | r"]}


def code_steps(env):
    return kinds(rr.review_steps(env.pkg, "TKT-01", ["code"]))


def test_confirm_group_on_a_fork_closes_nothing(env, capsys):
    git(env.repo, "checkout", "-b", "a")
    on_a = commit(env.repo, {"src/app.py": "x = 2\n"})
    git(env.repo, "checkout", "-b", "b", env.base)
    on_b = commit(env.repo, {"src/other.py": "y = 1\n"})
    write_report(env.pkg, "TKT-01", "code", 1, "FAIL", env.base, on_a, executor="inherit", **BUG)
    row = brief_for(env, "TKT-01", capsys, "--track", "code", "--confirm")
    write_report(env.pkg, "TKT-01", "code", row["round"], "PASS", env.base, on_b, confirm=True, executor="inherit")
    assert code_steps(env) == [("fix", "code")]


def test_pending_brief_of_any_track_is_not_overwritten(env, capsys):
    first = brief_for(env, "TKT-01", capsys, "--track", "code")
    second = brief_for(env, "TKT-01", capsys, "--track", "code")
    confirm = brief_for(env, "TKT-01", capsys, "--track", "code", "--confirm")
    assert [first["round"], second["round"], confirm["round"]] == [1, 2, 3]


@pytest.mark.parametrize("line", ["- Journey：J1，J2", ""])
def test_damaged_journey_line_in_a_new_brief_is_reported(env, line):
    two_journeys(env)
    semantic(env, 1, None, "PASS")
    (rr.report_dir(env.pkg, "package") / "semantic-1.brief.md").write_text(
        f"# b\n{line}\n\n{rr.OPEN_HEADING}\n无。\n", encoding="utf-8")
    assert semantic_steps(env)[0].kind == "format"


def test_closed_plan_gap_does_not_block_the_fix_brief(env, capsys):
    two_journeys(env)
    semantic(env, 1, "J1, J2", "FAIL", findings=["one | J1-S1 | major | a", "two | J2-S1 | major | b"],
             triage=["one | accept | plan-gap | new | r", "two | accept | impl-drift | new | r"])
    semantic(env, 2, "J1", "PASS")
    report = rr.report_dir(env.pkg, "package") / "semantic-1.md"
    code, out, err = run_brief(capsys, "fix", "--package", str(env.pkg), "--report", str(report))
    assert code == 0, err
    assert json.loads(out)["accepted"] == 1


def test_missing_journey_dispatch_command_names_it(env):
    two_journeys(env)
    semantic(env, 1, "J1", "PASS")
    (step,) = semantic_steps(env)
    command = rr._convert(env.pkg, step, env.base)["command"]
    assert "--journey J2" in command and "--journey J1" not in command and "--screenshots" in command


def test_semantic_cannot_be_dispatched_before_journeys_are_registered(env, capsys):
    set_plan(env, reviewExecutors="inherit")
    code, _out, err = run_brief(capsys, "review", "--package", str(env.pkg), "--ticket", "package", "--base", env.base,
                                "--head", env.base, "--worktree", str(env.repo), "--track", "semantic",
                                "--screenshots", "out/shots")
    assert code == 1 and "Journey" in err
