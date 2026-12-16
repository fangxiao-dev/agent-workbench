# Impl-Package System Design

Impl-Package 是一条可按复杂度裁剪的实施链：Decision/Spec → Plan → Ticket → current state → verification → Gate → stable-doc backfill。

设计目标是保留会影响行动的事实，而不是复制 Git 已经提供的审计能力：

- 合同文件保存行为、验收、触发事实和执行选择：`decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、`contract-design.yaml`（`detailed` 时）、`plan.yaml` / `<attempt>.patch-plan.yaml`、`tickets/*.yaml`、`execution-findings.yaml`；字段由 `references/schemas/3.7/` 与统一 loader `scripts/impl_package_runtime/package_model.py` 校验。
- `.impl-package/state.json` 保存唯一运行状态：Attempt/历史 Attempt 与 Gate 记录、Ticket 状态、evidenceIndex、activeCheckpoints、contract baseline 与 amendments；不再有 `tasks`、`resume` 或从 Plan 复制的字段。
- `progress.md`、`gate.md`、Execution Record header 不再是提交文件；`package render --view progress|gate|execution-record` 按需输出到 stdout。
- `execution/<attempt>/execution-record.jsonl` 保存追加式 judgment/执行上下文；active checkpoint 由 state 管理。
- Git 保存内容历史、旧状态和责任边界。

体系当前使用 `formatVersion: "3.7"`（Journey 验收），runtime 只读 3.7，不维护双读器或格式迁移链；旧格式 package 冻结、不再支持。

所有跨文件引用使用仓库相对路径。已知 artifact 使用固定目录或显式路径。
