# Agent Workbench 架构审阅轨规格

状态（Status）：Draft
创建时间（Created）：2026-12-07
需求来源（Requirement source）：Owner 在 2026-12-07 的对话确认
主题 slug（Topic slug）：agent-workbench-architecture-review-track
任务包 ID（Package ID）：261207-agent-workbench-architecture-review
规范任务包路径（Canonical package）：`docs/implementations/261207-agent-workbench-architecture-review/`
决策（Decision）：[decision.md](decision.md)

## Decision 门记录（Decision Gate Record）

- 结果（Result）：PASSED
- 目标落点与预期结果：Spec Gate 的 pre-plan design checkpoint 与 terminal-final mandatory Track B。
- 权威来源 / 当前状态证据：Decision §3 列出的 kickoff、req-align、architecture-review 与 do-review 文件，固定基线 `6bca52cfea360a6bd93bd8a9a1e15feeafc83548`。
- 选定方向与理由：由独立 architecture-review leaf 分别检查 pre-plan 的完整 Spec ensemble 和 terminal-final 的最终 package diff。
- Blocking-uncertainty triage / 开放问题处理结果：无阻塞问题；具体实施 seam 留给 Plan。
- Owner 决策（已解决 / 未解决）：本设计的时点与必需轨已由 Owner 确认。
- 证据位置：decision.md
- 评估人 / 日期：主控 / 2026-12-07

## Spec 设计范围

- API operations：无。
- Persistence models：无新增业务持久化模型；沿用现有 kickoff state、review ledger 和 package trail。
- Cross-module seams：`req-align` Spec Gate → architecture-review design checkpoint；`do-review` terminal-final → Track B architecture-review leaf；required review result → terminal PASS eligibility。
- Public read models：无。
- 详细合同承载：[contract-design.md](contract-design.md)（Disposition: not-required；本 Spec §2–§8 完整拥有流程行为、输入、判定和验收语义，不新增 API/DTO/persistence/seam payload shape）。

## Spec 门记录（Spec Gate Record）

- 结果（Result）：BLOCKED
- 当前设计范围已完整兑现：本文已覆盖工作流、failure 和验收范围。
- 详细合同 authority 无重复或冲突：contract-design 为 not-required，无并行精确合同。
- 八个行为合同章节完整：Draft 中已填写，待 package check-spec 校验。
- Journey、必验变体与必需套件已批准、行为合同的每条承诺有可观察证据：草案见 §7，待 Owner 审阅与 deterministic check。
- 阻塞决策 / 歧义：尚未完成 architecture-review design checkpoint 与 Owner 对书面 Spec 的审阅批准；在此之前不能进入实现规划。
- 批准人 / 日期：等待 Owner / 2026-12-07

## 1. 范围 / 权威来源 / 非目标

- 范围：initial `align` 对 Decision+Spec bundle 的 architecture-review design checkpoint；terminal-final 的 required Track B；两个路径各自的输入、dispatch 独立性、结果与 fail-closed 条件。
- 权威来源与优先级：Owner 当前批准的 Decision；本 Spec 与 `contract-design.md`；`architecture-review` 的 package checkpoint 与系统 layer map；`do-review` topology/registry/runtime；`req-align` 的 Spec Gate。若实现与本 Spec 冲突，以本 Spec 的 owner-approved contract 为准。
- 非目标：全系统架构健康审计；Ticket-level initial code review 默认添加 Track B；改变 Track A/C/Safety职责、finding triage/convergence 或外部产品行为。
- 需要确认的假设：项目架构与 layer/module map 可从当前仓库的架构文档、contracts、代码和 tests 中发现；找不到 map 时 architecture-review 如实报告 evidence gap，不臆造一份 baseline。

## 2. 术语 / 数据合同

