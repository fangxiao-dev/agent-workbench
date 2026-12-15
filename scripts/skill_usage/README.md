# skill 调用统计

统计 Claude Code 里的 skill 调用（`Skill` 工具）和斜杠命令的次数，只保留当前仓库和宿主里真实存在的名字。采集和计数分两个脚本：

- `claude_code_adapter.py`：唯一知道 Claude Code 目录结构的地方，把宿主数据抽成 TSV。
- `count_usage.py`：只读 TSV 和仓库 skill 目录，与宿主无关，计数并生成 `report.md`。

## 输入

采集（`claude_code_adapter.py`）默认读取：

- `~/.claude/projects/**/*.jsonl`：主会话 transcript 和子代理 transcript（`subagents/` 下）。
- `~/.claude/history.jsonl`：输入历史，用来补斜杠命令。
- 桌面应用会话元数据，Windows 默认在 `%APPDATA%\Claude\claude-code-sessions`，用来取会话标题和归档状态；找不到时标题和归档留空。
- `~/.claude/skills/*/SKILL.md` 和 `~/.claude/plugins/installed_plugins.json`：宿主清单；另加脚本里的 `BUNDLED_SKILLS`（宿主内置、不在磁盘上的名字）。

计数（`count_usage.py`）读取：

- 采集目录里的 TSV、`inventory.txt`、`meta.json`。
- 仓库的 `skills/*/SKILL.md` 和 `plugin-marketplace/plugins/*/skills/*/SKILL.md`，用来判断名字是否存在。

## 运行

在仓库根目录执行，输出目录放在 `docs/research/skill-usage-<日期>`（该路径已被 `.gitignore` 忽略）：

```powershell
python scripts/skill_usage/claude_code_adapter.py docs/research/skill-usage-2026-12-15 --until 2026-12-15T00:00:00.000Z
python scripts/skill_usage/count_usage.py docs/research/skill-usage-2026-12-15
```

`--until` 是 UTC 时间，不含；不写则取到采集时为止。换机器时用 `--claude-home` 和 `--meta-root` 指定路径。

输出目录里有：`skill_call_records.tsv`、`slash_call_records.tsv`、`inventory.txt`、`meta.json`（采集参数和文件计数）、`report.md`（统计结果）。

## 计数规则

**Skill 调用**

- 取 transcript 中工具名为 `Skill` 或以 `__Skill` 结尾的 `tool_use` 块，名字取 `input.skill`。
- 每个 tool_use id 计一次。快照和分叉会复制历史，同一个 id 的多份副本只留一份。
- 没有时间戳的记录跳过；`--until` 之后的记录跳过。

**斜杠命令**

- 只取用户自己输入的文本块（用户消息的 text 块里的 `<command-name>`）。工具结果、文件内容里引用的命令文字不计。
- 按（消息 uuid，命令）去重。
- `history.jsonl` 里以 `/` 开头的条目，如果同一会话在它之后 60 秒内已有同名命令的 transcript 记录，视为已计入；其余补入，标为 `history-only`。

**副本归属**

同一次调用在分叉或恢复会话时会留下多份副本（tool_use id 或消息 uuid 相同，副本里的 `sessionId` 可能是原会话，也可能被改写成新会话）。归属规则：

1. 取多数副本记录的 `sessionId` 作为所属会话。
2. 如果这个会话自己的 transcript 里有这份副本，就用它的时间、项目和路径。
3. 否则取同样指向该会话的副本里路径排序最前的一份。

这是判断，不是可以逐条核实的事实。会话数、标题、归档相关统计会受影响；次数不受影响。

**计数（`count_usage.py`）**

- 名字不在清单里的记录不进表，列在报告的「清单外」一节。
- `ALIASES` 中的旧名计入新名。
- 内置命令（`BUILTIN_COMMANDS`）不检查清单；手打的斜杠命令按清单判断。

## 维护

- 改名：`count_usage.py` 的 `ALIASES`。
- 宿主升级后核对：`claude_code_adapter.py` 的 `BUILTIN_COMMANDS` 和 `BUNDLED_SKILLS`。
- 类别标签 `TYPED`、`BUILTIN` 在两个脚本里各有一份，改名时两处都要改。
- 测试：`python -m pytest tests/test_skill_usage.py -q`。

## 限制

- 结果随源数据变化：会话仍在增长，分叉和插件增删都会改变结果。要能复现，保留输出目录，并且用同一个 `--until` 重跑。
- 文件数（报告「数据范围」）是采集时目录里的计数，不按 `--until` 过滤。
- args 里的换行和制表符写成 `\n`、`\t`，保证一行一条记录。
- 次数是调用记录，不判断成功、失败或被拒绝。

## 隐私

输出包含会话标题、手打的命令参数和项目路径。只把输出放在 `.gitignore` 忽略的 `docs/research/skill-usage-*` 下，不要提交；仓库是公开的。
