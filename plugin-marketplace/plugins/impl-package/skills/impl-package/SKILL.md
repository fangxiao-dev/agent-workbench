---
name: impl-package
description: Impl-Package 的入口地图：一个需求从想法到 Gate 由 kickoff 与 dev-loop 两条 workflow 串起来，本页说明从哪条进入、各阶段由哪个 skill 承担。只导航，不代替阶段 skill 执行。
---

# Impl-Package

一次变更走两条由状态机驱动的 workflow，主控按它们给出的 `next` 推进，判断留在主控：

| workflow | 覆盖阶段 | 入口 |
| --- | --- | --- |
| `kickoff` | 需求对齐、设计与计划：想法 → 可开工 | `/kickoff` |
| `dev-loop` | 实施、审阅、验证：批准的 Plan → Gate | `$dev-loop`，`dev_loop.py status --package <包>` |

kickoff 的终点是批准的 Plan 与 Ticket；dev-loop 从 `package init` 接手。中途恢复一律先跑 `dev-loop status`。

## 阶段 skill

入口写法（`/plugin:skill`）：插件内为 `/impl-package:<name>`（宿主 native entry `impl-<name>`），仓库独立 skill 为 `$<name>`。

| 阶段 | skill（入口） | 承担 | 按需工具 |
| --- | --- | --- | --- |
| 需求对齐 | `/impl-package:req-align`（`impl-req-align`） | 判断合同影响、路由阶段、维护包生命周期和规划交接 | `$grilling` |
| 方向与行为合同 | `/impl-package:decision`（`impl-decision`）、`/impl-package:spec`（`impl-spec`） | 分别确定方向与业务承诺、行为与验收合同 | `/impl-package:review-architecture design`（方案设计）、`/impl-package:review-architecture review`（设计审查） |
| 设计与计划 | `/impl-package:impl-planning`（`impl-impl-planning`）、`/impl-package:plan-review`（`impl-plan-review`） | Plan、Ticket、DAG 及其审查 | — |
| 实施 | `/impl-package:dev-with-track`（`impl-dev-with-track`） | Ticket 状态、证据、satisfy、Gate | `$dispatcher`（`impl-dispatcher`） |
| 审阅 | `/impl-package:do-review`（`impl-do-review`） | 正式审阅状态机 | `/impl-package:review-code`（`impl-review-code`）、`/impl-package:review-code-by-spec`（`impl-review-code-by-spec`）、`/impl-package:safety-review`（`impl-safety-review`）、`/impl-package:review-architecture review`（`impl-review-architecture`，终审可选 Track B） |
| 验证 | `$run-acceptance` | Journey 走查与证据 | `$validation-harness` |
| 沉淀 | `$knowledge-manager` | 一键吸收经验与长期知识 | `/impl-package:backfill-stable-docs`（`impl-backfill-stable-docs`）、`$learn-lessons` |

合同文件（`decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、`contract-design.yaml`、`plan.yaml`、`tickets/*.yaml`、`execution-findings.yaml`）由 LLM 直接编辑后经 `package check-spec` / `package validate` 校验，字段见 `../../references/schemas/3.7/`；运行状态写入一律走 `../../scripts/impl_package_state.py`。规则见 [Composition Contract](../../references/impl-package-composition-contract.md) 与 [Current State](../../references/impl-package-current-state.md)。可视化总览见 [skill-workflow-demo.html](references/skill-workflow-demo.html)；设计原则与规格见 [workflow-over-skills](references/workflow-over-skills.md)、[审阅状态表](references/review-workflow-state-table.md)、[判断记录](references/review-decision-trail.md)、[包外审阅记录](references/review-records-outside-package.md)。改流程从这里开始。

更新于 2026-12-30，对应 impl-package 0.4.7（package formatVersion 3.7）。