- Architecture design checkpoint：Spec 完成之后、Plan/Tickets 产生之前，对 package 的完整 Decision+Spec contract ensemble 执行的独立 architecture-review。它只回答适用的 Q1–Q3；ticket-cut Q4 标为 `n/a` 并留给 Plan review。
- Terminal Track B：terminal-final 的独立 `architecture-review` leaf，固定最终 implementation HEAD，检查从 package base 到该 HEAD 的完整变更与对应设计合同；不是早期 checkpoint 的复用结果。
- Required result：Architecture checkpoint 只有 `PASS` 可支持阶段通过；`FAIL`、`UNCERTAIN`、缺报告、leaf 不可用或 topology 漏轨均阻断 PASS，按现有 review status taxonomy 返回确切状态。
- 规则矩阵和 Rule Matrix 均指 Spec §7 中逐条拥有 Source、Oracle、Required Suite 的验收规则清单；架构审阅应覆盖其与 Spec/contract 的一致性及对系统架构约束的适配，不重做 Track C 的逐规则行为忠实度审阅。
- 精确合同引用：本节与 [contract-design.md](contract-design.md) 的 not-required disposition；无额外 API、DTO、存储或 typed payload 合同。

## 3. 行为 / 状态机 / 工作流

| Actor / 系统 | 条件 / 状态 | 动作 / 事件 | 结果 / 下一状态 |
| --- | --- | --- | --- |
| req-align owner | Decision 已 PASSED，完整 Spec/contract/rules/Journeys 已起草，确定性 Spec 校验通过，尚未进入 Plan | 固定当前文档 revision 与项目架构依据，独立派发 architecture-review design checkpoint | Architecture reviewer 分别回答适用的 Q1–Q3，逐项提供文档或 architecture evidence；Q4 标记 `n/a — Plan/Tickets 尚未产生` |
| req-align owner | design checkpoint 返回 PASS | 与已有 Spec Gate 的合同完整性、Rule Matrix 覆盖审阅结果一起 canonicalize | 才能将 initial Spec Gate/align review 记为 clean 并 handoff 至 planning |
| req-align owner | design checkpoint 为 FAIL、UNCERTAIN、缺失或不可用 | 保留具体 finding / stop reason | Spec Gate 保持 BLOCKED/未 clean；先修 Spec 或恢复独立审阅，不进入 Plan |
| do-review orchestrator | terminal-final 创建 ReviewRun 并固定最终 implementation HEAD | 解析 mandatory Track A、Track B、Track C；按风险独立追加 Safety | A/B/C 分别派发独立 leaf；显式 topology 若遗漏 B，拒绝或标 INCOMPLETE，不能以 PASS 导出 |
| architecture-review leaf | terminal-final 输入完整 package diff、Decision、Spec、contract-design、Rule Matrix、Plan/Tickets 与可用 layer map | 执行 terminal package checkpoint；检查整体实现设计与系统架构的适配，并按 checkpoint 模板给证据化结论 | 只返回 Track B PASS/FAIL 及 architecture findings；不修改代码、不替 parent 分类 |
| do-review orchestrator | terminal Track B FAIL / UNCERTAIN / missing | 汇总 required track 状态 | terminal overall 不得 PASS；由现有 review closure/修复流程处理 |
| do-review orchestrator | Track A/B/C 均 PASS，且适用 Safety PASS，无遗漏 required track | canonicalize terminal report | 允许输出 terminal PASS |

Design checkpoint 的架构范围包括 single entry per business surface、gate granularity、shared constraints/enforcing channel，以及 Decision/Spec/contract/rules/Journeys 与现有 layer/module ownership 的整体一致性。Ticket-cut Q4 不在 Plan 前推断；Plan review 检查 Ticket ownership，terminal checkpoint 可结合最终 Plan/Tickets 再核对 ticket cut。

终审 Track B 必须基于 terminal ledger 的 fixed final HEAD 和 package base，覆盖完整包差异；不能复用 pre-plan design checkpoint、旧 Ticket review 或旧 terminal-final 的 Track B PASS。Track B 是 mandatory，不按“外层 surface 是否变化”决定是否派发。

## 4. 模块边界 / 依赖

