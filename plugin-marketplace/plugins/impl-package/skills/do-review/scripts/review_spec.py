"""Generate the Markdown specification table from review rules."""

from __future__ import annotations

from pathlib import Path

from review_next import STATE_TABLE_BEGIN, STATE_TABLE_END
from review_rules import STATE_TABLE


def _pattern_text(templates: tuple[dict, ...]) -> str:
    rows = []
    for template in templates:
        text = "`null`" if template["pattern"] is None else f'`{template["pattern"]}`'
        if template.get("when_text"):
            text = f'{template["when_text"]}：{text}'
        rows.append(text)
    return "；".join(rows) or "—"


def render_spec_table() -> str:
    lines = ["| # | 局面 | 判定条件 | next 模板 | alternatives 模板 | 可能的出边 | 图列 |",
             "|---:|---|---|---|---|---|---|"]
    for row in STATE_TABLE:
        outgoing = "；".join(
            f'`{row["name"]} → {edge["target"]}` {edge["label"]}（{edge.get("channel", "direct")}）'
            for edge in row["edges"]
        ) or "—"
        lines.append(f'| {row["row"]} | `{row["name"]}`（{row["label"]}） | `{row["condition"]}`：{row["condition_text"]} '
                     f'| {_pattern_text(row["next_template"])} | {_pattern_text(row["alternatives_template"])} '
                     f'| {outgoing} | {row["column"]} |')
    return "\n".join(lines)


def sync_spec_markdown(path: str | Path, check_only: bool = False) -> bool:
    target = Path(path)
    content = target.read_text(encoding="utf-8")
    start, end = content.find(STATE_TABLE_BEGIN), content.find(STATE_TABLE_END)
    if start == -1 or end < start:
        raise ValueError(f"{target} 缺少状态表标记 {STATE_TABLE_BEGIN} ... {STATE_TABLE_END}")
    block = f"{STATE_TABLE_BEGIN}\n{render_spec_table()}\n{STATE_TABLE_END}"
    updated = content[:start] + block + content[end + len(STATE_TABLE_END):]
    if check_only:
        return updated == content
    if updated != content:
        target.write_text(updated, encoding="utf-8")
    return True
