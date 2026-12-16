# 验收合同：acceptance.yaml

Spec 阶段设计验收合同时读取。验收合同写在 `<package>/acceptance.yaml`，字段形状以 [Acceptance Template](../assets/templates/acceptance.yaml) 与 `plugin-marketplace/plugins/impl-package/references/schemas/3.7/acceptance.schema.json` 为准；`spec.md` §7 只保留标题与一行指向 `acceptance.yaml` 的引用。

## 起草顺序

先稳定行为合同（`spec.md` §1–§6、§8 与 `contract-design.yaml`），再起草 `acceptance.yaml`。起草时拿 [场景风险清单](../../../references/scenario-risk-patterns.md) 逐条提问；发现行为缺口就回到对应章节修改，再同步 `acceptance.yaml`，一起过 Spec Gate。写完后运行 `package check-spec`，清理章节引用与覆盖错误。

## journeys

- 每条 Journey 用 Owner 语言按终态定义：`id` 形如 `J<n>`，`title` 写终态。
- `preparation` 写 run 前可预置的账号、权限、种子与脚手架；无则 `null`。必须发生在步骤之间的脚手架写在该步 `operationEntry` 开头，标“（先：…）”。
- `steps[]` 写角色、入口类型（`page` / `file` / `record`）、控件（`page` 必填非空；`file`/`record` 为 `null`）、操作入口、观察表面、预期和承接（上一步交来的业务对象，无则 `null`；第 1 步恒为 `null`）。入口与表面要具体到执行者能在页面上照做，而不是只写“用户完成 X”。`id` 为 `<journeyId>-S<m>`、从 1 连续递增且全局唯一；第 1 步不能是 `record`，整条 Journey 不能全是 `record`。
- 步骤只含用户亲手做或亲自收到的事；用户看不到的行为（并发、幂等、回滚、租户隔离）归 `rules` 与 `suites`。页面已阻止、服务端路径无法从页面触发时，该步 `expected` 写页面可见的阻止表现。
- `covers[]` 显式登记本步影响的路径/文件；缺省时影响计算视为不可推出（保守按受影响处理）。
- `evidence.mode` 默认 `browser`；只有浏览器给不了的精确测量（响应时间、延迟阈值、动画时长）才写 `playwright`，此时填写 `playwrightReason`（点名 step 与测量量）与 `playwrightSteps[]`（本 Journey 的 step ID）。

## journeyVariants

涉及权限或数据范围的步骤，要问：换一个人或换一个上下文（代班、临时委派、只读角色、刚被移出的人、跨月、跨门店）来做这一步，他要读到的数据都读得到吗？结果应该是什么？

`journeyVariants[]` 每个 `stepId` 必须引用已存在的 step ID，同一 step 不重复；每项二选一：

- 写 `dataToRead`（完成这一步要读到的全部数据，含历史、跨门店和参考数据）与 `variants[]`（`actor`、`precondition`、`expected: complete | partial | reject`、`observable`、`mustVerify`；前置只写在这里，不进 `preparation`）；
- 写 `notApplicableReason`（非空理由），说明该步为何没有适用变体。整条 Journey 可指向第 1 步说明各步的角色与数据范围。按真实风险选变体，不为凑格式虚构。

必验变体是验收合同的一部分：验收时必验全部走，有变体的 Journey 至少走一个，按预期判定，在 `run-acceptance` 收口核对。

## rules 与 suites

- `rules[]` 每条写 `statement`、`source[]`（`spec.md` 章节引用：`§N`、`§N.M` 或标题原文，每项须唯一解析到 H2/H3）、`suiteId`（必须是 `suites[].id`）和 `oracle`。
- `suites[]` 每条写 `id`、`kind: rule | safety`、`scope: ticket | package`、`entry`、`environment`；`environment` 写明确字符串，evidence 按字符串精确匹配。`covers[]` 显式登记套件影响的路径/文件。
- 包级 safety 套件由 `package.yaml` 的 `assessment.riskSignals` 触发：命中 `permission-tenant-privacy` 或 `idempotency-data-integrity` 时必须至少有一个 `kind: safety, scope: package` 套件；未触及时在 `safetyRationale` 写明理由。套件清单是合同，由 Owner 在 Spec Gate 批准，Plan 之后不再补造。
- `unacceptedSections[]` 列出无需验收的 `spec.md` 章节引用，无水则 `[]`。除 §7 外，`spec.md` 每个 H2/H3 标题必须被某条规则的 `source[]` 引用（引用父章节覆盖子章节），或列入 `unacceptedSections[]`。
- `ruleChanges.mode` 为 `skip | none | changes`：仓库有长期规则编号分册（如 `HR-xxx`）时，`changes[]` 逐条列出本包新增、修改、删除的编号（`id`、`action: add | modify | remove`、`collection`），无变更写 `none`；仓库没有该机制写 `skip`。`mode=changes` 时 `changes[]` 必填非空。
- 当条件化 evidence-integrity 合同适用时，只加入相关的 false-PASS 反例到规则 oracle 与套件入口，例如：归一化掩盖比较 drift、副作用后失败、rollback/invalidation 失败、不兼容投影输入或状态 shape 漂移；这些只是示例，不是必选场景。
