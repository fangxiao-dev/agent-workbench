#!/usr/bin/env python3
"""Count skill and slash-command usage from captured TSV records and write report.md.

Host-neutral on purpose: reads only the capture folder and this repository's skill
folders, never host state. Inputs, counting rules and maintenance are in README.md.

Usage: python scripts/skill_usage/count_usage.py <capture-dir> [--repo <repo-root>]
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TYPED = "手打（skill 或插件命令）"
BUILTIN = "内置命令"
HISTORY_ONLY = "history-only"

# Old name -> current name. Usage under the old name is counted under the new name.
ALIASES = {
    "architecture-review": "impl-package:review-architecture",  # folded into the unified architecture skill, later renamed
    "impl-package:architecture-review": "impl-package:review-architecture",
    "impl-package:architecture": "impl-package:review-architecture",  # renamed in impl-package 0.4.6
    "plan-review": "impl-package:plan-review",
    "do-review": "impl-package:do-review",
    "pony tail:ponytail": "ponytail:ponytail",
    "plugin:ponytail:ponytail": "ponytail:ponytail",
}

FRONTMATTER_NAME = re.compile(r"^name:\s*(.+?)\s*$", re.M)


def frontmatter_name(path: Path) -> str | None:
    text = path.read_text(encoding="utf-8", errors="replace")
    end = text.find("\n---", 3)
    head = text[:end] if text.startswith("---") and end > 0 else ""
    match = FRONTMATTER_NAME.search(head)
    return match.group(1).strip().strip("\"'") if match else None


def repo_inventory(repo: Path) -> set[str]:
    names: set[str] = set()
    for md in (repo / "skills").glob("*/SKILL.md"):
        names.add(md.parent.name)
        if name := frontmatter_name(md):
            names.add(name)
    for md in (repo / "plugin-marketplace" / "plugins").glob("*/skills/*/SKILL.md"):
        plugin = md.parents[2].name
        names.add(f"{plugin}:{md.parent.name}")
        if name := frontmatter_name(md):
            names.add(f"{plugin}:{name}")
    return names


def load_tsv(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").split("\n")
    if not lines:
        return []
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]


def load_inventory(data_dir: Path, repo: Path) -> set[str]:
    names = repo_inventory(repo)
    extra = data_dir / "inventory.txt"
    if extra.exists():
        names |= {
            line.strip()
            for line in extra.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        }
    return names


def agg_skills(rows: list[dict[str, str]]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        a = out.setdefault(r["skill"], {"n": 0, "sess": set(), "arch": set(), "sub": 0, "days": []})
        a["n"] += 1
        a["sess"].add(r["session_id"])
        if r["archived"] == "yes":
            a["arch"].add(r["session_id"])
        if r["is_subagent"] == "yes":
            a["sub"] += 1
        a["days"].append(r["timestamp"][:10])
    return out


def agg_slashes(rows: list[dict[str, str]]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        a = out.setdefault(r["command"], {"n": 0, "sess": set(), "hist": 0, "cat": r["category"]})
        a["n"] += 1
        a["sess"].add(r["session_id"])
        if r["source"] == HISTORY_ONLY:
            a["hist"] += 1
    return out


def load_meta(data_dir: Path) -> dict:
    path = data_dir / "meta.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def compute(data_dir: Path, repo: Path = REPO_ROOT) -> dict:
    inventory = load_inventory(data_dir, repo)
    skills_raw = load_tsv(data_dir / "skill_call_records.tsv")
    slashes_raw = load_tsv(data_dir / "slash_call_records.tsv")

    renamed: Counter = Counter()  # (old, new, kind) -> rows
    skills, dropped_skills = [], []
    for r in skills_raw:
        name = r["skill"]
        if name in ALIASES:
            renamed[(name, ALIASES[name], "skill")] += 1
            name = ALIASES[name]
        (skills if name in inventory else dropped_skills).append({**r, "skill": name})

    slashes, dropped_slashes = [], []
    for r in slashes_raw:
        cmd = r["command"]
        if r["category"] != TYPED:
            slashes.append(r)
            continue
        base = cmd.lstrip("/")
        if base in ALIASES:
            renamed[(cmd, "/" + ALIASES[base], "command")] += 1
            cmd = "/" + ALIASES[base]
        (slashes if cmd.lstrip("/") in inventory else dropped_slashes).append({**r, "command": cmd})

    return {
        "meta": load_meta(data_dir),
        "inventory_size": len(inventory),
        "skill_rows_raw": len(skills_raw),
        "slash_rows_raw": len(slashes_raw),
        "skills": skills,
        "slashes": slashes,
        "skill_table": agg_skills(skills),
        "slash_table": agg_slashes(slashes),
        "dropped_skill_table": agg_skills(dropped_skills),
        "dropped_slash_table": agg_slashes(dropped_slashes),
        "renamed": renamed,
    }


def sorted_names(table: dict[str, dict]) -> list[str]:
    return sorted(table, key=lambda k: (-table[k]["n"], k))


def headline(r: dict) -> dict:
    skills, slashes = r["skills"], r["slashes"]
    sub = sum(x["is_subagent"] == "yes" for x in skills)
    typed = [x for x in slashes if x["category"] == TYPED]
    history = [x for x in slashes if x["source"] == HISTORY_ONLY]
    return {
        "skill_total": len(skills),
        "skill_names": len(r["skill_table"]),
        "skill_sessions": len({x["session_id"] for x in skills}),
        "subagent": sub,
        "main": len(skills) - sub,
        "pct_subagent": round(sub * 100 / len(skills)) if skills else 0,
        "namespaced": sum(":" in k for k in r["skill_table"]),
        "typed_total": len(typed),
        "typed_names": len({x["command"] for x in typed}),
        "builtin_total": len(slashes) - len(typed),
        "slash_total": len(slashes),
        "history_total": len(history),
        "history_sessions": len({x["session_id"] for x in history}),
        "history_first": min((x["timestamp"][:10] for x in history), default=""),
        "history_last": max((x["timestamp"][:10] for x in history), default=""),
        "usage_in_history": sum(x["command"] == "/usage" for x in history),
    }


def skill_row(name: str, a: dict) -> str:
    days = a["days"]
    return f"| `{name}` | {a['n']} | {len(a['sess'])} | {len(a['arch'])} | {a['sub']} | {min(days)} | {max(days)} |"


def slash_row(name: str, a: dict) -> str:
    return f"| `{name}` | {a['n']} | {len(a['sess'])} | {a['hist']} | {a['cat']} |"


def render(r: dict) -> str:
    m, h = r["meta"], headline(r)
    out = [
        "# Skill 调用统计",
        "",
        f"> 数据截止：{m.get('until') or '未指定（采集到运行时为止）'}；生成：{m.get('generated_at', '未记录')}。",
        "> 由 `scripts/skill_usage/` 生成，计数规则与维护方式见该目录 README.md。",
        "",
        "## 数据范围",
        "",
        f"- transcript：主会话 {m.get('transcript_files', {}).get('top', '?')} 个文件，子代理 {m.get('transcript_files', {}).get('sub', '?')} 个文件；history {m.get('history_lines', '?')} 行。",
        f"- 应用元数据：{m.get('app_sessions', '?')} 个会话，其中归档 {m.get('archived_sessions', '?')} 个。",
        f"- 逐次记录：skill_call_records.tsv 原始 {r['skill_rows_raw']} 行，slash_call_records.tsv 原始 {r['slash_rows_raw']} 行（含清单外的行，见下文）。",
        f"- 当前清单：{r['inventory_size']} 个名字（仓库 skill 加采集时的宿主清单）。",
        "",
        "## 结论",
        "",
        f"- Skill 工具调用 **{h['skill_total']} 次**，{h['skill_names']} 个名字，涉及 {h['skill_sessions']} 个会话。",
        f"- 其中 **{h['subagent']} 次（{h['pct_subagent']}%）发生在子代理里**，主会话 {h['main']} 次。",
        f"- 带插件命名空间（如 `impl-package:review-code`）的名字 {h['namespaced']} 个。",
        f"- 手打的斜杠 skill 调用 **{h['typed_total']} 次**（{h['typed_names']} 个名字）；内置命令 {h['builtin_total']} 次不计入这一项。",
        f"- 斜杠命令里只在 history.jsonl 出现的有 {h['history_total']} 条，来自 {h['history_sessions']} 个会话（{h['history_first']} 至 {h['history_last']}），其中 `/usage` {h['usage_in_history']} 条。",
        "",
        "## 口径",
        "",
        "- Skill 调用：transcript 中 `tool_use` 的名字为 `Skill` 或 `*__Skill` 的块，取 `input.skill`，按 tool_use id 去重（快照和分叉会复制历史）。",
        "- 斜杠命令：transcript 用户消息里的 `<command-name>` 标记，按（消息 uuid，命令）去重。history.jsonl 里的斜杠条目，若同一会话在它之后 60 秒内已有同名命令的 transcript 记录则不计，其余补入并标为 history-only。",
        "- 清单：仓库 `skills/` 与 `plugin-marketplace/plugins/*/skills/`，加上采集时的宿主清单。不在清单里的名字不进入下表，列在「清单外」。",
        "- 内置命令（宿主自带）不检查清单；手打的斜杠命令按清单判断。",
        "- 改名：`ALIASES` 中的旧名计入新名（见「改名并入」）。",
        "- 次数是调用记录，不区分成功、失败或被拒绝。",
        "",
        "## Skill 工具调用",
        "",
        "| skill | 次数 | 会话数 | 归档会话数 | 子代理调用 | 首次 | 末次 |",
        "| --- | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    out += [skill_row(k, r["skill_table"][k]) for k in sorted_names(r["skill_table"])]
    out += [
        "",
        "## 斜杠命令（含内置）",
        "",
        "| 命令 | 次数 | 会话数 | 其中仅历史 | 归类 |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    out += [slash_row(k, r["slash_table"][k]) for k in sorted_names(r["slash_table"])]
    out += ["", "## 清单外（已从上表剔除）", ""]
    if r["dropped_skill_table"]:
        out += ["| skill | 次数 | 会话数 | 首次 | 末次 |", "| --- | ---: | ---: | --- | --- |"]
        for k in sorted_names(r["dropped_skill_table"]):
            a = r["dropped_skill_table"][k]
            out.append(f"| `{k}` | {a['n']} | {len(a['sess'])} | {min(a['days'])} | {max(a['days'])} |")
        out.append("")
    if r["dropped_slash_table"]:
        out += ["| 命令 | 次数 | 会话数 | 其中仅历史 |", "| --- | ---: | ---: | ---: |"]
        for k in sorted_names(r["dropped_slash_table"]):
            a = r["dropped_slash_table"][k]
            out.append(f"| `{k}` | {a['n']} | {len(a['sess'])} | {a['hist']} |")
        out.append("")
    if not r["dropped_skill_table"] and not r["dropped_slash_table"]:
        out.append("无。")
        out.append("")
    out += ["## 改名并入", ""]
    if r["renamed"]:
        out += ["| 旧名 | 新名 | 类型 | 行数 |", "| --- | --- | --- | ---: |"]
        for (old, new, kind), n in sorted(r["renamed"].items()):
            out.append(f"| `{old}` | `{new}` | {'Skill' if kind == 'skill' else '斜杠命令'} | {n} |")
    else:
        out.append("无。")
    out += [
        "",
        "## 已知问题",
        "",
        "- 清单是采集时的快照：宿主安装、卸载插件或删除 skill 后，重跑结果会变。",
        "- 宿主内置名单（采集脚本里的 `BUNDLED_SKILLS`、`BUILTIN_COMMANDS`）随宿主版本变化，需要人工核对。",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Count skill usage and write report.md.")
    parser.add_argument("data_dir", type=Path, help="capture folder with the TSV files")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="repository root for the skill inventory")
    args = parser.parse_args(argv)
    result = compute(args.data_dir, args.repo)
    out = args.data_dir / "report.md"
    out.write_text(render(result), encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
