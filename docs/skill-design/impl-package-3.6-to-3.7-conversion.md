# Impl-Package 旧包转 3.7

3.7 runtime 只读 3.7 格式，不提供迁移脚本。遇到旧包（3.6 及更早）需要继续推进时，由 agent 按下面步骤当场转换，schema 与 loader 校验兜底。

## 步骤

1. **读旧包**：`decision.md`、`spec.md`（尤其 §7 的 Journeys、Journey 变体、Rule Matrix、Required Suites、无需验收章节）、`contract-design.md`、`plan.md`、`tickets/*.md`，以及存在的话 `gate.md`、`execution-findings.md`。
2. **按模板写 3.7 文件**（模板在插件 `skills/spec/assets/templates/`、`skills/impl-planning/assets/templates/`、`skills/dev-with-track/assets/templates/`）：
   - `spec.md`：保留 §1–§6、§8 行为正文；§7 只留一行指向 `acceptance.yaml` 的引用；删除头部的 Spec 设计范围与 Spec Gate 记录。
   - `acceptance.yaml`：由旧 §7 四张表转来；`准备：` → `preparation`，`取证：` → `evidence.mode`；承接 `—` → `null`。
   - `package.yaml`：Spec 设计范围转 `assessment.surfaces`；`riskSignals`、`assessment.decision` 旧包没有对应内容，由 agent 按合同与代码事实判断填写；contract-design disposition 写进 `assessment.contractDesign`。
   - `contract-design.yaml`：仅 disposition 为 `detailed` 时写，对象 ID 与 `surfaces` 一一对应。
   - `plan.yaml`：Attempt ID、Release order、Predecessors、Harness 固定行、First visible step、调度与验证。
   - `tickets/<slug>.yaml`：建设内容、预计批次、合同引用、AC、到达路径、Coverage、Blocking Dependencies；`publicationStatus: draft`。
   - `execution-findings.yaml`：存在旧文件时转。
3. **校验**：跑 `impl_package_state.py --package <pkg> package check-spec`，按报错（定位到文件与字段）逐项修正直到通过。
4. **删除旧文件**：`contract-design.md`、`plan.md`、`tickets/*.md`、`progress.md`、`gate.md`、`execution/*/execution-record.md`。旧 `gate.md` 里有 Durable Deltas 且未回刷的，先跑一次 backfill 或手工记下。
5. **有运行状态的包**：plan 设 `bundleReview.ownerApproval.status: approved` 后重新 `package init`。旧证据不搬，按需重新登记；已完成的 Ticket 重新 `ticket satisfy`（缺证据时可用 `--override "<理由>"`）。

## 参考

- 格式设计：`docs/workbench-design/impl-package-structured-package-spec.md`
- 已转换样本：`tests/fixtures/impl-package-3.7/2026-12-06-action-center-ignore-assign/`
