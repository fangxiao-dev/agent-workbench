---
name: decision
description: 需要对齐客户目标、比较方向取舍，或起草、审查、修订 implementation package 的 Decision 时使用；产出选定方向、业务承诺与 Decision Gate 证据。
---

# Decision

本 Skill 拥有 Decision 的方向与业务承诺、`decision.md` 和初始 Decision Gate。可独立调用，或由 [req-align](../req-align/SKILL.md) 进入。输入是已确认的需求、当前 D/S、repository authority 与比较依据。沿用调用方提供的 package 和 route；缺少绑定或需判断写入授权时，读 [Package Lifecycle](../req-align/references/package-lifecycle.md#定位-package)。

1. 读取 [Requirement Inputs](references/requirement-inputs.md)；依据不足时按其中的探索路由补齐。读 [Decision Gate](references/decision-gate.md) 的边界和未知项判断；需要 Focused PRD 时读 [Focused PRD](references/focused-prd.md)。
2. 说清客户要完成什么、今天卡在哪里、成功时会看到什么。查 repository instructions、product/architecture authority、现有 code/tests 与缺失知识；评估系统应承担的责任，同时保护客户今天已依赖的行为。需要修改 durable project knowledge 时，向已发现的 authority 提案并等 Owner 批准。
3. initial 从已确认的对话、截图、文档和 repository facts 捕获全部 material promises；follow-up 先读当前 Decision/Spec，再按 Requirement Inputs 调和 delta。每个承诺有当前归属、明确变更/排除或 blocker；未重复提及仍然有效，implementation candidate 不等于承诺。
4. 比较真实可行的方向，说明选定方向、Core/Capability、repo fit、delivery path 和取舍。识别左右方向的业务对象：同一对象在不同入口允许的动作或结果变化时，辨明是真实状态还是条件/展示差异；适用时读 [隐藏状态](../architecture/sub-skills/architecture-disciplines/SUB-SKILL.md#hidden-state)的对象识别方法，把行为细节留给 Spec。普通 task-scoped 只读调查直接做；需要新权限、副作用、实质成本、code spike、环境变化或 scope expansion 的阻塞调查记录为 `Decision Gate: BLOCKED`，说明需何种授权。
5. 用 [Alignment Proposal](assets/templates/alignment-proposal.md) 收束 working output；只有探索与允许的调查不能解决 intent、scope、trade-off 或 Owner 取舍时，才问一个聚焦问题。
6. 初始 bundle 只有方向、承诺边界及所有 blocking uncertainty 闭合时才 `PASSED`，否则按 Gate 持久化 `BLOCKED` 及恢复入口，不进入 Spec。正式 Decision 使用 [Decision Template](assets/templates/decision.md)，由主 thread 直接写入并验证 canonical `decision.md`；lightweight correction 通过后交付最小 evidence，随 Spec 记入其 Decision Gate Record。已授权的同包 follow-up 更新 current Decision，沿用初始 approval，不重跑初始 Gate。

独立调用在 Decision 结果处停止；经 req-align 调用则返回选定方向、Spec 边界、Gate 或 follow-up 更新结果及比较依据。汇报读 [Handoff](../req-align/references/handoff.md)；需要等待调查或 Owner 时，报具体缺口和下一动作。
