# 审阅记录移到包外（精简版）

## 目标

只做两件事：

1. do-review 的过程文件（ledger、`*.rounds.json`、各轨报告、raw 输出）写到包外一个可推算的目录。
2. review 证据由命令从现有记录生成，主控不手写字段。

**不改 Gate 语义**：收敛判定、Safety 适用判断、终审复用规则都保持 main 现状。不新增 admission 子命令，不新增 `--reused` / `--reuse-evidence` / `--reviewed-head` 参数，不改为递归检查祖先组。

## 可用性预算（验收硬标准）

主控一次普通 Ticket 正式审阅的命令数不得多于 main，且不新增必填参数。目标序列：

```text
review_ledger.py create --package P --base B --head H --source S --slug t01 --ticket T01
review_rounds.py open --ledger L --group g1 --phase initial --track "Track A"
review_rounds.py record --ledger L --report a.md          # verdict/track/head 从报告头读，当场校验
review_rounds.py close --ledger L                         # 所有轨 record 完可自动关闭，close 仍可显式调用
review_rounds.py triage ...                               # 与 main 相同
review_rounds.py export --evidence --ledger L             # group 取最新组，tickets 取 ledger 登记，environment 默认 local
impl_package_state.py evidence add                        # stdin 接上一条输出
```

- `--package` 只在 `create` 时给；ledger 头记录所属包，后续命令从 ledger 读，不必再传。
- `record` 只传 `--report`；`--verdict`、`--track` 保留为可选，传了就与报告头比对，不一致当场报错。
- `export` 的 `--group`、`--ticket`、`--environment` 都可选，缺省按上面规则推出；推不出（例如 ledger 没登记 ticket）时报错并写明要补什么。

## 目录规则

根目录（`IMPL_PACKAGE_REVIEW_HOME` 优先，必须是绝对路径，否则忽略）：

| 平台 | 默认 |
|---|---|
| Windows | `%LOCALAPPDATA%\impl-package\reviews`（缺 `LOCALAPPDATA` 时用 `~/AppData/Local`） |
| macOS | `~/Library/Application Support/impl-package/reviews` |
| 其他 | `$XDG_STATE_HOME/impl-package/reviews`（只认绝对路径），否则 `~/.local/state/impl-package/reviews` |

根目录一律 `resolve()`。包目录：`<根>/<仓库目录名>-<git common dir 绝对路径 sha256 前 8 位>/<包相对路径 sha256 前 8 位>-<包目录名>/<attempt>/`（用哈希避免 `a/b-c` 与 `a-b/c` 撞名，并控制长度）。

- 推算只有一个函数，放在 `do-review/scripts/review_ledger.py`；`review_rounds.py`、`scripts/review/codex_round.py`、dev-loop facts/view 都调它。
- 同一仓库的所有 worktree 得到同一目录。

## 证据中的路径（修上一版 P0）

state / trail 里**不存绝对路径**。包外 artifact 写成 `review-home:<相对审阅根的路径>`（正斜杠）。

- 包引擎对 `review-home:` 前缀只做语法校验（相对、无 `..`），不要求文件存在，不依赖当前机器的根目录，换机器、换平台、改 `IMPL_PACKAGE_REVIEW_HOME` 都能读 state。
- 旧的包内相对路径 `execution/<attempt>/reviews/...` 完全按 main 逻辑处理（含存在性和报告头校验）。
- 需要打开文件时（看板、export）再用当前根目录拼出绝对路径。
- `codex_round.py` 的 `review.terminal_summary` 报告路径同样写成 `review-home:` 形式。

## 兼容

- 当前 Attempt 已有的包内 ledger 继续可用，`review_rounds` 仍读同目录兄弟文件，**不做跨目录合并**（续审在哪个目录开的就留在哪个目录）。
- 看板同时读包外目录和包内 `execution/*/reviews/`，旧 Attempt 的包内记录不得报错。

## 文档

do-review `SKILL.md`、`references/review-topology.md`、`references/output-templates.md`、dev-with-track `SKILL.md`、dev-loop `SKILL.md`、`command_groups.py` / `cmd_evidence.py` 中的 review 示例，统一改成上面的命令序列和 `review-home:` 写法。不得残留 package-relative ledger 的旧说法。

## 验证

新单测：
- 三平台默认根（mock 平台与环境变量）、`IMPL_PACKAGE_REVIEW_HOME` 覆盖、相对路径的覆盖被忽略。
- 两个 worktree 推算出同一目录；`a/b-c` 与 `a-b/c` 不撞。
- `record --report` 从报告头取值；传入不一致的 `--verdict` 被拒。
- `export --evidence` 缺省参数推导；ledger 无 ticket 时给出可操作的报错。
- 登记 `review-home:` 证据后，改 `IMPL_PACKAGE_REVIEW_HOME`，`package status` 和 `gate preflight` 仍能读 state。
- 旧包内 review evidence 与 Gate 行为不变。

跑：`plugin-marketplace/plugins/impl-package` 下全部 tests、`skills/dev-loop/tests`、根目录 `tests/test_impl_package*.py` 与 `tests/test_situation_render.py`。测试全部用临时 `IMPL_PACKAGE_REVIEW_HOME`。

## 第二轮修订（包一副本验证后，Owner 2026-11-29）

不做迁移工具：旧记录不迁，新包直接按新规则开始。

### CLI 原则（硬标准）

调用者只关心三件事：**当前状态、下一步做什么（给出完整可执行命令）、出错时的原因**。每条命令的输出都必须带这三项；复杂逻辑放在内部，不让调用者感知。一个步骤只需一条命令，不要求调用者组合多条命令或手填能从已有记录推出的字段。

- 审阅批次不再需要手工 `batch register`：dev-loop 直接读审阅目录里的 ledger，票号取 ledger 头的 `Tickets`，被审版本取轮次记录。`batch register` 只保留给确有额外信息时可选使用，不出现在常规流程里。
- `review_rounds.py` 的 `open / record / triage / export / status` 输出统一带 `state`、`next`（下一条完整命令）字段；报错写明原因和改正命令。
- `view` 读不到审阅目录（例如 `IMPL_PACKAGE_REVIEW_HOME` 与建 ledger 时不同）时，在页面告警区写明当前审阅根和原因，不静默显示空。

### 语义更正

- **正式审阅证据只在审阅组收敛后导出。** “初批开发完成”不等于“审阅完成可以 satisfy”。`export --evidence` 在组未收敛（包括 do-review 要求的新组确认尚未完成）时拒绝，输出原因与 `status` 的下一步命令；收敛后才给出 `supporting`。
- **组名在审阅目录内唯一归属一个 ledger。** `open` 时组名已被同目录另一 ledger 用过即拒绝（不再只比较 Tickets）；续审回到原 ledger，换新组用 `--succeeds`。

### 看板

- 卡片轨道标签颜色不得误导：组已完成（finding 全部核实或降级、最后一轮无新设计问题）时全部显示为通过；否则每轨取该轨最新结论，若该轨 FAIL 提出的 finding 已全部核实，显示为通过。
