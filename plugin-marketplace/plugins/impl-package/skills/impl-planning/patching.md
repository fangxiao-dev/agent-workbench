# Patch 与 Follow-Up 规则

Patch 归属于 package 已有 terminal gate 之后的生命周期，并继续复用 owning package-id；terminal 前的工作沿用当前 attempt。同一 Attempt 内修订 Plan/Ticket（含重切票）后，保留旧票文件，先用 `package init` 对齐 state，再用 `ticket retire` 处置旧票。initial Decision/Spec/Plan bundle approval 是同一 package 唯一的 owner approval gate。

## 进入 patch 前

1. 读取 `.impl-package/state.json` 的 `attemptHistory[].gate`，确认前一 attempt 的 verdict 为 `pass`、`fail` 或 `defer`（`package render --view gate --attempt <id>` 可读）。
2. 将 package decision/spec 与当前 module knowledge 和代码对账。
3. 分类 drift 并直接更新 current artifact：
   - implementation-only：沿用当前 Decision/Spec；
   - behavior contract：更新当前 `spec.md` / `package.yaml` / `acceptance.yaml`（及存在时的 `contract-design.yaml`），记录受影响范围并沿用 initial bundle approval；
   - decision direction：更新当前 `decision.md`、`package.yaml.assessment.decision` 与 Spec 合同文件，记录受影响范围并沿用 initial bundle approval。
4. 后续 update 直接沿用 initial bundle approval。
5. Spec 章节发生变化时，找出引用该章节的全部 Ticket 并标为受影响，按完整集合更新 follow-up 范围。

## Patch plan

- 文件名为 `YYYYMMDD-HHMM-<patch-topic>.patch-plan.yaml`，`attemptId` 与文件名前缀一致；结构同 `plan.yaml`（schema `plan.schema.json`）。
- 不覆盖 `plan.yaml`，不向历史 Ticket 文件追加本 attempt 状态。
- 需要恢复时只使用文档化 `state.json.activeCheckpoints`，compact 仅作意外耗尽兜底。
- Planned Verification 引用权威 policy；实际证据写入 `execution/<attempt>/execution-record.jsonl`，Gate 记录写入 state。

## Patch plan 最小模板

按 [Plan Template](assets/templates/plan.yaml) 填写，`package init --attempt <id> --plan <相对仓库根的路径>` 会一次性列出缺项。patch plan 至少含：

- `schemaVersion: "3.7"`、`attemptId`、`releaseOrder: none`、`predecessors`（`[]` 或已存在的 package 目录）、`summary`；
- `schedule[]` 覆盖本 attempt 的每张 Ticket；
- `harness`：`setup`、`precheck`、`cleanup`、`isolation: per-run`、`firstVisibleStep: {step, ticketId}`；
- `globalExecutionBoundary`、`plannedVerification[]`、`additionalGateCriteria[]`、`bundleReview`。

每张 patch Ticket 按 `tickets/<slug>.yaml` 模板写 `id`、`attemptId: <id>`、`title`、`publicationStatus: draft`、`scope`、`batchEstimate`、`coverage` 等全部 schema 必填字段：`coverage.journeySteps[]`、`coverage.suites[]`（两者不能同时为空）、`coverage.rules[]` 与 `coverage.requiredReview`。

patch 的 Ticket 须认领 `acceptance.yaml` 的全部 Journey step，即使改动不影响页面可观察行为：Gate 只认当前 Attempt 的走查证据，没有“沿用上一 Attempt 的 Journey”的豁免。改动不影响页面时，用一张 Ticket 认领全部 step 并在修复后版本重走，每步只提交 Gate 依赖的最少凭据（页面步 1 张截图，文件/接口步 1 个返回），其余原始产物写被 git 忽略的 `output/qa/<runId>/`。

## Patch artifacts

- 创建属于本 Attempt ID 的新 ticket 文件；ticket id 在 package 内保持唯一。
- Gate 记录在 state `attemptHistory[]` 中按 Attempt 保存，不创建 patch-gate 文件；旧判决由 state 与 Git 保留。

## Freeze

pass、fail、defer Gate 使对应 patch plan terminal/frozen。后续变化可创建新的 patch attempt，并沿用 initial bundle approval；blocked 保持 Attempt active，补证通过当前 Plan、Execution Record 与后续 Gate 表达。
