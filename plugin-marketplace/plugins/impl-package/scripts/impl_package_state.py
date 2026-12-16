"""Thin Ticket-first state CLI router for the 3.7 grouped runtime."""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from impl_package_runtime import usage_log  # noqa: E402
from impl_package_runtime.config import CONFIG  # noqa: E402


GROUPS = {
    "status",
    "package",
    "ticket",
    "evidence",
    "recovery",
    "trail",
    "gate",
    "retro",
}


def _root_parser() -> argparse.ArgumentParser:
    parser = usage_log.UsageArgumentParser(
        description="Ticket-first Impl-Package state router (format 3.7)",
    )
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--no-situation", action="store_true", help="do not append the next-step footer")
    parser.add_argument("group", choices=sorted(GROUPS))
    return parser


def _command_groups():
    return importlib.import_module("impl_package_runtime.command_groups")


def _route(argv: list[str]) -> tuple[Path, str, list[str]]:
    parser = usage_log.UsageArgumentParser(add_help=False)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("route")
    args, rest = parser.parse_known_args(argv)
    route = args.route
    if route in GROUPS:
        return args.package.resolve(), route, rest
    _root_parser().error(f"unknown command group: {route}")
    raise AssertionError("argparse.error should exit")


def _command_token(argv: list[str]) -> str | None:
    index = 0
    while index < len(argv):
        value = argv[index]
        if value == "--package":
            index += 2
            continue
        if value.startswith("-"):
            index += 1
            continue
        return value
    return None


def main(argv: list[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    label = usage_log.command_label(values)
    usage_log.begin()
    code = 1
    try:
        code = _main(values)
        return code
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0 if exc.code is None else 1
        raise
    except BaseException as exc:
        usage_log.note_error(type(exc).__name__, str(exc))
        raise
    finally:
        usage_log.record(label, code)


def _status_parser() -> argparse.ArgumentParser:
    parser = usage_log.UsageArgumentParser(
        prog="impl_package_state.py status",
        description="Read-only next-step engine for the package: blocking, stages, next, alternatives, reminders.",
    )
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    return parser


def _run_status(values: list[str]) -> int:
    cleaned = [value for value in values if value not in {"status", "--no-situation"}]
    args = _status_parser().parse_args(cleaned)
    import json

    from impl_package_runtime.next_engine.engine import status_text, status_view

    payload = status_view(args.package.resolve())
    print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else status_text(payload))
    return 0


def _run_retro(values: list[str]) -> int:
    cleaned = [value for value in values if value != "retro"]
    args = _command_groups().retro_parser().parse_args(cleaned)
    return _command_groups().run_retro(args.package.resolve(), args.json, args.archive)


def _main(values: list[str]) -> int:
    no_situation = "--no-situation" in values
    values = [value for value in values if value != "--no-situation"]
    if not values or _command_token(values) is None:
        _root_parser().print_help()
        return 0
    if _command_token(values) == "status":
        return _run_status(values)
    if _command_token(values) == "retro":
        return _run_retro(values)
    package, group, remainder = _route(values)
    return _command_groups().main(package, group, remainder, no_situation=no_situation)


if __name__ == "__main__":
    raise SystemExit(main())
