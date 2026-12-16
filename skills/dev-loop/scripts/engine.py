"""dev-loop status adapter over the plugin's next-step engine."""

from __future__ import annotations

import json
from pathlib import Path

from . import facts

STATUS_VALUES = {"done", "active", "pending", "blocked", "attention"}
PIPELINE_PATH = Path(__file__).resolve().parents[1] / "pipeline.json"


def load_pipeline() -> dict:
    try:
        pipeline = json.loads(PIPELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取 pipeline.json：{error}") from error
    stages = pipeline.get("stages") if isinstance(pipeline, dict) else None
    identifiers = [item.get("id") for item in stages or [] if isinstance(item, dict)]
    if (not isinstance(stages, list) or not stages or len(identifiers) != len(stages)
            or len(set(identifiers)) != len(identifiers)
            or any(not isinstance(item.get("label"), str) or not isinstance(item.get("description"), str)
                   for item in stages if isinstance(item, dict))
            or not STATUS_VALUES.issubset(set(pipeline.get("statuses", [])))):
        raise ValueError("pipeline.json stages/statuses 结构无效")
    return pipeline


PIPELINE = load_pipeline()
PIPELINE_STAGES = tuple(stage["id"] for stage in PIPELINE["stages"])


def status_view(package: str | Path) -> dict:
    """Return the plugin next-step engine status snapshot."""
    return facts._next_engine_module("engine").status_view(package)