- Owning 模块及其职责：`req-align` 拥有 Decision/Spec Gate 与 pre-plan architecture checkpoint 的时点；`architecture-review` 拥有 checkpoint 方法与结论格式；`do-review` 拥有终审 topology、Track B dispatch、ledger 和总体 verdict；`kickoff` 记录 align 阶段结果，不取代以上 Gate owner。
- Core 不变量与 Capability 暴露边界：每个 architecture verdict 对应一个固定文档或代码 comparison point；各 track 独立 dispatch；缺失证据不能变成 PASS。
- 接口与 seam：design checkpoint consumes frozen Decision/Spec/contract/rules/Journeys and project architecture evidence; terminal Track B consumes immutable ReviewRun final HEAD, package-base diff and documents; verdict returns to the owning Gate/orchestrator.
- 上游 / 下游依赖：Decision → Spec/contract ensemble → architecture design checkpoint → planning → implementation/review → terminal-final Track B → package Gate.
- 兼容或迁移窗口：旧 review ledger 不追溯补 B；现有未完成 terminal review 按其创建时的 ReviewRun 拓扑处理。新开终审必须满足 mandatory B。
- 规则层落点：not-applicable；本仓库没有适用于此流程的业务规则分册。Spec Rule Matrix 仍为本行为合同的验收 authority。

## 5. 错误边界 / 失败恢复

| 失败模式 | 可观察影响 | 隔离方式 | 重试 / 补偿 / 恢复 | Owner |
| --- | --- | --- | --- | --- |
| Design checkpoint 输入缺少 Spec ensemble 或架构依据 | 结果为 UNCERTAIN/BLOCKED，不允许 clean | 报缺失路径与 evidence，不让 reviewer 猜测 | 补齐文档/架构依据后对同一 Spec revision 重开检查 | req-align 主控 |
| Design Track B leaf 未运行、报告不完整或未独立 | Spec Gate 不能 clean | required track coverage 记录 INCOMPLETE | 派发合格独立 leaf 后重新 canonicalize | req-align 主控 |
| terminal explicit topology 缺 Track B | CLI 拒绝打开或标 INCOMPLETE；不得 PASS | topology validation | 追加 Track B 并在同一 terminal ReviewRun 正确重开/补审 | do-review parent |
| terminal Track B leaf 读到非最终 HEAD | 报告不采信 | 固定 HEAD/source blob 规则 | 在最终 HEAD 重跑 Track B | do-review parent |
| Track B 发现架构问题 | terminal FAIL 或未收敛 | findings 走现有分类、修复和复审流程 | 修复后开 required terminal review group，重新检查最终 HEAD | package implementer / do-review parent |

## 6. 约束合同

- 禁止行为：把架构检查合并给 Track A/C 同一个 leaf；用设计阶段结果替代 terminal-final Track B；仅检查最近 commit 而漏掉 base-to-final 完整包差异；终审显式 topology 省略 B 后仍报告 PASS；把 Track C 的规则覆盖审阅或 Safety 的数据安全审阅冒充架构审阅。
- Trust 与 permission 边界：architecture reviewer 只读固定源和项目架构依据；无权修改 Owner 合同、代码、数据或外部系统。
- 精度 / 归一化义务：以最终 resolved commit SHA 和 Git blob 为代码/合同事实源；所有结论引用固定路径/行或 Spec section。
- 外部 provider 义务：无。
- 负向依赖（不得依赖）：不得要求 Repo 的每个 initial Ticket review 都运行 Track B；不得依赖作者声明“已符合架构”或单一 happy path 作为证据；不得因找不到 layer map 而虚构架构规则。

## 7. 验收语义 / 验证证据

### Journeys

#### J1 架构审阅覆盖两个决策门

准备：工作区固定在实现版本；准备一份包含 Spec、contract-design、Rule Matrix、Journeys 和可发现 layer/module authority 的最小 package fixture；为终审准备含 base/head 完整 diff 的 review ledger fixture。
取证：浏览器走查

