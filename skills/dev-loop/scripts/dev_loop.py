#!/usr/bin/env python3
"""CLI for the package development pipeline status, diagram and board view."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.machinery
import json
import sys
from pathlib import Path
from types import ModuleType

SCRIPT_DIR = Path(__file__).resolve().parent
_PACKAGE_NAME = "_dev_loop_" + hashlib.sha256(str(SCRIPT_DIR).encode("utf-8")).hexdigest()[:12]


def _register_local_package() -> None:
    """Pin sibling imports to this script directory, including direct path execution."""
    existing = sys.modules.get(_PACKAGE_NAME)
    if existing is not None:
        if Path(existing.__path__[0]).resolve() != SCRIPT_DIR:
            raise ImportError("dev-loop sibling module namespace points outside scripts directory")
        return
    package = ModuleType(_PACKAGE_NAME)
    package.__package__ = _PACKAGE_NAME
    package.__path__ = [str(SCRIPT_DIR)]
    package.__spec__ = importlib.machinery.ModuleSpec(_PACKAGE_NAME, loader=None, is_package=True)
    package.__spec__.submodule_search_locations = [str(SCRIPT_DIR)]
    sys.modules[_PACKAGE_NAME] = package


_register_local_package()
engine = importlib.import_module(f"{_PACKAGE_NAME}.engine")
render = importlib.import_module(f"{_PACKAGE_NAME}.render")
facts = importlib.import_module(f"{_PACKAGE_NAME}.facts")
diagram = importlib.import_module(f"{_PACKAGE_NAME}.diagram")
view = importlib.import_module(f"{_PACKAGE_NAME}.view")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="显示包级 Pipeline 状态")
    status.add_argument("--package", required=True)
    status.add_argument("--json", action="store_true")
    graph = commands.add_parser("diagram", help="从 pipeline.json 生成 Mermaid 主链图")
    graph.add_argument("--sync-md", help="写回该 Markdown 的图表标记区")
    graph.add_argument("--check", action="store_true", help="配合 --sync-md，只检查是否过时")
    board = commands.add_parser("view", help="生成静态 HTML 看板")
    source = board.add_mutually_exclusive_group(required=True)
    source.add_argument("--package")
    source.add_argument("--json", metavar="FILE", help="从已保存的 status JSON 渲染")
    board.add_argument("--out", help="输出 HTML 路径，默认写到系统 temp")
    board.add_argument("--serve", type=int, metavar="PORT", help="起本地服务，每次请求重新生成，页面每 5 分钟自动刷新")
    return parser


def _output(value: dict, as_json: bool, formatter) -> int:
    print(json.dumps(value, ensure_ascii=False, indent=2) if as_json else formatter(value))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "diagram":
            review = facts.review_workflow()
            problems = diagram.review_conflicts(review)
            if args.check and problems:
                print("dev-loop: 审阅流程图与状态表不一致：" + "；".join(problems), file=sys.stderr)
                return 1
            mermaid = diagram.render_mermaid(engine.PIPELINE, review)
            if not args.sync_md:
                sys.stdout.write(mermaid)
            elif not diagram.sync_markdown(args.sync_md, mermaid, args.check):
                print(f"dev-loop: {args.sync_md} 中的流程图已过时", file=sys.stderr)
                return 1
            return 0
        if args.command == "view":
            if args.serve:
                view.serve(args.package, args.json, args.serve)
                return 0
            print(view.write_view(args.package, args.json, args.out))
            return 0
        return _output(engine.status_view(args.package), args.json, render.status_text)
    except (OSError, ValueError, ImportError) as error:
        print(f"dev-loop: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
