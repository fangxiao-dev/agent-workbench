# 前置决策回放 · pilot-01

在 workbench 根运行，Python 3.10+。本地索引与在线出题为两个独立进程，没有从历史记录到请求体的数据通路。

- `python -I scripts/decision_replay/local.py`：从本机 Claude projects（可用 `--root` 指定）按项目目录前缀取最近修改的会话。每份记录每类最多一次，按调用 ID 去重，每类至多 10 项。状态取第二次及以后，长 Agent 返回只作候选。临时目录 blind.jsonl 保存调用和返回行号，followup.jsonl 单独记录下一条被索引的动作，可能为空，不是标准答案。
- `python -I scripts/decision_replay/local.py --index <blind.jsonl>`：逐条还原调用和截止点内对应返回，默认只打印数量。`--show <id>` 会显示私有原文，限本地私密终端使用，不分享。验证配对不代表完成正确性标注。
- `python -I scripts/decision_replay/probe.py`：本地构造 18 题。合成图依赖 Pillow 与 Arial 字体。`--synthetic` 明确联网，经运行中的本机 Magpie 仅发硬编码合成题。`--report` 离线复算已评分结果。网关若要求认证则用 MAGPIE_GATEWAY_KEY。仅在已确认 Google 预设和费率下使用。
- `~/.decision-replay/pilot-01` 为固定账本。按每百万输入 $0.10、输出免费，每请求按 40 万输入预留 $0.04，最多 25 次。失败占位、已评分跳过。勿删除账本重跑；本地预留不是供应商账单或跨机器限额。改题后不可混用旧结果。

## 片段选择实验（共用原 25 个预留槽，现已用完）

`uv run --no-project --with tiktoken python scripts/decision_replay/leverage.py` 从本机账本读取 5 个 passages-*.result 复算。`--local-index <blind.jsonl>` 只在本机按 worker 类别统计正文长度。首次使用 tiktoken 需下载公开词表。`--synthetic` 仅提交内置合成题，结果只在本机；不接受历史记录作为在线输入。每份报告对应 8 道选择题。全文、完美风险标记、精选原文三列均包含开头，按 o200k_base 计数；漏读则再加整份原文作为事后代价，不代表线上能自动发现漏报。详见[结果](../../docs/research/gemini-decision-2-2026-12-17.md)。

## 交接和上下文离线回放

- `uv run --offline --no-project --with tiktoken python scripts/decision_replay/brief_cost.py`：复算四组内置合成简报及回执，比较自由文本、紧凑模板、脚本生成的派发和返回 Token；逐侧检查事实短语，另有缺失阻塞详情的负例。只比较文本包装，不代表真实任务质量或账单。
- `uv run --offline --no-project --with tiktoken python scripts/decision_replay/context_probe.py <index.json> <blind.jsonl>`：从本机 `~/.claude/projects` 读取索引相对路径的并集，按文件内工具 ID 去重，输出工具返回预览、首次注入及压缩边界的聚合 JSON。索引来自上面的 `archive_check.py` 和 `local.py`；不保存或打印历史正文。依赖本机原索引、会话及已缓存的 o200k_base 词表，活会话追加会改变结果；索引、历史原文均不得分享。回放只模拟可见文本，补读和恢复判断不是在线实测。原样本聚合保留在 `context_metrics.json`，仅供与同样本复算对照。

相邻实验的真实票回放包含历史派发原文、具体标识与本机路径，未复制；专项计划中的四票数字只能在原机及原始材料齐全时复核，不能由这里的合成实验替代。目录精简复算继续使用本目录现有 `catalog_delta.py`，避免另建第二套统计入口。

## 终轮对照（累计 $2）

- 本地：`uv run --no-project --with tiktoken python scripts/decision_replay/archive_check.py <blind.jsonl>` 先核原有索引，再从顶层通知抽样，临时目录只保存位置和任务 ID；传返回的 index.json 可重算。仅输出聚合，标记是词法代理。跨机器计数会随留存改变。
- 合成：`uv run --no-project --with tiktoken --with pillow python scripts/decision_replay/final_run.py` 按请求哈希读取本机 final-01，缺结果则停止。首次实测需显式 `--synthetic`；不得手动清空账本。复用原 reserve 机制，独立 25 槽与 pilot-01 累加。固定合成文本和 Arial 表格在 final_cases.py，模型只接收题目。口径与实测详见设计稿最终判断。

## 六组普查

`uv run --no-project --with tiktoken python scripts/decision_replay/workflow_scan.py <index.json> <blind.jsonl>`，输入为前述 archive_check、local 生成的本地索引，`--root` 可指定 projects 根。按相对路径取并集，统计文件全部事件；同文件按工具 ID、任务 ID、响应 ID 分别去重。stdout 仅为分组总量，首跑 tiktoken 可能下载公开词表。保留索引才能重跑同一批，活会话后续追加会改变结果。抽样口径与限制见 [专项计划](../../docs/plans/2026-12-17-agent-workflow-efficiency.md)。

## 有边界的复验（在专项 worktree 根执行）

- `uv run --no-project --with mcp --with tiktoken --with pillow python scripts/decision_replay/browser_probe.py`：仅用于合成工具基准，要求本地 playwright-mcp 0.0.86 和 Edge。临时目录、隔离浏览器，文件访问只用于加载脚本内固定 HTML。A 手动全快照；B 先 find 再按 ref 核对；C 同 B 禁用自动快照。仅 `--judge-synthetic` 会从剩余的 final-01 账本按图哈希复用或请求 Decision；不传产品材料。D 是 C 的截图后处理，非新的交互轮次。输出为文本代理计数与截图哈希前缀，不是 Host 原生计费，不作为产品验收证据。
- `uv run --no-project --with tiktoken --with pytest python scripts/decision_replay/read_probe.py`：比较 6 个指定 Python 定义和整份文件，及一份临时 pytest 故障输出；不改实际套件。
- `uv run --no-project --with pytest --with pyyaml python scripts/decision_replay/control_experiment.py`：临时包状态缺失前后真实引擎输出，不操作现有包。

- `uv run --no-project --with tiktoken python scripts/decision_replay/risk_probe.py`：从 final-01 复算三组合成反例；仅首次 `--synthetic` 联网，预算与浏览器探测共用。

- `python -I scripts/decision_replay/notice_probe.py <index.json>`：只在历史顶层通知索引内统计三秒窗口及首个响应的总输入口径。

### Skill 目录精简复算

`uv run --no-project --with tiktoken --with pyyaml python scripts/decision_replay/catalog_delta.py <projects 根> <index.json> <blind.jsonl>`。使用 workflow_scan 的同一组本地索引，按路径去重。以 5c127f48 为基线，把首条有输入计量的模型响应前 skill_listing 里完整匹配的旧描述换成工作树版本，未匹配不变。只输出聚合：样本数、原始 Token 总量、减少总量、减少中位数、最小和最大值。仅传 projects 根时只算九条全局描述的独立差值。历史十条对照包含后来迁入项目的 DATEV，不能和当前九条直接比较。仅反映文本容量。
