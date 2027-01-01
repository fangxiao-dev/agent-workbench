#!/usr/bin/env python3
"""Generate review and fix briefs as files (report mode).

review: one brief per required track for a ticket (or the whole package with `--ticket package`).
record: validate and save a report the reviewer could only return as text; prints the next step.
fix:    one fix brief from triaged review reports; refuses when triage or the plan fix is missing.
All print JSON; the `message` of review and fix can be sent to an agent as-is.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

PLUGIN_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(PLUGIN_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(PLUGIN_SCRIPTS))

import yaml  # noqa: E402

from impl_package_runtime import review_reports as rr  # noqa: E402

CONTRACT_FILES = ("decision.md", "spec.md", "acceptance.yaml", "contract-design.yaml", "plan.yaml", "package.yaml")
TRACK_HINTS = {
    "code": "代码质量：运行行为、错误处理、安全、性能、测试风险（impl-package:review-code）",
    "spec": "对照合同：实现是否忠实于 Decision/Spec/Plan/Ticket，有无遗漏或越界（impl-package:review-code-by-spec）",
    "safety": "安全与数据完整性：权限、并发、幂等、外部副作用、迁移（impl-package:safety-review）",
    "architecture": "架构：接口深度、locality、跨模块 seam（impl-package:review-architecture）",
    "journey": "Journey 走查：按 acceptance.yaml 的步骤逐步走通并留证据",
    "semantic": "业务语义复审：改动是否满足业务承诺与 Owner 的业务意图",
}


TRACK_SKILLS = {
    "code": ("impl-package:review-code", "impl-package:review-track-code"),
    "spec": ("impl-package:review-code-by-spec", "impl-package:review-track-spec"),
    "safety": ("impl-package:safety-review", "impl-package:review-track-safety"),
    "architecture": ("impl-package:review-architecture", "impl-package:review-track-architecture"),
}


class BriefError(RuntimeError):
    pass


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", check=False)
    if result.returncode != 0:
        raise BriefError(result.stderr.strip() or result.stdout.strip() or f"git {' '.join(args)} failed")
    return result.stdout.strip()


def _package(value: str) -> Path:
    path = Path(value).resolve()
    if not path.is_dir():
        raise BriefError(f"--package 须是实施包目录：{path}")
    return path


def _load_yaml(path: Path) -> dict:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except (OSError, yaml.YAMLError) as exc:
        raise BriefError(f"无法读取 {path}：{exc}") from exc
    return value if isinstance(value, dict) else {}


def _tickets(package: Path) -> list[tuple[Path, dict]]:
    directory = package / "tickets"
    return [(path, _load_yaml(path)) for path in sorted(directory.glob("**/*.yaml"))] if directory.is_dir() else []


def _tracks_of(document: dict) -> list[str]:
    review = (document.get("coverage") or {}).get("requiredReview") or {}
    return [t for t in rr.TICKET_TRACKS if t in (review.get("tracks") or [])]


def _default_tracks(package: Path) -> list[str]:
    assessment = _load_yaml(package / "package.yaml").get("assessment") or {}
    return rr.default_tracks(assessment.get("riskSignals") or [])


def resolve_tracks(package: Path, ticket: str, explicit: str | None) -> tuple[list[str], Path | None]:
    """(tracks, ticket file). Explicit --track wins; otherwise ticket tracks, package = union, then riskSignals defaults."""
    tickets = _tickets(package)
    documents = [doc for _path, doc in tickets]
    ticket_file = next((path for path, doc in tickets if doc.get("id") == ticket), None)
    if explicit:
        return [explicit], ticket_file
    if ticket == rr.PACKAGE_TICKET:
        if rr.is_report_mode(documents):
            return rr.terminal_tracks(documents, package), None
        union = {t for _path, doc in tickets for t in _tracks_of(doc)
                 if (doc.get("coverage") or {}).get("requiredReview", {}).get("required") is True}
        tracks = [t for t in rr.TICKET_TRACKS if t in union]
        return tracks or _default_tracks(package), None
    if ticket_file is None:
        raise BriefError(f"{package / 'tickets'} 下没有 id 为 {ticket!r} 的 Ticket；用 --track 指定轨，或检查 --ticket")
    document = next(doc for path, doc in tickets if path == ticket_file)
    return _tracks_of(document) or _default_tracks(package), ticket_file


def _resolve_commit(repo: Path, ref: str) -> str:
    try:
        return _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    except BriefError as exc:
        raise BriefError(f"无法解析提交 {ref!r}：{exc}") from exc


def _has_agent(model: str) -> bool:
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    return ((Path(config) if config else Path.home() / ".claude") / "agents" / f"magpie-{model}.md").is_file()


def _header_lines(base: str, head: str, track: str, model: str | None) -> list[str]:
    return ["verdict: PASS | FAIL | UNCERTAIN", f"reviewed-base: {base}", f"reviewed-head: {head}",
            f"review-track: {track}", "coverage: full | partial", *([f"executor: {model}"] if model else [])]


def _review_brief(package: Path, ticket: str, track: str, base: str, head: str, report: Path,
                  ticket_file: Path | None, focus: str | None, worktree: Path, repo: Path, confirm: bool,
                  journeys: list[str] | None = None, screenshots: str | None = None, model: str | None = None) -> str:
    def shown(path: Path) -> str:
        relative = path.resolve().relative_to(repo).as_posix()
        return f"`git show {head}:{relative}`"

    sources = [shown(package / name) for name in CONTRACT_FILES if (package / name).is_file()]
    if ticket_file is not None:
        sources.append(shown(ticket_file))
    elif ticket == rr.PACKAGE_TICKET and (package / "tickets").is_dir():
        sources += [shown(path) for path, _doc in _tickets(package)]
    if track == "semantic":
        return _semantic_brief(package, ticket, base, head, report, sources, focus, journeys, screenshots, model)
    skill = TRACK_SKILLS.get(track, (None, None))[0]
    target = "整个实施包" if ticket == rr.PACKAGE_TICKET else f"Ticket {ticket}"
    lines = [
        f"# 审阅简报：{package.name} / {ticket} / {track}",
        "",
        *([f"执行模型：{model}", ""] if model else []),
        "## 目标",
        f"审阅 {target} 的改动，轨：`{track}` — {TRACK_HINTS[track]}。",
        *([f"用 {skill} 审阅。"] if skill else []),
        "",
        "## 审阅位置",
        f"在这个仓库/worktree 里审阅：`{worktree}`（命令在该目录下执行）。",
        "",
        "## 比较点",
        f"- base：`{base}`",
        f"- head：`{head}`",
        f"- 审阅范围：`git diff {base}..{head}`；报告头里的 reviewed-base/reviewed-head 必须原样写这两个 SHA。",
        "",
        "## 合同来源（只读）",
        f"用 `git show {head}:<路径>` 读取下列文件，不要读工作区里的文件（工作区可能已超出审阅的提交）：",
        *[f"- {item}" for item in sources],
        "",
        "## 审阅方式",
        "- 一次审完整个范围再交回。",
        "- 只有确实缺证据无法下结论时才写 `UNCERTAIN`，并在 `## Findings` 里用 finding 行写明缺什么。",
        "- 范围大时按“跨模块边界 > 安全面 > 实现细节”的顺序审。",
        *([f"- 你是全新确认组，不读{'本包' if ticket == rr.PACKAGE_TICKET else '该票'}已有的审阅报告和修复简报，独立审完整范围。"]
          if confirm else []),
        "",
        "## 重点",
        focus.strip() if focus and focus.strip() else "无额外重点；按轨的职责审阅。",
        "",
        "## 报告",
        f"把报告写到这个绝对路径（目录已存在，文件不要换名）：`{report}`",
        "",
        "报告头（前四行顺序固定）之后是 `## Findings`；没逐个看完范围内全部改动，`coverage` 就写 `partial`（不算 PASS）：",
        "",
        "```text",
        *_header_lines(base, head, track, model),
        "",
        "## Findings",
        "",
        "- <slug> | <文件:行> | <级别> | <一句话>",
        "```",
        "",
        "- 没有发现时在 `## Findings` 下只写 `findings: none`。",
        "- slug 用小写字母、数字、`-`，同一份报告内唯一，之后的分诊靠它对应。",
        "- 不要写 `## Triage`；分诊由主控追加。",
        "",
        "## 边界",
        "- 只读：不改业务代码、不改 spec/plan/ticket，不执行会改变 git 状态的命令（commit、checkout、reset、stash 等）。",
        "- 报告文件是你唯一可写的东西。",
        "- 写不了报告文件时，把完整报告原文（从 `verdict:` 行起）作为最终回复返回，代替下面的一行回执。",
        "",
        "## 返回",
        f"最终回复只写一行：`<verdict> | {report}`，不要复述 finding。",
        "",
    ]
    return "\n".join(lines)


def _semantic_brief(package: Path, ticket: str, base: str, head: str, report: Path, sources: list[str],
                    focus: str | None, journeys: list[str] | None, screenshots: str | None,
                    model: str | None = None) -> str:
    """Business review of walked journeys: reads contracts and screenshots, never code (run-acceptance contract)."""
    lines = [
        f"# 业务复审简报：{package.name} / {ticket} / semantic",
        "",
        *([f"执行模型：{model}", ""] if model else []),
        "## 合同",
        "按 run-acceptance skill 的 `references/semantic-reviewer.md` 执行（先读其中指定的校准样例）。不读代码、不看 diff。",
        "",
        "## 复审对象",
        f"- Journey：{', '.join(journeys) if journeys else 'acceptance.yaml 中已走通的全部 Journey'}",
        f"- 截图目录：`{screenshots}`",
        f"- 用 `git show {head}:<路径>` 读取合同与设计（不要读工作区文件）：",
        *[f"  - {item}" for item in sources],
        "",
        "## 补充",
        focus.strip() if focus and focus.strip() else "无。",
        "",
        "## 报告",
        f"写到这个绝对路径（目录已存在，文件不要换名）：`{report}`",
        "",
        "没逐个看完范围内全部 Journey 步骤和截图，`coverage` 就写 `partial`（不算 PASS）。",
        "",
        "```text",
        *_header_lines(base, head, "semantic", model),
        "",
        "## Findings",
        "",
        "- <slug> | <Journey步骤或截图文件> | <级别> | <一句话>",
        "```",
        "",
        "- 没有问题时在 `## Findings` 下只写 `findings: none`；slug 用小写字母、数字、`-`，报告内唯一。",
        "- 合同要求的逐步判断写在 `## Findings` 之后的其他段落；不要写 `## Triage`。",
        "- 写不了报告文件时，把完整报告原文（从 `verdict:` 行起）作为最终回复返回。",
        "",
        "## 返回",
        f"最终回复只写一行：`<verdict> | {report}`。",
    ]
    return "\n".join(lines) + "\n"


def _open_section(directory: Path, track: str, repo: Path, package: Path, journeys: list[str], confirm: bool) -> str:
    """Accepted findings this report's PASS would close, so the reviewer has to check them."""
    rows = []
    found = [] if confirm else rr.findings_to_check(directory, rr.load_plan(package), repo, package, track, journeys)
    for report, item in found:
        finding = next(f for f in report.findings if f.slug == item.slug)
        rows.append(f"- `{item.slug}`（{report.path.name}）{finding.where}：{finding.text}")
    return "\n".join(["", "", rr.OPEN_HEADING,
                      "逐条核对是否已修好；范围内任一条没修好就不能给 PASS（沿用原 slug 写进 Findings）。" if rows else "无。",
                      *rows, ""])


