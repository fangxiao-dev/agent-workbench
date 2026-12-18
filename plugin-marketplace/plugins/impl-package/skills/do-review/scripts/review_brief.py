#!/usr/bin/env python3
"""Generate review and fix briefs as files (report mode).

review: one brief per required track for a ticket (or the whole package with `--ticket package`).
fix:    one fix brief from triaged review reports; refuses when triage or the plan fix is missing.
Both print JSON whose `message` can be sent to an agent as-is.
"""

from __future__ import annotations

import argparse
import json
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
    "architecture": "架构：接口深度、locality、跨模块 seam（impl-package:architecture）",
    "journey": "Journey 走查：按 acceptance.yaml 的步骤逐步走通并留证据",
    "semantic": "业务语义复审：改动是否满足业务承诺与 Owner 的业务意图",
}


TRACK_SKILLS = {
    "code": ("impl-package:review-code", "impl-package:review-track-code"),
    "spec": ("impl-package:review-code-by-spec", "impl-package:review-track-spec"),
    "safety": ("impl-package:safety-review", "impl-package:review-track-safety"),
    "architecture": ("impl-package:architecture", "impl-package:review-track-architecture"),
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
    ticket_file = next((path for path, doc in tickets if doc.get("id") == ticket), None)
    if explicit:
        return [explicit], ticket_file
    if ticket == rr.PACKAGE_TICKET:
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


def _review_brief(package: Path, ticket: str, track: str, base: str, head: str, report: Path,
                  ticket_file: Path | None, focus: str | None, worktree: Path, repo: Path) -> str:
    def shown(path: Path) -> str:
        relative = path.resolve().relative_to(repo).as_posix()
        return f"`git show {head}:{relative}`"

    sources = [shown(package / name) for name in CONTRACT_FILES if (package / name).is_file()]
    if ticket_file is not None:
        sources.append(shown(ticket_file))
    elif ticket == rr.PACKAGE_TICKET and (package / "tickets").is_dir():
        sources += [shown(path) for path, _doc in _tickets(package)]
    skill = TRACK_SKILLS.get(track, (None, None))[0]
    target = "整个实施包" if ticket == rr.PACKAGE_TICKET else f"Ticket {ticket}"
    lines = [
        f"# 审阅简报：{package.name} / {ticket} / {track}",
        "",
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
        "## 重点",
        focus.strip() if focus and focus.strip() else "无额外重点；按轨的职责审阅。",
        "",
        "## 报告",
        f"把报告写到这个绝对路径（目录已存在，文件不要换名）：`{report}`",
        "",
        "前四行固定，之后是 `## Findings`：",
        "",
        "```text",
        "verdict: PASS | FAIL | UNCERTAIN",
        f"reviewed-base: {base}",
        f"reviewed-head: {head}",
        f"review-track: {track}",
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
        "",
        "## 返回",
        f"最终回复只写一行：`<verdict> | {report}`，不要复述 finding。",
        "",
    ]
    return "\n".join(lines)


def cmd_review(args: argparse.Namespace) -> list[dict]:
    package = _package(args.package)
    repo = rr.package_context(package)[0]
    base, head = _resolve_commit(repo, args.base), _resolve_commit(repo, args.head)
    worktree = Path(args.worktree).resolve() if args.worktree else Path(_git(Path.cwd(), "rev-parse", "--show-toplevel")).resolve()
    if not worktree.is_dir():
        raise BriefError(f"--worktree 不是目录：{worktree}")
    tracks, ticket_file = resolve_tracks(package, args.ticket, args.track)
    if args.track and args.track not in rr.TRACKS:
        raise BriefError(f"--track 须为 {', '.join(rr.TRACKS)}")
    directory = rr.report_dir(package, args.ticket)
    directory.mkdir(parents=True, exist_ok=True)
    result = []
    for track in tracks:
        number = rr.next_round(directory, track)
        report = directory / f"{track}-{number}.md"
        brief = directory / f"{track}-{number}.brief.md"
        brief.write_text(_review_brief(package, args.ticket, track, base, head, report, ticket_file, args.focus, worktree, repo.resolve()),
                         encoding="utf-8", newline="\n")
        result.append({"track": track, "round": number, "briefPath": str(brief), "reportPath": str(report),
                       "subagentType": TRACK_SKILLS.get(track, (None, None))[1],
                       "message": f"读 {brief} 并执行"})
    return result


def _discover_package(repo: Path, package_id: str) -> Path:
    listed = _git(repo, "ls-files", "--", f":(glob)**/{package_id}/plan.yaml").splitlines()
    if len(listed) != 1:
        raise BriefError(f"无法唯一定位实施包 {package_id}（找到 {len(listed)} 个）；用 --package 指定")
    return (repo / listed[0]).parent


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
                            "每条一行 `- <slug> | accept|reject | impl-drift|plan-gap | <理由>`）")
    if problems:
        raise BriefError("；".join(problems))
    plan_gaps = [r for r in reports if any(item.category == "plan-gap" for item in r.accepted())]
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
    accepted = [(r, item) for r in reports for item in r.accepted()]
    rejected = [(r, item) for r in reports for item in r.rejected()]
    if not accepted:
        raise BriefError("这些报告没有 accept 的 finding，无需修复；需要时直接续审（review_brief.py review）")

    def row(report: rr.Report, item: rr.Triage) -> list[str]:
        finding = next(f for f in report.findings if f.slug == item.slug)
        return [f"- `{item.slug}`（{report.ticket}/{report.track}-{report.round}，{finding.level}，{item.category}）"
                f" {finding.where}：{finding.text}", f"  业务理由：{item.reason}"]

    directory = reports[0].path.parent
    brief = directory / f"fix-{_next_fix_number(directory)}.brief.md"
    lines = ["# 修复简报", "", "## 要修的（accept）", *[l for r, i in accepted for l in row(r, i)], ""]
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
    review.add_argument("--base", required=True)
    review.add_argument("--head", required=True)
    review.add_argument("--track", choices=rr.TRACKS, help="只生成这一轨（续派或单轨增量审阅）")
    review.add_argument("--worktree", help="审阅所在的仓库或 worktree；缺省取当前目录的 git rev-parse --show-toplevel")
    review.add_argument("--focus", help="补一段“重点看什么”")
    fix = sub.add_parser("fix", help="由已分诊的报告生成修复简报")
    fix.add_argument("--report", action="append", required=True, help="报告路径，可重复")
    fix.add_argument("--package", help="实施包目录；报告含 plan-gap 时用来核对方案提交，缺省从当前仓库定位")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = cmd_review(args) if args.command == "review" else cmd_fix(args)
    except (BriefError, rr.ReportError, OSError, ValueError) as exc:
        print(f"review_brief.py {args.command}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
