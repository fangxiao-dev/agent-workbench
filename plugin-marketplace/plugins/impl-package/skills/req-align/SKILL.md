---
name: req-align
description: 需求变更不确定是否影响现有合同、需要串起 Decision 与 Spec，或需要判断 initial/follow-up 和 planning 交接时使用。保留 no-contract fast path 与 package 生命周期。
---

# Requirement Alignment

本入口管理 contract impact、canonical package、D/S aliases、生命周期和 planning 交接。方向与业务承诺由 `/impl-package:decision` 拥有；可观察行为、验收（`acceptance.yaml`）、任务触发事实（`package.yaml`）与从属 `contract-design.yaml` 由 `/impl-package:spec` 拥有。

1. **判断影响。** business result、Acceptance Semantics、security/data constraints 与 mutation authority 均未变化时走 no-contract fast path：说明现行 D/S 为何继续成立，复用它们并交 owning skill。删除改变 promise 或 acceptance boundary 时仍是 contract-impacting。资料不足以分类或比较方向时，按 [探索路由](../decision/references/requirement-inputs.md#探索路由) 先补依据；只要求探索则在交付认识后结束。
2. **定位 package。** 按 [Package Lifecycle](references/package-lifecycle.md) 解析 canonical package、当前 D/S、对照 Git commit 及 initial、follow-up 或 package closure。把已确认的 follow-up 当作 delta；仅 Owner 明确声明 full replacement 才整体替换。按实际影响使下游合同、计划与证据失效。
3. **执行所需阶段。** 将当前 package、route、已确认输入及比较依据交给对应阶段；两阶段分别接受独立调用。

   | 路由 | 执行与停止点 |
   | --- | --- |
   | full：initial 默认，或 follow-up 改方向 | 执行 [Decision](../decision/SKILL.md)。initial 只在 Decision `PASSED` 后进入 [Spec](../spec/SKILL.md)；follow-up 用已确认方向更新两个 current artifact，沿用 initial approval。 |
   | decision-only：明确只做 Decision | 只执行 [Decision](../decision/SKILL.md)，返回结果及尚受影响的 Spec 范围。 |
   | spec-only：明确只做 Spec，或 follow-up 只改变行为合同 | 由 [Spec](../spec/SKILL.md#前置输入) 验证当前方向是否仍适用后执行；不适用则报告缺少的 Decision 或 Owner 取舍，不擅自切换路线。 |

4. **交接。** initial bundle 的两个 Gate 均通过且 lifecycle registration 有效时，才把同一 Spec contract ensemble 交给 `/impl-package:impl-planning`；follow-up 在受影响合同更新后沿用该 bundle approval。由 owning-stage 主 thread 直接写入 canonical artifact（`decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、`contract-design.yaml`、`plan.yaml`、`tickets/*.yaml`）、运行 `package check-spec` / `package validate` 并采信结果；更新运行状态只通过语义 CLI，implementation attempt 获批前不创建 runtime state。

汇报前读 [Handoff](references/handoff.md)：用业务语言说明变更、方向、route、Gate、阻塞和下一有效动作。写入后给出 canonical 路径和证据；Spec 被写入时同时报告 `package.yaml` 的 `assessment.decision` 事实与 `contractDesign.disposition`。只有所需合同已闭合，且 planning 无需再决定行为或数据合同，才能交接 planning。
