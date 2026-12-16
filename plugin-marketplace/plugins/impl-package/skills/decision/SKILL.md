---
name: decision
description: 需要对齐客户目标、比较方向取舍，或起草、审查、修订 implementation package 的 Decision 时使用；产出选定方向、业务承诺与 Decision Gate 证据。
---

# Decision

本 Skill 拥有 Decision 的方向与业务承诺、`decision.md`、`package.yaml` 的 `assessment.decision` 事实与初始 Decision Gate。可独立调用，或由 [req-align](../req-align/SKILL.md) 进入。输入是已确认的需求、当前 D/S、repository authority 与比较依据。沿用调用方提供的 package 和 route；缺少绑定或需判断写入授权时，读 [Package Lifecycle](../req-align/references/package-lifecycle.md#定位-package)。

## 触发条件（本 Skill 负责的行）

| 产物 | 触发事实 / 条件 | 要求 | 机械检查（validate 拒绝） | 审阅判断（reviewer） |
| --- | --- | --- | --- | --- |
| Decision 深度 | `assessment.decision` 的 `route`、`viableDirections[]`、`directionChanged`、`productPromiseDelta`、`currentProductDefinition` | `route=initial` 默认完整 Focused PRD；`viableDirections` 存在真实方向比较（≥2 项）、`directionChanged=true` 或 `productPromiseDelta != none` 时写完整 Focused PRD；轻量修正（`spec-only` 且无方向/承诺变化）写精简块并指向现有产品定义；无合同影响不进入 Decision（不产生包） | `route=no-contract` 出现在 package 中拒绝；`route=spec-only` 且 `directionChanged=true` 拒绝；`initial` 或 `directionChanged=true` 或 `productPromiseDelta != none` 或 `viableDirections.length >= 2` 时缺 `decision.md` 拒绝；轻量路径缺 `currentProductDefinition` 或指向不存在文件拒绝；字段组合矛盾拒绝 | 承诺/方向是否漏报；完整 Focused PRD 六个稳定问题与质量 rubric；精简块是否只指向现有产品定义、无新方向；`currentProductDefinition` 是否足够承载承诺 |

## 流程

1. 读取 [Requirement Inputs](references/requirement-inputs.md)；依据不足时按其中的探索路由补齐。读 [Decision Gate](references/decision-gate.md) 的边界和未知项判断；需要 Focused PRD 时读 [Focused PRD](references/focused-prd.md)。
2. 说清客户要完成什么、今天卡在哪里、成功时会看到什么。查 repository instructions、product/architecture authority、现有 code/tests 与缺失知识；评估系统应承担的责任，同时保护客户今天已依赖的行为。需要修改 durable project knowledge 时，向已发现的 authority 提案并等 Owner 批准。
3. initial 从已确认的对话、截图、文档和 repository facts 捕获全部 material promises；follow-up 先读当前 Decision/Spec，再按 Requirement Inputs 调和 delta。每个承诺有当前归属、明确变更/排除或 blocker；未重复提及仍然有效，implementation candidate 不等于承诺。
4. 比较真实可行的方向，说明选定方向、Core/Capability、repo fit、delivery path 和取舍。识别左右方向的业务对象：同一对象在不同入口允许的动作或结果变化时，辨明是真实状态还是条件/展示差异；适用时读 [隐藏状态](../architecture/sub-skills/architecture-disciplines/SUB-SKILL.md#hidden-state)的对象识别方法，把行为细节留给 Spec。普通 task-scoped 只读调查直接做；需要新权限、副作用、实质成本、code spike、环境变化或 scope expansion 的阻塞调查记录为 `Decision Gate: BLOCKED`，说明需何种授权。
5. 用 [Alignment Proposal](assets/templates/alignment-proposal.md) 收束 working output；只有探索与允许的调查不能解决 intent、scope、trade-off 或 Owner 取舍时，才问一个聚焦问题。
6. 初始 bundle 只有方向、承诺边界及所有 blocking uncertainty 闭合时才 `PASSED`，否则按 Gate 持久化 `BLOCKED` 及恢复入口，不进入 Spec。正式 Decision 使用 [Decision Template](assets/templates/decision.md)，由主 thread 直接写入并验证 canonical `decision.md`；同时把方向事实写入 `package.yaml` 的 `assessment.decision`：`route`、`viableDirections[]`、`directionChanged`、`productPromiseDelta`、`currentProductDefinition`。轻量修正（`spec-only` 且无方向或承诺变化）在 `decision.md` 写精简块并指向现有产品定义，或把 `currentProductDefinition` 指向已存在的产品定义文件，不再重写完整 Focused PRD。已授权的同包 follow-up 更新 current Decision，沿用初始 approval，不重跑初始 Gate。

独立调用在 Decision 结果处停止；经 req-align 调用则返回选定方向、Spec 边界、Gate 或 follow-up 更新结果及比较依据。汇报读 [Handoff](../req-align/references/handoff.md)；需要等待调查或 Owner 时，报具体缺口和下一动作。
