"""Mermaid renderer and Markdown sync for the package mainline in pipeline.json."""

from __future__ import annotations

from pathlib import Path

DIAGRAM_BEGIN = "<!-- BEGIN:PIPELINE_DIAGRAM -->"
DIAGRAM_END = "<!-- END:PIPELINE_DIAGRAM -->"


def _review_id(name: str) -> str:
    return "rv-" + name.replace("-", "_")


def render_review(review: dict) -> str:
    """Review subflow from the state-table constants, hanging off the main chain."""
    lines = ['    subgraph review["正式审阅子流程"]', "        direction TB"]
    for situation in review["situations"]:
        lines.append(f'        {_review_id(situation["name"])}["{situation["label"]} ({situation["row"]})"]')
    for source, target, label in review["edges"]:
        lines.append(f'        {_review_id(source)} -->|"{label}"| {_review_id(target)}')
    lines += ["    end", "    tickets -.-> review", "    final-review -.-> review"]
    return "\n".join(lines)


def review_conflicts(review: dict) -> list[str]:
    """Edges that reference an undeclared situation, or declared situations without any edge."""
    known = {situation["name"] for situation in review["situations"]}
    used: set[str] = set()
    problems: list[str] = []
    for source, target, _label in review["edges"]:
        for name in (source, target):
            if name not in known:
                problems.append(f"转移边引用了未声明的局面：{name}")
        used.update((source, target))
    problems += [f"局面 {name} 不在任何转移边中" for name in sorted(known - used)]
    return problems


def render_mermaid(pipeline: dict, review: dict | None = None) -> str:
    lines = ["flowchart TD"]
    for stage in pipeline["stages"]:
        shape = '(["{}"])' if stage["id"] == pipeline["terminal"] else '["{}"]'
        lines.append(f"    {stage['id']}{shape.format(stage['label'])}")
    lines.append("")
    for edge in pipeline["transitions"]:
        lines.append(f'    {edge["src"]} -->|"{edge["label"]}"| {edge["dst"]}')
    if review:
        lines.append("")
        lines.append(render_review(review))
    return "\n".join(lines) + "\n"


def sync_markdown(path: str | Path, diagram: str, check_only: bool = False) -> bool:
    """Replace the marked block; return False when check_only finds it stale."""
    target = Path(path)
    content = target.read_text(encoding="utf-8")
    start, end = content.find(DIAGRAM_BEGIN), content.find(DIAGRAM_END)
    if start == -1 or end < start:
        raise ValueError(f"{target} 缺少图表标记 {DIAGRAM_BEGIN} ... {DIAGRAM_END}")
    block = f"{DIAGRAM_BEGIN}\n```mermaid\n{diagram.rstrip()}\n```\n{DIAGRAM_END}"
    updated = content[:start] + block + content[end + len(DIAGRAM_END):]
    if check_only:
        return updated == content
    if updated != content:
        target.write_text(updated, encoding="utf-8")
    return True
