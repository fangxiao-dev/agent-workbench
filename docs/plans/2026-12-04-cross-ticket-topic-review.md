# 跨票专题审阅阶段（Owner 已批准，已实施）

来源：KaiSpan 包二实施主控的建议。位置：所有 Ticket 的票级审阅结束后、包级 terminal-final 前。可选阶段，不新增 Gate 条件。

## 何时开（主控判断）

票与票之间有接缝或共同主题时开，例如：同一业务事实在多条写路径上改状态；多个写入口争同一锁；一张票的输出是另一张票的输入且口径可能不同。没有就跳过。

## 对象

| 对象 | 规则 |
| --- | --- |
| 专题 ledger | `review_ledger.py create --package P --topic "<主题>" --ticket T02 --ticket T08 …`；头部多一行 `- Topic:`；与 `--terminal` 互斥；至少两张票。一个专题一个 ledger |
| 阶段 `topic` | 专题 ledger 的全范围轮（首轮、封顶接替）缺省 `topic`；plan、finding-closure 不变 |
| 轨道 | 缺省 Track A；Track C、Safety 按本次 diff 作为 `alternatives` 给出 |
| 收敛 | `topic` 组完成即收敛，**不要求新确认组**；整包 diff 由随后的 terminal-final 复核 |

## 状态转移（相对现有状态表只列差异）

| 局面 | 事件 | 现在 | 专题组 |
| --- | --- | --- | --- |
| `no-group` | open | `--phase initial`，A/C | `--phase topic`，A |
| `round-open` | 全轨 PASS，无未决 finding | `complete` | `converged` |
| `needs-verify` | verify 最后一条 | `complete` | `converged` |
| `fixing` | self-verified / downgrade 最后一条 | `complete` | `converged` |
| `needs-triage` | `triage done`（候选不成立） | `complete` | `converged` |
| `complete` | — | 开新组 | 不出现 |
| `converged` | `export --apply` | `exported` | 同左，给 ledger 的每张票写 supporting review 记录 |

`plan-*`、`capped`、5 轮上限、分诊规则不变。

## 看板（dev-loop）

- 专题组不再算进各票卡片的状态和待修数（现状：`skills/dev-loop/scripts/view.py:745` 把整个组挂到 ledger 的每张票上）。
- 看板在 Ticket 图与终审之间显示“专题审阅”块，每个专题一行；没有专题 ledger 时不显示。
- finding 用 `--ticket` 指明归属时，才出现在那张票的抽屉里。
- 主链 `pipeline.json` 不加节点；return 归属规则不变。

## 改动范围

- do-review：`review_rules.py`（阶段、轨道缺省、边）、`review_state.py`（全范围阶段、收敛判定）、`review_ledger.py`（`--topic`）、`SKILL.md` 与 `references/review-topology.md`（何时开、阶段说明）、重生成状态表。
- dev-loop：`scripts/view.py`、`scripts/view_assets/board.html`、重生成主链图。
- 测试：状态表测试加一条专题旅程（create → open → record → 分诊 → closure → export）；看板测试断言专题 finding 不重复挂票。

## 已知限制

- 导出的记录与票级审阅记录同类，机器不区分；“票级审阅先做完”靠主控遵守。
- 专题阶段是否做完不进 Gate。

## 同批工具摩擦（独立于本阶段）

| # | 现象 | 本仓库核对结果 | 建议 |
| --- | --- | --- | --- |
| E1 | `dev-loop status` 因 `git merge-base` 超时崩溃 | 属实：`skills/dev-loop/scripts/batches.py:145` 超时 3 秒且不捕获 | 放宽超时，超时按“未覆盖”降级并告警 |
| E2 | sol leaf 不写报告文件 | 原因未查；叶子 agent 定义本身有 Write | `record` 支持从 stdin 接收报告并落盘 |
| E3 | `trail append --help` 的 judgment 示例被拒 | 示例标的是 `recovery judgment`，放在 trail help 里易误读 | 把示例移到 `recovery judgment --help` |
| E4 | journey 证据约束只在报错时暴露 | “一个 run 一个 Journey”不在 `evidence add` help 里（`journey_evidence.py:334` 才报） | help 补上约束 |
