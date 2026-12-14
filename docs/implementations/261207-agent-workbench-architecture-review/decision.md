# Agent Workbench 架构审阅轨需求与决策

状态（Status）：Decision Gate Passed
创建时间（Created）：2026-12-07
需求来源（Requirement source）：Owner 在 2026-12-07 的对话确认
主题 slug（Topic slug）：agent-workbench-architecture-review-track
任务包 ID（Package ID）：261207-agent-workbench-architecture-review
规范任务包路径（Canonical package）：`docs/implementations/261207-agent-workbench-architecture-review/`

本文是本任务包活动期间“聚焦需求定义 + 当前方案决策与理由”的事实源。Decision/Spec 的行为合同、checkpoint 输入和终审 topology 由 `spec.md` 与从属 `contract-design.md` 承载。

## 1. 需求定义（Focused PRD）

### 1.1 目标受益者与使用 / 调用情境

需求对齐主控、Impl-Package 设计者、代码审阅者与 Owner 使用统一的架构审阅要求，判断一个 implementation package 的完整设计和最终实现是否符合项目已有架构。

### 1.2 当前问题或机会，以及改变原因

`architecture-review` 已有 package checkpoint 方法，但其 design checkpoint 安排在 Plan/Tickets 生成之后；kickoff 的 `align` 阶段则在 planning 之前结束。与此同时，do-review 的 terminal-final Track B 当前只是可选项，显式 reviewer topology 也可能不包含它。因此 Decision+Spec 缺少一个同轮的独立架构检查，终审也不能保证有架构结论。

### 1.3 期望结果与产品 / 业务价值

Decision+Spec 进入 Plan 前，需由独立架构审阅轨核对完整 Spec ensemble（包括 `contract-design.md`、规则矩阵与 Journeys）是否适合现有系统架构；最终实现的 terminal-final 必须在最终 HEAD 上运行独立 Track B。任一必需架构检查缺失或 FAIL 时，不得把相应阶段判为通过。

### 1.4 核心产品行为或体验

`align` 的 architecture-review design checkpoint 与常规 Spec 覆盖审阅分别执行、分别报告；两个结果都 PASS 后，align 才能 clean。terminal-final 的 Track B 与 Track A、Track C 分别派发；Track B 对最终 HEAD 和整个包差异给出独立架构结论。Safety 仍按现有风险 admission 规则处理。

### 1.5 范围与边界

范围：
- Spec 完成后、Plan 开始前的 package design checkpoint。
- terminal-final 的 mandatory Track B 架构审阅。
- 与上述行为直接相关的 skill contract、topology、runtime 门禁、命令提示、状态表和聚焦测试。

非目标：
- 把每个 Ticket 的普通 initial code review 都增加 Track B。
- 运行全系统架构审计，或将 package review findings 自动变成代码修改。
- 改变 Track A、Track C 或 Safety 的职责与 admission 规则。
- 改变 review 的发现分类、收敛、报告 canonicalization 或 Owner 最终裁决权。

### 1.6 成功信号

在没有 architecture-review PASS 时，align 不得进入 Plan，terminal-final 不得导出 PASS；架构轨的输入和报告明确覆盖完整 Spec ensemble 或最终 package diff，且能被现有 CLI 和测试稳定验证。

## 2. 目标落点与合同交接

- 受影响的系统边界：`req-align` Spec Gate、`architecture-review` package checkpoint、`do-review` terminal-final topology 与 Impl-Package terminal evidence。
- Core / Capability 边界与 owner：`req-align` 拥有 Decision/Spec Gate；`do-review` 是 code review 唯一 orchestrator；`architecture-review` 提供架构检查方法；kickoff 只编排到 ready。
- 当前 Capability、调用者与延后暴露：在已有 Spec/Plan/implementation review 上增加一个独立架构证据轨，不新增产品 API 或持久化业务数据。
- 交给 Spec 阶段定义的行为与 canonical contract 范围：checkpoint 的时点、输入、问题范围、PASS/FAIL 条件和终审 mandatory topology。
- 交给 `plan.md` 解决的实施范围：如何在现有 req-align gate 与 do-review CLI/topology 中以最小代码落地并机械强制。

## 3. 知识来源 / 当前状态