def cmd_review(args: argparse.Namespace) -> list[dict]:
    package = _package(args.package)
    repo = rr.package_context(package)[0]
    plan = rr.load_plan(package)
    head = _resolve_commit(repo, args.head)
    if args.base:
        base = _resolve_commit(repo, args.base)
    elif args.ticket != rr.PACKAGE_TICKET:
        raise BriefError("票级审阅须给 --base")
    elif not plan.get("integrationBranch"):
        raise BriefError("终审没有 --base：在 plan.yaml 写 `integrationBranch: <集成分支，如 develop>`，或给 --base")
    else:
        ref = rr.integration_ref(repo, str(plan["integrationBranch"]), fetch=True)
        base = _git(repo, "merge-base", head, ref)
        if base == head:
            raise BriefError(f"head 与 {ref} 的 merge-base 就是 head，审阅范围为空；用 --base 指定")
    diff_files = len(_git(repo, "diff", "--name-only", base, head).splitlines())
    print(f"review base {base[:9]}..{head[:9]}：{diff_files} 个文件", file=sys.stderr)
    worktree = Path(args.worktree).resolve() if args.worktree else Path(_git(Path.cwd(), "rev-parse", "--show-toplevel")).resolve()
    if not worktree.is_dir():
        raise BriefError(f"--worktree 不是目录：{worktree}")
    tracks, ticket_file = resolve_tracks(package, args.ticket, args.track)
    if args.track and args.track not in rr.TRACKS:
        raise BriefError(f"--track 须为 {', '.join(rr.TRACKS)}")
    if not args.track:  # semantic follows the journey walk, so it is only dispatched on its own
        tracks = [t for t in tracks if t != "semantic"]
    if args.confirm:
        if args.track and args.track not in rr.TICKET_TRACKS:
            raise BriefError(f"--confirm 只适用于 {', '.join(rr.TICKET_TRACKS)} 轨")
        tracks = [t for t in tracks if t in rr.TICKET_TRACKS]
    if "semantic" in tracks and not args.screenshots:
        raise BriefError("semantic 轨须给 --screenshots <走查截图目录>")
    models = {track: rr.expected_executor(plan, args.ticket, track) for track in tracks}
    missing = [t for t, model in models.items() if t != "journey" and not model]
    if missing and rr.is_report_mode([doc for _path, doc in _tickets(package)]):
        level = "terminal（或 default）" if args.ticket == rr.PACKAGE_TICKET else "default"
        raise BriefError(f"{package / 'plan.yaml'} 缺审阅执行模型：reviewExecutors.{level} 下补 {', '.join(missing)}。示例：\n"
                         "reviewExecutors:\n"
                         "  default: {code: sol-high, spec: sol-high, safety: sol-high, architecture: sol-high, semantic: sol-high}\n"
                         "  terminal: {code: sol-xhigh}\n"
                         "或写 `reviewExecutors: inherit`（沿用主控模型）")
    known = rr.journey_ids(package)
    if "semantic" in tracks and not known:  # an empty scope would later count for journeys nobody reviewed
        raise BriefError("acceptance.yaml 没有登记 Journey，不能派 semantic")
    unknown = [j for j in args.journey or [] if known and j not in known]
    if unknown:
        raise BriefError(f"acceptance.yaml 里没有 Journey：{', '.join(unknown)}")
    journeys = args.journey or known
    directory = rr.report_dir(package, args.ticket)
    directory.mkdir(parents=True, exist_ok=True)
    result = []
    for track in tracks:
        number = rr.next_round(directory, track)
        # A brief holds its report's scope, so a pending one is never overwritten.
        while any((directory / f"{track}{kind}-{number}.brief.md").exists() for kind in ("", "-confirm")):
            number += 1
        stem = f"{track}-confirm-{number}" if args.confirm else f"{track}-{number}"
        report = directory / f"{stem}.md"
        brief = directory / f"{stem}.brief.md"
        model = models[track] or None
        text = _review_brief(package, args.ticket, track, base, head, report, ticket_file, args.focus, worktree,
                             repo.resolve(), args.confirm, journeys, args.screenshots, model)
        # A confirm group stays independent of earlier reports, so it is shown none and closes none.
        text += _open_section(directory, track, repo, package, journeys, args.confirm)
        brief.write_text(text, encoding="utf-8", newline="\n")
        row = {"track": track, "round": number, "briefPath": str(brief), "reportPath": str(report), "model": model,
               "subagentType": TRACK_SKILLS.get(track, (None, None))[1], "message": f"读 {brief} 并执行"}
        if model and model != rr.INHERIT:
            row["subagentType"] = f"magpie-{model}" if _has_agent(model) else None
            if row["subagentType"] is None:
                row.update(dispatch="cli", note=f"宿主没有 magpie-{model} agent：用对应 CLI 跑模型 {model}，发送 message")
        result.append(row)
    return result


