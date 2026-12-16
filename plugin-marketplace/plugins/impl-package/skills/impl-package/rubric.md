---
target: plugin-marketplace/plugins/impl-package/skills/impl-package
updated: 2026-08-06
---

## 已确认原则

- 只持久化会改变下一动作、阻止高影响 false PASS 或约束危险 mutation 的 current facts。
- D/S/P 只作为可选的人类可读别名，不要求因普通编辑升级；Git commit ID 是唯一版本锚点。
- 文件和 evidence 只保存仓库相对路径；已知 artifact 使用固定目录或显式路径。
- Git 承担历史与回滚，不为审计完整性建立第二套状态。
- 所有 active Attempt 有统一 state 与 Execution Record 层；Progress/Gate/Execution Record 的 Markdown 视图按需渲染，不存储。
- 计划变化只复验实际受影响的 contract/artifact；只有行为、验收、Composition、安全或 mutation authority 实质变化时才扩大复验。
- package 只有 Ticket 状态轴。
- Gate 记录保存在 state `attemptHistory[].gate`，旧判决由 state 与 Git 历史保留。

## 当前决策

### R12 · 2026-08-06

- 以“必要 current facts”为状态准入标准，删除只服务审计对账的状态与流程。
- 跨 session 比较使用批准/验证所在的 Git commit 和实际 diff。
- 活动 attempt 统一使用 `.impl-package/state.json` 的 `formatVersion: "3.7"`、attempt、attemptHistory、tickets、evidenceIndex、activeCheckpoints、acceptance 顶层字段；合同文件结构化并由 schema 与 package model 校验。
- active checkpoint 是跨 session 正常恢复入口；需要阅读时用 `package render --view progress`。
- 外围 review、handoff、preflight 和 stable-doc backfill 复用相同原则。
