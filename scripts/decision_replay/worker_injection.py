"""Local startup attachment census. Fixed role buckets, no transcript text in output."""
import json
from collections import defaultdict
from pathlib import Path
from statistics import median
import sys

from context_probe import startup


def census(root):
    groups = defaultdict(list)
    skipped = 0
    for meta in sorted(root.glob("*/subagents/*.meta.json")):
        log = meta.with_name(meta.name.removesuffix(".meta.json") + ".jsonl")
        if not all(p.resolve().is_relative_to(root) for p in (log, meta)):
            continue
        try:
            role = json.loads(meta.read_bytes()).get("agentType")
            if role not in {"impl-package:review-track-spec", "impl-package:review-track-architecture",
                            "Explore", "magpie-terra-medium", "general-purpose"}:
                continue
            sizes, _ = startup(log)
            if not sizes:
                skipped += 1
                continue
            groups[role].append(sizes)
        except (OSError, ValueError, KeyError, TypeError):
            skipped += 1
    print("role n catalog-present memory-present median-catalog median-memory median-cache-read")
    for role, rows in sorted(groups.items()):
        print(role, len(rows), *(sum(r[k] > 0 for r in rows) for k in ("skills", "AutoMem")),
              *(median(r[k] for r in rows) for k in ("skills", "AutoMem", "cache_read_input_tokens")))
    print("skipped", skipped)


if __name__ == "__main__":
    census(Path(sys.argv[1]).resolve(strict=True))
