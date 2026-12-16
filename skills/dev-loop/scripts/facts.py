"""Thin adapter to the plugin's next-step engine facts (read-only)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

BAD_VERDICTS = {"UNCERTAIN", "INCOMPLETE", "FAIL"}


def _package_engine_module(name: str = "engine"):
    relative = Path(*name.split("."))
    for parent in Path(__file__).resolve().parents:
        scripts = parent / "plugin-marketplace" / "plugins" / "impl-package" / "scripts"
        source = scripts / "impl_package_runtime" / relative.with_suffix(".py")
        if not source.is_file():
            continue
        scripts_text = str(scripts)
        inserted = scripts_text not in sys.path
        if inserted:
            sys.path.insert(0, scripts_text)
        try:
            module = importlib.import_module(f"impl_package_runtime.{name}")
            if Path(module.__file__).resolve() != source.resolve():
                raise ImportError(f"impl-package engine 已从其他路径加载：{module.__file__}")
            return module
        finally:
            if inserted:
                sys.path.remove(scripts_text)
    raise FileNotFoundError("同仓库未找到 impl-package runtime engine")


def _next_engine_module(name: str = "engine"):
    return _package_engine_module(f"next_engine.{name}")


def __getattr__(name: str):
    return getattr(_next_engine_module("facts"), name)