- 已检查的权威来源：`skills/architecture-review/SKILL.md`、`skills/architecture-review/references/package-checkpoint.md`、`skills/req-align/SKILL.md`、`skills/req-align/references/spec-gate.md`、`skills/do-review/SKILL.md`、`skills/do-review/references/review-topology.md`、`skills/do-review/references/reviewer-registry.json`、`skills/do-review/scripts/review_rules.py`、`skills/kickoff/pipeline.json`。
- 聚焦代码 / 测试事实：当前 Track B 在 terminal-final 是可选轨；terminal_tracks 默认为 A/C；review-state-machine 对 phase 和 tracks 有确定性测试；architecture package checkpoint 的 design 输入当前包含 Decision、Spec、contract design、Plan 与 Tickets，并有 Q4 ticket-cut 问题。
- 预期但缺失的知识：无阻塞事实缺口；实现计划需进一步确认适合的 runtime Gate seam 与既有测试入口。
- 冲突或 drift：现有 architecture design checkpoint 的时点晚于 kickoff align 阶段。此 Spec 明确将其 Q1–Q3 前移到 Spec 后、Plan 前；Q4 ticket-cut 延后到 Plan review，并在终审 checkpoint 对最终 Ticket 切分再核验。
- 代码基线：`6bca52cfea360a6bd93bd8a9a1e15feeafc83548`（PR #48 当前 head）。

## 4. 约束 / Authority 边界

- 约束：每一条独立 review track 使用独立 leaf；required track 缺失、FAIL 或 UNCERTAIN 时 fail closed；architecture-review 只提出 findings，不替 Owner 决策或直接修改实现。
- 安全或外部 mutation 边界：此工作只修改仓库流程、文档、测试与本地 Git 分支；不触及运行中业务数据或外部系统写操作。

## 5. 选项 / 权衡

| 选项 | 收益 | 成本 / 风险 | 与仓库的契合度 |
| --- | --- | --- | --- |
| Spec 后单独执行 architecture-review design checkpoint，终审将 Track B 设为 mandatory | 在 planning 前检查合同架构，并在最终 HEAD 验证实现；复用现有 package-checkpoint 与 Track B leaf | 需把 design checkpoint 的 Q1–Q3 与 Plan/Ticket Q4 分时执行，并补齐 runtime 的缺轨阻断 | 高；直接复用现有 architecture-review 和 do-review topology |
| 所有 do-review initial 都默认加入 Track B | 可统一 topology | 把架构审阅扩到每张普通 Ticket，增加无关成本，也不能自然承接 req-align 的 pre-plan design checkpoint | 低；偏离 Owner 的指定检查点 |
| 仅在 req-align 和 do-review prose 中增加提醒 | 改动最小 | 没有独立轨或可机械门禁，容易遗漏且无法证明终审覆盖 | 低；不满足必需轨要求 |

## 6. 决策 / 理由

| 决策 | 理由 | Owner | 日期 |
| --- | --- | --- | --- |
| 采用独立 architecture-review design checkpoint，安排在 Spec 完成且 deterministic Spec 校验通过后、Plan 前；Q1–Q3 检查系统架构适配，Q4 ticket-cut 延后到 Plan review。 | 保持 kickoff 已确认的 `align → plan` 时序，同时让 Decision、Spec、contract、规则矩阵和 Journeys 在拆票前接受架构检查。 | Owner | 2026-12-07 |
| 将 terminal-final Track B 设为必需独立轨，在最终 HEAD 上审完整包差异；明确 topology 不得省略该轨。 | 终审需要对最终代码设计给出独立、完整的架构结论；早期设计结果不能代替最终 HEAD 审查。 | Owner | 2026-12-07 |

## 7. 开放问题 / Owner 决策 / 就绪度

### 开放问题

| 问题 | 分类 | 若未证实 / 不成立的合同影响 | 所需证据 | 可直接只读调查 | Owner / 授权或延后边界 |
| --- | --- | --- | --- | --- | --- |
| 无 | — | — | — | — | — |

### Decision 门

- 结果（Result）：PASSED
- 目标落点可回答：在 Spec Gate 与 terminal-final review topology。
- 仓库契合度已有证据：已读 architecture-review package checkpoint、req-align Spec Gate、do-review topology/runtime 和 kickoff 的阶段顺序。
- 实质选择已决定：Owner 已确认设计检查点在 Spec 后、Plan 前；终审必须有独立 Track B。
- blocking decision uncertainty 已关闭：是。
- 开放问题不阻塞 Spec：是。
- Owner 决策已记录：是，见 §6。
- 证据 / 剩余 blocker：当前 markdown/rule-based design checkpoint 与 CLI track topology 的具体 enforcement seam 交给 Plan 确认。
- 评估人 / 日期：主控 / 2026-12-07

## 8. Backfill 候选

| 可能的目标位置 | 候选洞见 | 可能长期有效的原因 |
| --- | --- | --- |

## 变更说明

首版，记录 Owner 已确认的架构审阅方向。