| Step | 角色 | 入口类型 | 控件 | 操作入口 | 观察表面 | 预期 | 承接 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| J1-S1 | Owner | 文件 | — | 收到 req-align 产出的完整 Decision+Spec contract ensemble | `decision.md`、`spec.md`、`contract-design.md`、Rule Matrix 与 Journeys | 文件齐全且属于同一个固定 package revision | — |
| J1-S2 | req-align 主控 | 记录 | — | Spec 确定性校验通过后，固定 ensemble 并独立调用 architecture-review design checkpoint | checkpoint report 与固定文档 revision | 报告列出 Q1–Q3 的结论和证据；Q4 明确为 Plan 前不适用；缺 evidence 时为 UNCERTAIN | architecture checkpoint report |
| J1-S3 | Owner | 文件 | — | 收到 architecture checkpoint report 与 Spec Gate 结果 | checkpoint report、Spec Gate / align 状态 | 只有架构 checkpoint PASS 且其余 Spec Gate 均通过才可 clean 并 handoff Plan；失败/缺失保持 blocked | clean Spec Gate result |
| J1-S4 | do-review orchestrator | 记录 | — | 创建 terminal-final review，固定最终 HEAD 并解析 required tracks | ledger topology / dispatch receipts | Track A、B、C 都 required，适用时再加 Safety；Track B 为独立 architecture-review leaf | final Track B report |
| J1-S5 | do-review orchestrator | 记录 | — | 用显式 terminal topology 尝试省略 B，或提交 B 缺失/非 PASS 的终审结果 | CLI status / export result | explicit omission 与缺失、FAIL、UNCERTAIN 的 B 均不能得到 terminal PASS | terminal review result |
| J1-S6 | Owner | 文件 | — | 收到完整 terminal review summary | canonical terminal summary 与 Track B report | 只有 A/B/C 和适用 Safety 都 PASS 时允许 terminal PASS | terminal PASS evidence |

### Journey 变体

- J1：不适用（本流程没有按用户权限或数据范围变化的业务分支；reviewer availability 与 evidence completeness 作为错误状态在 §5 覆盖）。

### Rule Matrix

| Rule | Source | Suite | Oracle |
| --- | --- | --- | --- |
| R1 | §3, §6 | S-align-architecture | 对 Req-align Spec Gate 的聚焦测试确认没有 architecture-review PASS 时不产生 clean/handoff；PASS 报告输入覆盖 Decision、Spec、contract-design、rules、Journeys，Q4 在 Plan 前为 n/a。 |
| R2 | §3, §4, §6 | S-terminal-track-b | do-review topology 测试确认 Track B 在默认 terminal-final required tracks 中；B 缺失、显式遗漏、FAIL 或 UNCERTAIN 都不能 PASS；B 使用独立 leaf 和 fixed final HEAD。 |
| R3 | §3, §5 | S-terminal-scope | ReviewRun/报告测试确认 Track B 覆盖 package base 到 final HEAD 的完整 diff 和同一合同集合，且不复用设计阶段或旧 HEAD 结果。 |

- 无需验收的章节：Decision 门记录（Decision Gate Record）, Spec 设计范围, Spec 门记录（Spec Gate Record）, §1, §2, §4, §6, §8, 变更说明

### Required Suites

| Suite | Kind | Scope | Entry | Environment |
| --- | --- | --- | --- | --- |
| S-align-architecture | rule | package | Req-align Spec Gate / architecture-review design checkpoint focused tests | local Python test environment |
| S-terminal-track-b | rule | package | do-review topology and terminal verdict focused tests | local Python test environment |
| S-terminal-scope | rule | package | terminal ReviewRun fixed-head/full-diff evidence tests | local Python test environment |

### 长期规则变更

Rule changes: skip

| 编号 | 动作 | 分册 |
| --- | --- | --- |

## 8. 合同一致性

- 跨章节一致性：§3 定义流程与 verdict，§5 定义缺失/失败恢复，§7 将每项必需行为映射到对应套件。
- 接口 / seam ownership：design Gate 由 req-align 拥有；terminal topology 和 PASS eligibility 由 do-review 拥有；architecture-review 只提供方法与独立判断。
- 验收覆盖：§3/§6 的 required track 与 fail-closed 约束映射到 R1–R3；ticket-cut Q4 延后到 Plan，不与 align 前置冲突。
- 剩余非阻塞假设：现有 test entry point 和 CLI seam 由 impl-planning 确认；若需要改变 canonical package contract，将以 patch amendment 记录。

## 变更说明

首版；等待 Owner 审阅书面 Spec。