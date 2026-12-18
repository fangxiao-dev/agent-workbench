"""Replay exact description substitutions in local startup listings. Aggregate only."""
import json
from pathlib import Path
import statistics
import subprocess
import sys

import tiktoken
import yaml

WORK = Path(__file__).resolve().parents[2]
SKILLS = "preview-design ui-commonsense i18n-advisor git-commit principal-engineer i18n-bootstrap business-alignment kickoff dev-loop".split()


def description(text):
    return yaml.safe_load(text.split("---", 2)[1])["description"]


def listing(path):
    for raw in path.open("rb"):
        event = json.loads(raw)
        attachment = event.get("attachment", {})
        if attachment.get("type") == "skill_listing":
            yield attachment["content"]
        if event.get("type") == "assistant" and (event["message"].get("usage") or {}).get("input_tokens"):
            break


def main(root, indexes):
    enc = tiktoken.get_encoding("o200k_base")
    def size(text):
        return len(enc.encode_ordinary(text))
    changes = {}
    for name in SKILLS:
        rel = f"skills/{name}/SKILL.md"
        old = subprocess.check_output(["git", "show", f"5c127f48:{rel}"], cwd=WORK).decode()
        changes[description(old)] = description((WORK / rel).read_text("utf8"))
    assert len(changes) == len(SKILLS)
    print("description delta", sum(size(k)-size(v) for k,v in changes.items()))
    paths = set()
    for index in indexes:
        data = index.read_bytes()
        for row in json.loads(data) if index.suffix == ".json" else map(json.loads, data.splitlines()):
            path = (root / row["source"]).resolve()
            if not path.is_relative_to(root) or path.suffix != ".jsonl":
                raise ValueError("bad source")
            paths.add(path)
    for child in (False, True):
        delta, base = [], []
        for path in paths:
            if ("subagents" in path.parts) != child:
                continue
            before = after = 0
            for text in listing(path):
                before += size(text)
                for old,new in changes.items():
                    text = text.replace(old, new)
                after += size(text)
            delta.append(before-after)
            base.append(before)
        if delta:
            print("child" if child else "parent", len(delta), sum(base), sum(delta), statistics.median(delta), min(delta), max(delta))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), list(map(Path, sys.argv[2:])))
