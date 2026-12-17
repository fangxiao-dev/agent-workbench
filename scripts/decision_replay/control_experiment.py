"""Offline control experiment using the repository's next-engine fixture."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("fixture_helpers", ROOT / "tests/test_next_engine.py")
assert spec and spec.loader
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)
engine = helpers.next_engine


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="control-experiment-") as temp:
        package = helpers._make_package(Path(temp))
        before = engine.status_view(package)
        state = package / ".impl-package/state.json"
        state.unlink()
        after = engine.status_view(package)
        old = engine.status_text(before).splitlines()
        new = engine.status_text(after).splitlines()
        added = [line for line in new if line not in old]
        removed = [line for line in old if line not in new]
        assert before["next"]["id"] == "multiple-ready-tickets"
        assert after["next"]["id"] == "state-missing"
        assert any("multiple-ready-tickets" in line for line in removed)
        assert any("state-missing" in line for line in added)
        assert after["blocking"][0]["id"] == "state-missing"
        reverse_added = [line for line in old if line not in new]
        reverse_removed = [line for line in new if line not in old]
        assert any("state-missing" in line for line in reverse_removed)
        print(json.dumps({
            "scenario": "fixture state file deleted",
            "baseline_next": before["next"], "after_next": after["next"],
            "after_blocking": after["blocking"],
            "line_addition_only": {"added": added, "removed_omitted": removed},
            "reverse_comparison": {"added": reverse_added, "removed_omitted": reverse_removed},
            "counts": {"before_lines": len(old), "after_lines": len(new),
                       "added_lines": len(added), "omitted_removed_lines": len(removed)},
        }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