def _discover_package(repo: Path, package_id: str) -> Path:
    listed = _git(repo, "ls-files", "--", f":(glob)**/{package_id}/plan.yaml").splitlines()
    if len(listed) != 1:
        raise BriefError(f"无法唯一定位实施包 {package_id}（找到 {len(listed)} 个）；用 --package 指定")
    return (repo / listed[0]).parent


def _unwrap(text: str) -> str:
    """Drop blank lines and the code fence a reply may wrap around the report."""
    lines = text.splitlines()

    def trim() -> None:
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()

    trim()
    if lines and lines[0].startswith("```"):
        lines.pop(0)
        trim()
        if lines and lines[-1].strip() == "```":
            lines.pop()
        trim()
    return "\n".join(lines) + "\n"


def cmd_record(args: argparse.Namespace) -> dict:
    path = Path(args.report).resolve()
    home = rr._ledger_module().review_home().resolve()
    if not path.is_relative_to(home) or not path.parent.is_dir():
        raise BriefError(f"--report 须是审阅简报指定的报告路径（{home} 下已存在的目录）：{path}")
    if path.exists():
        raise BriefError(f"{path} 已存在，不覆盖")
    raw = Path(args.source).read_bytes() if args.source else sys.stdin.buffer.read()
    try:
        text = _unwrap(raw.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise BriefError(f"报告原文须是 UTF-8：{exc}") from exc
    report = rr.parse_report(path, text)  # line numbers in errors count from the `verdict:` line
    if report.coverage is None:
        raise BriefError("报告缺 `coverage: full|partial` 行（写在四行头之后、## Findings 之前）")
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    result = {"reportPath": str(path), "verdict": report.verdict}
    try:
        if args.package:
            package = _package(args.package)
        else:
            repo = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel"))
            package = _discover_package(repo, path.parent.parent.name)
        if rr.report_dir(package, report.ticket).resolve() != path.parent:
            raise BriefError(f"实施包 {package} 与报告目录不对应")
        documents = [doc for _path, doc in _tickets(package)]
        plan = _load_yaml(package / "plan.yaml")
        head = _resolve_commit(rr.package_context(package)[0], "HEAD")
        result["next"] = rr.next_action(package, report.ticket, documents, plan, head)
    except (BriefError, OSError, ValueError) as exc:
        result["nextError"] = f"报告已落盘，但无法推导下一步：{exc}；用 --package 指定实施包，或看 dev_loop.py status"
    return result


def _next_fix_number(directory: Path) -> int:
    numbers = [int(m.group(1)) for p in directory.iterdir() if (m := re.fullmatch(r"fix-(\d+)\.brief\.md", p.name))]
    return max(numbers, default=0) + 1


def cmd_fix(args: argparse.Namespace) -> dict:
    reports = []
    for value in args.report:
        try:
            reports.append(rr.parse_report(Path(value).resolve()))
        except rr.ReportError as exc:
            raise BriefError(str(exc)) from exc
    problems = []
    for report in reports:
        missing = report.missing_triage()
        if missing:
            problems.append(f"{report.path} 缺少分诊行：{', '.join(missing)}（在报告末尾追加 `## Triage`，"
                            f"每条一行 `{rr.TRIAGE_FORMAT}`）")
        unmarked = [item.slug for item in report.accepted() if item.recurrence is None]
        if unmarked:
            problems.append(f"{report.path} 的 accept 分诊缺复发栏：{', '.join(unmarked)}（改成 `{rr.TRIAGE_FORMAT}`）")

        def repo_of_package() -> Path:
            if args.package:
                return rr.package_context(_package(args.package))[0]
            return Path(_git(Path.cwd(), "rev-parse", "--show-toplevel"))

        problems += rr.recurrence_errors(report, rr.load_reports(report.path.parent)[0], repo_of_package)
    if problems:
        raise BriefError("；".join(problems))
    accepted = [(r, item) for r in reports for item in r.accepted()]
    if args.package:  # a partly closed report must not send its closed findings back to the fixer
        package = _package(args.package)
        plan = rr.load_plan(package)
        still_open = {(r.path.resolve(), item.slug) for directory in {r.path.parent for r in reports}
                      for track in {r.track for r in reports}
                      for r, item in rr.findings_to_check(directory, plan, rr.package_context(package)[0], package,
                                                          track, [])}
        accepted = [(r, item) for r, item in accepted if (r.path.resolve(), item.slug) in still_open]
    plan_gaps = list({r.path: r for r, item in accepted if item.category == "plan-gap"}.values())
    if plan_gaps:
        package = _package(args.package) if args.package else None
        if package is None:
            repo = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel"))
            package = _discover_package(repo, plan_gaps[0].path.parent.parent.name)
        repo, package_rel = rr.package_context(package)
        for report in plan_gaps:
            if rr.plan_gap_unresolved(report, repo, package_rel):
                raise BriefError(f"{report.path} 有已接受的 plan-gap，但 reviewed-head {report.head[:9]} 之后还没有改 "
                                 "spec.md / plan.yaml / contract-design.yaml / tickets 的提交；先改方案并提交，再生成修复简报")
    rejected = [(r, item) for r in reports for item in r.rejected()]
    if not accepted:
        raise BriefError("这些报告没有 accept 的 finding，无需修复；需要时直接续审（review_brief.py review）")

    def row(report: rr.Report, item: rr.Triage) -> list[str]:
        finding = next(f for f in report.findings if f.slug == item.slug)
        origin = f"，复发自 `{item.recurs}`" if item.recurs else ""
        return [f"- `{item.slug}`（{report.path.parent.name}/{report.path.stem}，{finding.level}，{item.category}{origin}）"
                f" {finding.where}：{finding.text}", f"  业务理由：{item.reason}"]

    directory = reports[0].path.parent
    brief = directory / f"fix-{_next_fix_number(directory)}.brief.md"
    lines = ["# 修复简报", ""]
    first_time = [(r, i) for r, i in accepted if not i.recurs]
    recurring = [(r, i) for r, i in accepted if i.recurs]
    if first_time:
        lines += ["## 要修的（accept）", *[l for r, i in first_time for l in row(r, i)], ""]
    if recurring:
        lines += ["## 同类问题复发（accept）", "同类问题复发：须从根上收窄，不只修这一处。",
                  *[l for r, i in recurring for l in row(r, i)], ""]
    if rejected:
        lines += ["## 已拒绝（下一轮审阅者不要重复报）", *[l for r, i in rejected for l in row(r, i)], ""]
    lines += [
        "## 来源报告",
        *[f"- {r.path}（reviewed-head `{r.head}`）" for r in reports],
        "",
        "## 要求",
        "- 只修 accept 的条目；不要改报告和分诊。",
        "- plan-gap 条目对应的方案改动已提交，按改后的方案修。",
        "- 修完提交；返回只写一行：`<新 HEAD 的完整 SHA> | 已修 <n> 条`。",
        "",
    ]
    brief.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return {"briefPath": str(brief), "message": f"读 {brief} 并执行", "accepted": len(accepted),
            "rejected": len(rejected), "reports": [str(r.path) for r in reports]}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    review = sub.add_parser("review", help="为票要求的每条轨各生成一份审阅简报")
    review.add_argument("--package", required=True, help="实施包目录")
    review.add_argument("--ticket", required=True, help="Ticket ID，或 package（终审）")
    review.add_argument("--base", help="票级必填；package 缺省取 head 与 plan.integrationBranch 的 merge-base")
    review.add_argument("--head", required=True)
    review.add_argument("--track", choices=rr.TRACKS, help="只生成这一轨（续派或单轨增量审阅）")
    review.add_argument("--worktree", help="审阅所在的仓库或 worktree；缺省取当前目录的 git rev-parse --show-toplevel")
    review.add_argument("--focus", help="补一段“重点看什么”")
    review.add_argument("--journey", action="append", help="semantic 轨：要复审的 Journey 编号，可重复；缺省为 acceptance.yaml 的全部")
    review.add_argument("--screenshots", help="semantic 轨：走查截图目录（必填）")
    review.add_argument("--confirm", action="store_true", help="派全新确认组（只含代码审阅轨）")
    record = sub.add_parser("record", help="代审阅者落盘报告原文，校验通过才写入")
    record.add_argument("--report", required=True, help="简报指定的报告路径")
    record.add_argument("--from", dest="source", help="报告原文文件；缺省读 stdin")
    record.add_argument("--package", help="实施包目录，用于推导下一步；缺省从当前仓库定位")
    fix = sub.add_parser("fix", help="由已分诊的报告生成修复简报")
    fix.add_argument("--report", action="append", required=True, help="报告路径，可重复")
    fix.add_argument("--package", help="实施包目录；报告含 plan-gap 时用来核对方案提交，缺省从当前仓库定位")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = {"review": cmd_review, "record": cmd_record, "fix": cmd_fix}[args.command](args)
    except (BriefError, rr.ReportError, OSError, ValueError) as exc:
        print(f"review_brief.py {args.command}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
