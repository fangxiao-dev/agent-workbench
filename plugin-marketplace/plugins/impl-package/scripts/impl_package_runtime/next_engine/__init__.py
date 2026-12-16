"""Next-step engine for Impl-Package 3.7 packages."""

import importlib

__all__ = ["evaluate", "status_text", "status_view"]


def __getattr__(name: str):
    if name == "evaluate":
        return importlib.import_module(f"{__name__}.rules").evaluate
    if name in {"status_text", "status_view"}:
        return getattr(importlib.import_module(f"{__name__}.engine"), name)
    raise AttributeError(name)
