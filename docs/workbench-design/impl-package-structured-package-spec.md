# Impl-Package 结构化任务包设计规格（format 3.7）

本规格定义 impl-package 任务包从"LLM 手写 Markdown + runtime 正则解析"改为"合同文件结构化 + schema/脚本校验"后的文件形状、单一事实源、写入边界、校验与切换。`decision.md` 保持 Markdown；`spec.md` 的行为合同正文（§1–§6、§8）保持 Markdown；其余供机器与 agent 使用的内容结构化。示例片段来自 `.fixtures/impl-package/2026-12-06-action-center-ignore-assign/`，不修改该目录。

## 1. 结构化文件清单与 schema

### 1.1 文件清单与职责

| 文件 | 位置 | 格式 | 写入者 | 唯一职责 |
| --- | --- | --- | --- | --- |
| `decision.md` | `<package>/decision.md` | Markdown | LLM（主线程） | Owner 可读的方向、Focused PRD / 精简 Decision 与 Decision Gate 记录 |
| `spec.md` | `<package>/spec.md` | Markdown | LLM（主线程） | 行为合同正文 §1–§6、§8；§7 保留标题并只写一行指向 `acceptance.yaml` 的引用，不复制验收内容 |
| `package.yaml` | `<package>/package.yaml` | YAML | LLM（主线程） | 任务触发事实：`assessment.surfaces`、`assessment.riskSignals`、`assessment.decision`、`assessment.contractDesign`、`specGate` |
| `acceptance.yaml` | `<package>/acceptance.yaml` | YAML | LLM（主线程） | Journeys、Journey 变体、Rule Matrix、Required Suites、无需验收章节、safety 理由、长期规则变更 |
| `contract-design.yaml` | `<package>/contract-design.yaml` | YAML | LLM（主线程） | 仅 `assessment.contractDesign.disposition = detailed` 时存在；精确 API/DTO、persistence model、seam、public read model |
| `plan.yaml` / `<attempt>.patch-plan.yaml` | `<package>/` | YAML | LLM（主线程） | 一个 Attempt 的执行策略、Predecessors、harness、release order、执行边界、Planned Verification、额外 Gate 判据、bundle review |
| `tickets/<slug>.yaml` | `<package>/tickets/` | YAML | LLM（主线程）；`publicationStatus` 的 draft→approved 只由 CLI 翻转 | Ticket scope、AC、batch estimate、contract references、Coverage、typed dependencies、arrival paths、Required review |
| `.impl-package/state.json` | `<package>/.impl-package/` | JSON | 仅 CLI | 唯一运行状态：Attempt/Ticket 状态、Evidence、checkpoints、amendments、每次 Attempt 的 Gate 记录、contract baseline |
| `execution/<attempt>/execution-record.jsonl` | `<package>/` | JSONL | 仅 CLI（append） | 追加式 agent judgment / 历史记录；不含 lifecycle/Gate header |
| `execution-findings.yaml` | `<package>/execution-findings.yaml` | YAML | LLM（主线程） | 已确认的跨 Ticket/Attempt 执行发现；不含 Gate 或 progress 投影 |
| `trail.jsonl` | `<package>/.impl-package/trail.jsonl` 等既有位置 | JSONL | 仅 CLI | 既有 dispatch/return/fact/worker-return 记录，保持现有行格式，不再从 Markdown 提取 |

已退役文件：`progress.md`、`gate.md`、`execution/<attempt>/execution-record.md`、`tickets/*.md`、`plan.md`、`contract-design.md` 不再作为 3.7 包内提交文件存在；见 §2 的渲染。

### 1.2 Schema 文件位置与校验方式

Schema 定义放在插件目录 `plugin-marketplace/plugins/impl-package/references/schemas/3.7/`：

| schema 文件 | 覆盖对象 | 校验时机 |
| --- | --- | --- |
| `common.schema.json` | 共享 `$defs`：非空字符串、章节引用、路径字符串、repo-relative 路径、ID 正则、semantic version | 被其余 schema `$ref` |
| `package.schema.json` | `package.yaml` | `package validate`、`package check-spec`、`package init`、`package render`、situation 读取 |
| `acceptance.schema.json` | `acceptance.yaml` | 同上 |
| `contract-design.schema.json` | `contract-design.yaml` | 同上 |
| `plan.schema.json` | `plan.yaml` / `<attempt>.patch-plan.yaml` | `package validate`、`init`、situation |
| `ticket.schema.json` | `tickets/*.yaml` | `package validate`、`init`、Gate 检查、dev-loop facts |
| `state.schema.json` | `.impl-package/state.json` | 所有 runtime 命令、situation |
| `execution-record.schema.json` | `execution-record.jsonl` 每一行 | `evidence add`、judgment 写入、Gate、situation |
| `execution-findings.schema.json` | `execution-findings.yaml` | `package validate`、situation |

实现约定：

- 所有合同 YAML 顶层字段 `schemaVersion: "3.7"`；`state.json` 顶层 `formatVersion: "3.7"`。schema 用 JSON Schema 2020-12。
- YAML 用 `yaml.safe_load` 解析，禁止自定义 tag、重复 key（解析器或 loader 拒绝）与空文档。
- JSON Schema 只负责单文件类型、枚举、必填与局部形状；跨文件引用、章节覆盖、ID 交叉引用与 Git 检查由统一的 package model loader（新模块 `scripts/impl_package_runtime/package_model.py`）完成，所有 runtime、situation、dev-loop 都经该 loader 取规范化对象，不各自写解析。
- 校验失败输出 `file:line`（YAML 可定位时）或 JSON path 与可操作的修复提示；`package validate` 只读，不写任何文件。

### 1.3 字段、类型、必填与枚举

#### 1.3.1 `package.yaml`

| 字段 | 类型 | 必填 | 枚举 / 约束 |
| --- | --- | --- | --- |
| `schemaVersion` | string | 是 | 常量 `"3.7"` |
| `packageId` | string | 是 | 与包目录名一致的非空标识 |
| `slug` | string | 是 | 非空 |
| `created` | string(date) | 是 | `YYYY-MM-DD` |
| `assessment.surfaces` | object | 是 | 见下；四个数组均可为空 |
| `assessment.surfaces.apiOperations[]` | object `{id, summary}` | 是 | `id` 在四类 surface 内全局唯一；`summary` 非空 |
| `assessment.surfaces.persistenceModels[]` | object `{id, summary}` | 是 | 同上 |
| `assessment.surfaces.crossModuleSeams[]` | object `{id, summary}` | 是 | 同上 |
| `assessment.surfaces.publicReadModels[]` | object `{id, summary}` | 是 | 同上 |
| `assessment.riskSignals[]` | array[string] | 是 | 枚举见 1.3.2；去重 |
| `assessment.decision.route` | string | 是 | `initial \| follow-up \| spec-only \| no-contract`；`no-contract` 不产生包，出现在 `package.yaml` 中由 validate 拒绝 |
| `assessment.decision.viableDirections[]` | array[object `{id, summary}`] | 是（可为空数组） | 每个 `id` 唯一；≥2 项表示存在真实方向比较 |
| `assessment.decision.directionChanged` | boolean | 是 | — |
| `assessment.decision.productPromiseDelta` | string | 是 | `none \| add \| modify \| remove` |
| `assessment.decision.currentProductDefinition` | string \| null | 是（可为 null） | 仓库相对路径或 `decision.md` 内锚点；轻量 Decision 必填并须指向已存在文件 |
| `assessment.contractDesign.disposition` | string | 是 | `detailed \| not-required` |
| `assessment.contractDesign.reason` | string \| null | 否；`not-required` 时必填 | 非空说明 |
| `assessment.contractDesign.specSections[]` | array[string] | 否；`not-required` 时必填非空 | 章节引用，每条须唯一解析到 `spec.md` H2/H3 |
| `specGate.status` | string | 是 | `draft \| passed \| blocked` |
| `specGate.approvedBy` | string \| null | `passed` 时必填 | 非空 |
| `specGate.approvedAt` | string(date) \| null | `passed` 时必填 | `YYYY-MM-DD` |
| `specGate.blockers[]` | array[string] | 否 | `blocked` 时可列出阻塞项 |

#### 1.3.2 `assessment.riskSignals` 枚举

| 枚举值 | 对应信号 |
| --- | --- |
| `cross-scope-or-module-write` | 跨组织或跨模块写入 |
| `permission-tenant-privacy` | 权限、租户、隐私 |
| `idempotency-data-integrity` | 幂等、数据完整性 |
| `external-side-effect` | 外部副作用（外部系统写入、邮件/消息、队列、支付等） |
| `cross-package-shared-file` | 共享文件被多个包或多张 Ticket 改动 |
| `concurrency-timing-retry-recovery` | 新增并发、时序、重试或恢复语义 |
| `migration-compatibility` | schema 变更、迁移、回填、兼容窗口 |

这些值是结构化登记的包自身事实，不是风险等级，不替代审阅判断；Ticket 批次、夹具体量、验收合同缺失这类只能在审阅时判断的问题不入枚举，由 schema 必填项与 plan-review 覆盖。前五个与 Safety admission 相关，`permission-tenant-privacy`、`idempotency-data-integrity` 同时触发包级 safety 套件要求；判据来源见 §6。

#### 1.3.3 `acceptance.yaml`

| 字段 | 类型 | 必填 | 枚举 / 约束 |
| --- | --- | --- | --- |
| `schemaVersion` | string | 是 | 常量 `"3.7"` |
| `journeys[]` | array[object] | 是 | 至少 1 条；`id` 形如 `J<n>`，唯一 |
| `journeys[].id` | string | 是 | `^J\d+$` |
| `journeys[].title` | string | 是 | 非空；替代原 `#### J<n> <终态>` 的标题文本 |
| `journeys[].preparation` | string \| null | 是（可为 null） | 原 `准备：` 行文本；null 表示 none |
| `journeys[].evidence.mode` | string | 是 | `browser \| playwright` |
| `journeys[].evidence.playwrightReason` | string \| null | `mode=playwright` 时必填 | 写明测量量；须点名 step |
| `journeys[].evidence.playwrightSteps[]` | array[string] | `mode=playwright` 时必填非空 | 必须是本 Journey 的 step ID |
| `journeys[].steps[]` | array[object] | 是 | 至少 1 步；不能全是 `record` |
| `steps[].id` | string | 是 | 等于 `<journeyId>-S<m>`，`m` 从 1 连续递增，全局唯一 |
| `steps[].role` | string | 是 | 非空 |
| `steps[].entryType` | string | 是 | `page \| file \| record`；第 1 步不能是 `record` |
| `steps[].control` | string \| null | 是 | `page` 必填非空；`file`/`record` 必须为 null |
| `steps[].operationEntry` | string | 是 | 非空 |
| `steps[].observationSurface` | string | 是 | 非空 |
| `steps[].expected` | string | 是 | 非空 |
| `steps[].handoff` | string \| null | 是 | 第 1 步必须为 null；`null` 表示无承接 |
| `steps[].covers[]` | array[string] | 否 | 显式影响路径/文件；缺省时影响计算视为不可推出 |
| `journeyVariants[]` | array[object] | 是（可为空） | 每项二选一：变体块或 `notApplicableReason` |
| `journeyVariants[].stepId` | string | 是 | 必须引用已存在 step ID；同一 step 不重复 |
| `journeyVariants[].dataToRead` | string | 有 `variants` 时必填 | 要读的数据 |
| `journeyVariants[].variants[]` | array[object] | 有 `variants` 时必填非空 | `{actor, precondition, expected: complete\|partial\|reject, observable, mustVerify: boolean}` |
| `journeyVariants[].notApplicableReason` | string | 与 `variants` 互斥 | 非空理由 |
| `rules[]` | array[object] | 是 | 至少 1 条；`id` 唯一，形如 `R<n>` |
| `rules[].id` | string | 是 | `^R\d+$` |
| `rules[].statement` | string | 是 | 非空 |
| `rules[].source[]` | array[string] | 是，非空 | 章节引用：`§N`、`§N.M` 或 `spec.md` H2/H3 标题原文；每项须唯一解析到 `spec.md` 标题 |
| `rules[].suiteId` | string | 是 | 必须是 `suites[].id` |
| `rules[].oracle` | string | 是 | 非空 |
| `suites[]` | array[object] | 是 | 至少 1 个；`id` 唯一 |
| `suites[].id` | string | 是 | 非空稳定 ID |
| `suites[].kind` | string | 是 | `rule \| safety` |
| `suites[].scope` | string | 是 | `ticket \| package` |
| `suites[].entry` | string | 是 | 非空 |
| `suites[].environment` | string | 是 | 非空；evidence 按字符串精确匹配 |
| `suites[].covers[]` | array[string] | 否 | 显式影响路径/文件 |
| `unacceptedSections[]` | array[string] | 是（可为空数组） | 章节引用；每项须唯一解析到 `spec.md` H2/H3 |
| `safetyRationale` | string \| null | 无包级 safety 套件时必填 | 非空；有 `kind=safety, scope=package` 套件时可为空 |
| `ruleChanges.mode` | string | 是 | `skip \| none \| changes` |
| `ruleChanges.changes[]` | array[object] | `mode=changes` 时必填非空 | `{id, action: add\|modify\|remove, collection}`；其余 mode 必须为空数组或省略 |

#### 1.3.4 `contract-design.yaml`

仅当 `assessment.contractDesign.disposition = detailed` 时存在；文件内不重复保存 disposition 或 reason。

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `schemaVersion` | string | 是 | 常量 `"3.7"` |
| `apiOperations[]` | array[object] | 是（可为空） | `{id, caller, permission, scope, transport, request, response, idempotencyConcurrency, errors}`；`id` 全局唯一 |
| `persistenceModels[]` | array[object] | 是（可为空） | `{id, identity, fields[], nullability, relations, uniqueness, lifecycle, retention}`；`fields[]` 项含 `{name, type, nullable, note}`；`id` 全局唯一 |
| `crossModuleSeams[]` | array[object] | 是（可为空） | `{id, producer, consumer, payload, delivery, ordering, failureRecovery}`；`id` 全局唯一 |
| `publicReadModels[]` | array[object] | 是（可为空） | `{id, fields[], visibility, freshness}`；`id` 全局唯一 |

四类数组的 `id` 集合必须与 `package.yaml.assessment.surfaces` 同类别集合逐一相等；不得缺项或多项。

#### 1.3.5 `plan.yaml` / `<attempt>.patch-plan.yaml`

| 字段 | 类型 | 必填 | 枚举 / 约束 |
| --- | --- | --- | --- |
| `schemaVersion` | string | 是 | 常量 `"3.7"` |
| `attemptId` | string | 是 | 合法 Attempt ID |
| `releaseOrder` | string | 是 | `required \| none` |
| `predecessors[]` | array[string] | 是（可为空数组） | repo-relative 已存在目录；不得空项、重复或指向自身 |
| `summary` | string | 是 | 非空 |
| `schedule[]` | array[object] | 是 | `{ticketId, arrangement, sharedResources[]}`；`ticketId` 必须存在于 Tickets |
| `harness.setup` | string | 是 | 非空命令 |
| `harness.precheck` | string | 是 | 非空命令 |
| `harness.cleanup` | string | 是 | 非空命令 |
| `harness.isolation` | string | 是 | 常量 `per-run` |
| `harness.firstVisibleStep.step` | string | 是 | 必须引用 `acceptance.yaml` 中 `entryType = page \| file` 的 step |
| `harness.firstVisibleStep.ticketId` | string | 是 | 必须引用已存在 Ticket |
| `globalExecutionBoundary` | object | 是 | 必含 `rollout`、`targetBranch`、`integrationOrder`、`preGateIntegrationAuthorization`；`integrationOrder` 枚举 `gate-before-merge \| owner-approved-pre-gate-integration`；可选 `authorization`、`fileSizePolicy` |
| `plannedVerification[]` | array[object] | 是（可为空） | `{scenario, check, expected, evidenceOwners[]}`；`evidenceOwners[]` 引用已存在 Ticket ID |
| `additionalGateCriteria[]` | array[string] | 是（可为空） | 非空字符串 |
| `bundleReview.mode` | string | 是 | `admission \| full-review` |
| `bundleReview.result` | string | 是 | `pending \| cleared \| revise \| owner-decision \| admitted` |
| `bundleReview.ownerApproval.status` | string | 是 | `pending \| approved` |
| `bundleReview.ownerApproval.statement` | string \| null | `approved` 时必填 | 非空 |
| `bundleReview.ownerApproval.commit` | string \| null | 否 | Git commit ID；为空时以 `package init` 时的基线提交为绑定（见 §3） |

#### 1.3.6 `tickets/<slug>.yaml`

| 字段 | 类型 | 必填 | 枚举 / 约束 |
| --- | --- | --- | --- |
| `schemaVersion` | string | 是 | 常量 `"3.7"` |
| `id` | string | 是 | 非空稳定 Ticket ID；全包唯一；交叉引用主键，文件名不参与 ID 语义 |
| `attemptId` | string | 是 | 必须匹配所属 Attempt；非当前 Attempt 的文件由 loader 忽略 |
| `title` | string | 是 | 非空 |
| `publicationStatus` | string | 是 | `draft \| approved`；只经 `package init` 从 draft 翻为 approved，LLM 不手改 |
| `scope` | string | 是 | 建设内容 Markdown 文本，非空 |
| `batchEstimate` | object | 是 | `{batches: integer ≥ 1, rationale: non-empty string, cutPoints: array[string]}`；`batches > 1` 时 `cutPoints` 非空 |
| `contractReferences[]` | array[object] | 是（可为空） | `{file, section, entryPoint?, note}`；`file` 枚举 `spec.md \| decision.md \| contract-design.yaml` |
| `acceptanceCriteria[]` | array[object] | 是，非空 | `{id, statement, rules[], evidence}`；`id` 形如 `AC-<n>` 且票内唯一 |
| `acceptanceCriteria[].statement` | string | 是 | 非空 |
| `acceptanceCriteria[].rules[]` | array[string] | 否 | 若提供，每项必须引用 `acceptance.yaml.rules[].id` |
| `acceptanceCriteria[].evidence` | string | 是 | 非空；计划证据或 owner |
| `arrivalPaths[]` | array[object] | 是（可为空数组；为空时 `package validate` 返回 finding `ticket-arrival-path-absent`） | `{id, acceptanceCriterionId, entry, nodes[], arrival}` |
| `arrivalPaths[].nodes[]` | array[object] | 是，非空 | `{kind: EXISTS \| NEW, symbol}`；`symbol` 非空裸标识符 |
| `arrivalPaths[].acceptanceCriterionId` | string | 是 | 必须引用本 Ticket 的 AC ID |
| `coverage.journeySteps[]` | array[string] | 是（可为空数组） | 每项引用 `acceptance.yaml` step ID |
| `coverage.suites[]` | array[string] | 是（可为空数组） | 每项引用 `acceptance.yaml` suite ID；`journeySteps` 与 `suites` 不得同时为空 |
| `coverage.rules[]` | array[string] | 是（可为空数组） | 每项引用 `acceptance.yaml` rule ID |
| `coverage.requiredReview.required` | boolean | 是 | — |
| `coverage.requiredReview.reason` | string | 是 | 非空；`required=false` 时写 `none` 或理由 |
| `blockingDependencies[]` | array[object] | 是（可为空数组） | `{kind: implementation \| acceptance \| release, ticketId, note?}`；`ticketId` 必须是本 Attempt 的 Ticket；全图拒绝 cycle |

#### 1.3.7 `state.json`（format 3.7）

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `formatVersion` | string | 是 | 常量 `"3.7"` |
| `attempt` | object `{id, plan}` | 是 | `plan` 为 repo-relative `plan.yaml` / `<attempt>.patch-plan.yaml`，必须位于包内且 `attemptId` 与 `plan.yaml` 一致 |
| `attemptHistory[]` | array[object] | 是 | `{id, plan, gate, executionRecord}`；不含持久化 `lifecycle` |
| `attemptHistory[].gate` | object \| null | 是 | 终态或非终态 Gate 记录见下；`null` 表示未写 Gate |
| `gate.verdict` | string | 是 | `pass \| fail \| blocked \| defer` |
| `gate.comparisonCommit` | string | 是 | Git commit ID；terminal verdict 时等于当前 HEAD |
| `gate.reason` | string | 是 | 非空 |
| `gate.environment` | string \| null | 否 | — |
| `gate.evidence[]` | array[string] | 是（可为空数组） | repo-relative 路径或 `path#anchor` |
| `gate.durableDeltas[]` | array[object] | 是（可为空数组） | `{deltaId, statement}`；无增量时为空数组且 `noDurableDeltaReason` 必填 |
| `gate.noDurableDeltaReason` | string \| null | 无 delta 时必填 | 非空 |
| `attemptHistory[].executionRecord` | string | 是 | package-relative `execution/<attempt>/execution-record.jsonl` |
| `tickets` | object | 是 | key 为 Ticket ID；value `{state, ...}`，`state` 枚举 `PENDING \| BLOCKED \| NEEDS-REVALIDATION \| SATISFIED \| RETIRED`；RETIRED 带 `disposition: waived \| superseded` 与 evidence；其他终态字段沿用 3.6 |
| `evidenceIndex` | object | 是 | 沿用 3.6 evidence record 形状与 evidenceKey 推导；引用 IDs 改为对照 3.7 模型 |
| `activeCheckpoints` | object | 是 | 沿用 3.6 `{attempt, ticket:<id>}` 形状 |
| `acceptance.contractBaseline` | object `{head, files}` | 是 | `files` 必含 `spec.md`、`package.yaml`、`acceptance.yaml`；若存在 `decision.md`、`contract-design.yaml` 也必须列入；只允许这五个键；值为完整 Git blob hash |
| `acceptance.amendments[]` | array[object] | 是 | 沿用 3.6 amend/supersede/withdraw/confirm 语义；`affected[]` 只允许 `decision.md \| spec.md \| package.yaml \| acceptance.yaml \| contract-design.yaml` |

`lifecycle`（`active`/`frozen`）由 `attemptHistory[]` 中当前 Attempt 的 Gate verdict 推导（terminal verdict 为 `pass \| fail \| defer`），不作为字段持久化。`releaseOrder`、`harness`、`predecessors` 不再复制进 state；`plan.yaml` 是唯一声明源。

#### 1.3.8 `execution-record.jsonl`、`execution-findings.yaml`、`trail.jsonl`

- `execution-record.jsonl` 每行一个 JSON object，必填：`id`（`<attempt>-ER-<n>` 连续递增）、`seq`（等于 n）、`purpose`、`subject`、`title`、`content`（Markdown 文本）；可选：`nextAction`、`evidence[]`、`ts`。禁止 `lifecycle`、`gate` header 字段；校验按 schema 与序号连续性，不解析 Markdown header。追加由 `recovery judgment` 等 CLI 完成。
- `execution-findings.yaml` 顶层：`schemaVersion: "3.7"`、`status`（`active \| paused \| closed`）、`created`、`findings[]`；每条 finding 必填 `id`、`date`、`attempt`、`summary`、`promotion`（`decision \| spec \| execution-record \| durable-delta \| none`），可选 `reviewTrack`（`Track A \| Track B \| Track C \| Track D`）、`triagePending`、`sourceRecheckPending`、`gradingPending`（boolean）；对应 situation 现有 fact 输入（`scripts/situation.py:2646-2679`）。
- `trail.jsonl` 保持现有行格式与 rotation/append 逻辑（`state_core.py:22-23,33-34`；`attempt_store.py:69-217`），不从 Markdown 提取。

### 1.4 跨文件引用规则

| 引用 | 定义处（主键） | 引用处 | 规则 |
| --- | --- | --- | --- |
| Step ID | `acceptance.yaml.journeys[].steps[].id` | `journeyVariants[].stepId`、`rules[].source` 不作为 step、`tickets[].coverage.journeySteps[]`、`plan.yaml.harness.firstVisibleStep.step`、state evidence `stepId` | 必须存在；命名 `<J>\-S<m>` 与顺序一致；每个 step 至少被一张 Ticket 认领；`firstVisibleStep` 只能引用 `page\|file` step |
| Suite ID | `acceptance.yaml.suites[].id` | `rules[].suiteId`、`tickets[].coverage.suites[]`、state evidence `suiteId` | 必须存在；每个 `scope=ticket` suite 至少被一张 Ticket 认领；`tickets[].coverage` 的 step 与 suite 不得同时为空 |
| Rule ID | `acceptance.yaml.rules[].id` | `tickets[].acceptanceCriteria[].rules[]` | 若出现必须存在于 `acceptance.yaml.rules`；Ticket AC 可只引用 rule ID 而无需复制规则正文 |
| Ticket ID | `tickets/*.yaml` 的 `id` | `plan.schedule[].ticketId`、`plannedVerification[].evidenceOwners[]`、`harness.firstVisibleStep.ticketId`、`tickets[].blockingDependencies[].ticketId`、state `tickets` 键、evidence `ticket` | 必须存在于同一 Attempt 的 Ticket 集合；依赖图拒绝未知 ID 与 cycle；`attemptId` 不属于当前 Attempt 的 Ticket 不参与校验 |
| Surface ID | `package.yaml.assessment.surfaces` 四类数组 | `contract-design.yaml` 四类数组；`spec.md` 叙述可提名称但不作为结构主键 | 四类 ID 在 package 内全局唯一；`detailed` 时 contract-design 与 surfaces 逐类集合相等 |
| 章节引用 | `spec.md` H2/H3 标题 | `acceptance.yaml.rules[].source[]`、`unacceptedSections[]`、`package.yaml.assessment.contractDesign.specSections[]`、`tickets[].contractReferences[].section` | 解析到唯一标题（`§N`/`§N.M` 或标题原文/title 去编号）；失败报引用原文；§7 标题可被引用但不参与章节覆盖 |
| Contract entry point | `contract-design.yaml` 四类对象的 `id` | `tickets[].contractReferences[].entryPoint` | `file=contract-design.yaml` 时必须非空且命中该文件某个对象 ID；`file=spec.md\|decision.md` 时不得填写 |
| 合同文件路径 | 包内固定文件名 | `tickets[].contractReferences[].file`、state `acceptance.contractBaseline.files`、`amendments[].affected` | 只允许 `decision.md \| spec.md \| package.yaml \| acceptance.yaml \| contract-design.yaml`；其中 `spec.md`/`package.yaml`/`acceptance.yaml` 始终在 baseline；`decision.md`、`contract-design.yaml` 存在则列入 baseline；`contract-design.yaml` 只允许 `disposition=detailed` 时存在 |
| Attempt ID | `plan.yaml.attemptId` | `tickets[].attemptId`、state `attempt.id`、state `attemptHistory[].id`、evidence/plan 路径 | 当前 Attempt 三者一致；`tickets` 只加载 `attemptId` 等于当前 Attempt 的文件 |
| Evidence 引用 | `acceptance.yaml` + 模型 | state `evidenceIndex` | `journeyId/stepId/actor/entry/surface`、`suiteId/environment`、`ticket` 按 3.7 规范化模型校验，硬检查不减弱（§4 末） |
| 执行发现 | `execution-findings.yaml.findings[].id` | `execution-record.jsonl` 文本、situation fact | 仅文本引用；不形成 Gate 规则 |

### 1.5 Schema 草案

`common.schema.json` 与 `package.schema.json` 的草案（其余 schema 按 1.3.3–1.3.8 同构编写）：

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "impl-package/3.7/common.schema.json",
  "$defs": {
    "nonEmptyString": { "type": "string", "minLength": 1, "pattern": "\\S" },
    "slug": { "type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]*$" },
    "date": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
    "commit": { "type": "string", "pattern": "^[0-9a-fA-F]{7,64}$" },
    "chapterRef": { "type": "string", "minLength": 1, "pattern": "^\\S.*$" },
    "surfaceItem": {
      "type": "object",
      "additionalProperties": false,
      "required": ["id", "summary"],
      "properties": {
        "id": { "$ref": "#/$defs/slug" },
        "summary": { "$ref": "#/$defs/nonEmptyString" }
      }
    },
    "riskSignal": {
      "type": "string",
      "enum": [
        "cross-scope-or-module-write",
        "permission-tenant-privacy",
        "idempotency-data-integrity",
        "external-side-effect",
        "cross-package-shared-file",
        "concurrency-timing-retry-recovery",
        "migration-compatibility"
      ]
    }
  }
}
```

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "impl-package/3.7/package.schema.json",
  "type": "object",
  "additionalProperties": false,
  "required": ["schemaVersion", "packageId", "slug", "created", "assessment", "specGate"],
  "properties": {
    "schemaVersion": { "const": "3.7" },
    "packageId": { "$ref": "common.schema.json#/$defs/slug" },
    "slug": { "$ref": "common.schema.json#/$defs/slug" },
    "created": { "$ref": "common.schema.json#/$defs/date" },
    "assessment": {
      "type": "object",
      "additionalProperties": false,
      "required": ["surfaces", "riskSignals", "decision", "contractDesign"],
      "properties": {
        "surfaces": {
          "type": "object",
          "additionalProperties": false,
          "required": ["apiOperations", "persistenceModels", "crossModuleSeams", "publicReadModels"],
          "properties": {
            "apiOperations": { "type": "array", "items": { "$ref": "common.schema.json#/$defs/surfaceItem" } },
            "persistenceModels": { "type": "array", "items": { "$ref": "common.schema.json#/$defs/surfaceItem" } },
            "crossModuleSeams": { "type": "array", "items": { "$ref": "common.schema.json#/$defs/surfaceItem" } },
            "publicReadModels": { "type": "array", "items": { "$ref": "common.schema.json#/$defs/surfaceItem" } }
          }
        },
        "riskSignals": {
          "type": "array",
          "uniqueItems": true,
          "items": { "$ref": "common.schema.json#/$defs/riskSignal" }
        },
        "decision": {
          "type": "object",
          "additionalProperties": false,
          "required": ["route", "viableDirections", "directionChanged", "productPromiseDelta", "currentProductDefinition"],
          "properties": {
            "route": { "enum": ["initial", "follow-up", "spec-only", "no-contract"] },
            "viableDirections": {
              "type": "array",
              "items": {
                "type": "object",
                "additionalProperties": false,
                "required": ["id", "summary"],
                "properties": {
                  "id": { "$ref": "common.schema.json#/$defs/slug" },
                  "summary": { "$ref": "common.schema.json#/$defs/nonEmptyString" }
                }
              }
            },
            "directionChanged": { "type": "boolean" },
            "productPromiseDelta": { "enum": ["none", "add", "modify", "remove"] },
            "currentProductDefinition": { "type": ["string", "null"], "minLength": 1 }
          }
        },
        "contractDesign": {
          "type": "object",
          "additionalProperties": false,
          "required": ["disposition"],
          "properties": {
            "disposition": { "enum": ["detailed", "not-required"] },
            "reason": { "type": ["string", "null"], "minLength": 1 },
            "specSections": {
              "type": "array",
              "items": { "$ref": "common.schema.json#/$defs/chapterRef" }
            }
          }
        }
      }
    },
    "specGate": {
      "type": "object",
      "additionalProperties": false,
      "required": ["status"],
      "properties": {
        "status": { "enum": ["draft", "passed", "blocked"] },
        "approvedBy": { "type": ["string", "null"], "minLength": 1 },
        "approvedAt": { "type": ["string", "null"], "pattern": "^\\d{4}-\\d{2}-\\d{2}$" },
        "blockers": { "type": "array", "items": { "$ref": "common.schema.json#/$defs/nonEmptyString" } }
      }
    }
  }
}
```

单文件 schema 无法表达的规则由 loader 追加校验：`not-required` 的 `reason`/`specSections` 必填、`no-contract` 拒绝、surface ID 唯一、detailed 与 contract-design 一一对应、ID 交叉引用、章节解析与覆盖、`batchEstimate.cutPoints` 条件、Ticket 依赖 cycle、arrival path 节点符号。

### 1.6 由真实包改写的示例片段

示例来源：`.fixtures/impl-package/2026-12-06-action-center-ignore-assign/`（`spec.md:24-33,124-136,194-229`；`contract-design.md:4-5,16,40-50`；`plan.md:4-6,24-33,70-73`；`tickets/01-dismissal-and-rows.md:17-18,36-41,67-75`）。

`package.yaml`：

```yaml
schemaVersion: "3.7"
packageId: 2026-12-06-action-center-ignore-assign
slug: action-center-ignore-assign
created: 2026-12-06
assessment:
  surfaces:
    apiOperations:
      - {id: ListActionItems, summary: GET /api/v1/action-items 新增 dismissed=exclude|only；ActionItemDto 增加 canDismiss；不写状态}
      - {id: ProjectSummary, summary: GET /api/v1/action-items/project-summary 接口不变，计数沿用共用过滤}
      - {id: DismissActionItem, summary: POST /api/v1/action-items/:id/dismiss 在来源锁内写忽略行与首次审计}
      - {id: RestoreActionItem, summary: POST /api/v1/action-items/:id/restore 删除本人忽略记录并写审计}
    persistenceModels:
      - {id: ActionItemDismissal, summary: action_item_dismissals 既有表，结构不变，语义泛化}
    crossModuleSeams:
      - {id: ActionItemSource.isTaskTypeDismissible, summary: 来源声明某 taskType 是否可忽略，Action Center 消费}
    publicReadModels:
      - {id: ActionItemDto.canDismiss, summary: 所有 DTO 生产者字段语义一致}
      - {id: PendingListDismissFilter, summary: 默认列表、项目汇总、概览与 MCP 清单共用有效忽略排除}
      - {id: TodoViewRowRule, summary: 负责人行与按钮显示规则、已忽略视图}
  riskSignals:
    - permission-tenant-privacy
    - idempotency-data-integrity
    - concurrency-timing-retry-recovery
    - cross-scope-or-module-write
  decision:
    route: initial
    viableDirections:
      - {id: A, summary: 按人忽略，绑定本次出现，随事项生命周期清除}
      - {id: B, summary: 全员忽略}
      - {id: C, summary: 来源更新就重现}
    directionChanged: true
    productPromiseDelta: add
    currentProductDefinition: null
  contractDesign:
    disposition: detailed
    reason: 多个 operation 与前端共享同一 DTO 字段、同一张持久化表和来源声明接口，精确形状集中在此
    specSections: []
specGate:
  status: passed
  approvedBy: 独立审阅者复验清零 + 主控
  approvedAt: 2026-12-06
  blockers: []
```

`acceptance.yaml`（节选 J1、R1、R3 与两个套件）：

```yaml
schemaVersion: "3.7"
journeys:
  - id: J1
    title: 店长忽略现金对账待办并恢复
    preparation: 门店店长账号 A（长期持有 billing.invoice.approve、billing.daily_cash.read 与 action.item.manage，管理范围含该门店）；种子账套含一笔 2026-12-01 结算，期初与上一笔期末不一致，已生成对账待办；同门店另一名有同样权限的成员账号 B；两者浏览器会话分开
    evidence:
      mode: browser
      playwrightReason: null
      playwrightSteps: []
    steps:
      - id: J1-S1
        role: 店长 A
        entryType: page
        control: “现金日报”项目行 → 展开待办
        operationEntry: /workspace/todos
        observationSurface: 对账待办行
        expected: 显示标题、“处理”、“分配负责人”、“忽略”，没有“负责人：未分配”文字
        handoff: null
      - id: J1-S2
        role: 店长 A
        entryType: page
        control: 忽略
        operationEntry: 同一行
        observationSurface: 现金日报项目行与角标
        expected: 该行消失，项目件数减 1
        handoff: 待办 ID
      - id: J1-S3
        role: 成员 B
        entryType: page
        control: “现金日报”项目行 → 展开待办
        operationEntry: /workspace/todos（先：用 B 的账号打开）
        observationSurface: 同一待办
        expected: 仍然显示，件数不变，不受 S2 影响
        handoff: 待办 ID
      - id: J1-S4
        role: 店长 A
        entryType: page
        control: 视图下拉选“已忽略”
        operationEntry: /workspace/todos
        observationSurface: 已忽略列表
        expected: 平铺出现该待办，行首有勾选框，顶部有“全选（当前页）”“恢复所选”，行按钮为“恢复”和“处理”，没有项目汇总导航
        handoff: 待办 ID
      - id: J1-S5
        role: 店长 A
        entryType: page
        control: 恢复
        operationEntry: 已忽略视图同一行
        observationSurface: 已忽略列表
        expected: 该行消失
        handoff: 待办 ID
      - id: J1-S6
        role: 店长 A
        entryType: page
        control: 视图下拉选“活跃中”
        operationEntry: /workspace/todos
        observationSurface: “现金日报”项目行
        expected: 待办回到活跃中列表，件数加 1
        handoff: 待办 ID
journeyVariants:
  - stepId: J1-S2
    dataToRead: 成员对该门店的账单审核权限与现金读取权限
    variants:
      - actor: 持有权限的店长 A
        precondition: 待办可见、来源可忽略
        expected: complete
        observable: 行消失、计数减 1
        mustVerify: true
      - actor: 同门店另一名成员 B
        precondition: 同上，B 未忽略
        expected: complete
        observable: B 的页面仍显示该待办（J1-S3）
        mustVerify: true
  - stepId: J2-S1
    notApplicableReason: 纯展示或无新增权限边界
rules:
  - id: R1
    statement: 忽略只对本人生效，不改事项状态与业务事实，不影响他人列表与计数
    source: ["§2", "§3"]
    suiteId: S-dismiss-int
    oracle: 成员 A 忽略后 A 的列表与项目汇总不含该事项，成员 B 不变；action_items 行与来源表无变化；同组织其他成员的记录不被改动
  - id: R3
    statement: 忽略幂等：重复忽略不重复写、不重复审计
    source: ["§3"]
    suiteId: S-dismiss-unit
    oracle: 连续两次 dismiss，表一行、审计一条
suites:
  - id: S-dismiss-unit
    kind: rule
    scope: ticket
    entry: 新增 apps/api/src/action-center/action-item-dismissal.service.spec.ts（幂等、状态与有效期分支）
    environment: vitest 单元（无数据库）
    covers: [apps/api/src/action-center]
  - id: S-dismiss-int
    kind: safety
    scope: package
    entry: 新增 apps/api/src/action-center/action-item-dismissal.integration.spec.ts（沿用 action-center-sync.service.spec.ts、daily-missing-source.integration.spec.ts 的夹具）
    environment: vitest 集成，local-test 本地 Postgres
    covers: [apps/api/src/action-center]
unacceptedSections: ["§8"]
safetyRationale: 触及租户隔离（成员 / 组织复合外键、跨组织拒绝）、可见性（忽略只作用于本人可读事项）、并发（来源锁内串行）与数据完整性（生命周期清除），由 S-dismiss-int 作为包级 safety 套件覆盖
ruleChanges:
  mode: none
  changes: []
```

`spec.md` 的 §7 替换为：

```markdown
### 示例：spec.md §7（只留引用）

见 [acceptance.yaml](acceptance.yaml)。本标题保留供章节引用与覆盖检查；本文件不复制验收内容。
```

`contract-design.yaml`（节选）：

```yaml
schemaVersion: "3.7"
apiOperations:
  - id: DismissActionItem
    caller: 已登录用户成员（actorType=user）；订阅可用；本人可读该事项（canReadActionItem）；不新增 permission key
    permission: 沿用既有；不新增 permission key
    scope: 事项所属来源锁内
    transport: POST /api/v1/action-items/:id/dismiss，:id 为 URL 编码 dedupeKey
    request: 无 body
    response: DismissActionItemResponseDto { dedupeKey: string; dismissed: true }（既有）
    idempotencyConcurrency: 天然幂等；createMany skipDuplicates；仅首次插入写审计；在事项来源锁内重读事项状态并判定
    errors: 404 ACTION_ITEM_NOT_FOUND；409 ACTION_ITEM_DISMISS_NOT_ALLOWED；403 ACTION_ITEM_DISMISS_FORBIDDEN；订阅不可用沿用既有
persistenceModels:
  - id: ActionItemDismissal
    identity: 表 action_item_dismissals；主键 id；唯一 (organizationId, membershipId, dedupeKey)、(organizationId, id)
    fields:
      - {name: id, type: text, nullable: false, note: 主键}
      - {name: organizationId, type: text, nullable: false, note: 租户}
      - {name: membershipId, type: text, nullable: false, note: 忽略的成员}
      - {name: dedupeKey, type: text, nullable: false, note: 对应 action_items.dedupe_key}
      - {name: businessDate, type: date, nullable: false, note: 仅作信息，不再用于过期判断}
      - {name: createdAt, type: timestamp, nullable: false, note: 忽略时间}
    nullability: 字段均非空
    relations: 外键组织、(organizationId, membershipId) → 成员；不引用 action_items
    uniqueness: (organizationId, membershipId, dedupeKey)；(organizationId, id)
    lifecycle: dismiss 插入；restore 删除本人记录；同步在创建 / 重开前与关闭后按 (organizationId, dedupeKey) 清除；普通更新不清除；记录不可更新
    retention: 历史“今天没填”忽略行保留；AuditLog 不物理删除
crossModuleSeams: []
publicReadModels: []
```

`tickets/01-dismissal-and-rows.yaml`（字段片段）：

```yaml
schemaVersion: "3.7"
id: aci-01
attemptId: initial
title: 忽略机制与待办页界面
publicationStatus: draft
scope: 让成员能在待办页忽略 / 恢复“每日现金账需要对账”与“今天没填”三类待办，并让待办行只在有责任人时显示“负责人”
batchEstimate:
  batches: 4
  rationale: 机械搬运先于行为改动；后端、前端、Journey 扩充分切
  cutPoints:
    - 补特征测试并机械搬运，独立提交、纯移动
    - 后端来源声明、dismiss 持来源锁、restore、dismissed 查询、canDismiss、同步清除、审计
    - 前端行与按钮、已忽略视图、负责人行、缓存刷新、折叠行测试
    - 在 aci-02 的造数上扩充折叠账单待办与 precheck，走 J1–J3
contractReferences:
  - file: spec.md
    section: "§3"
    note: 忽略、恢复、生命周期清除、列表过滤、前端行与视图的全部动作
  - file: spec.md
    section: "§2"
    note: 不变量 I1–I3、本次出现与来源锁
  - file: contract-design.yaml
    entryPoint: DismissActionItem
    note: DismissActionItem、RestoreActionItem、ListActionItems（扩展）
  - file: contract-design.yaml
    entryPoint: ActionItemDismissal
    note: Canonical persistence model
acceptanceCriteria:
  - id: AC-1
    statement: 忽略与恢复只对本人生效：忽略后本人默认列表与项目汇总不含该事项、他人不变；重复忽略不重复写、不重复审计；restore 只删本人记录，无记录返回 restored:false，来源取消声明后已有忽略失效，删除与审计同事务（R1–R4）
    rules: [R1, R3]
    evidence: S-dismiss-int（真实事务与权限）、S-dismiss-unit（幂等与分支）
arrivalPaths:
  - id: AP-1
    acceptanceCriterionId: AC-1
    entry: POST /api/v1/action-items/:id/dismiss
    nodes:
      - {kind: EXISTS, symbol: dismissActionItem}
      - {kind: NEW, symbol: ActionItemDismissalService}
    arrival: action_item_dismissals 一行与审计
coverage:
  journeySteps: [J1-S1, J1-S2, J1-S3, J1-S4, J1-S5, J1-S6, J2-S1, J2-S2, J2-S3, J3-S1, J3-S2, J3-S3]
  suites: [S-dismiss-unit, S-source-unit, S-dismiss-int, S-web-todos]
  rules: [R1, R3]
  requiredReview:
    required: true
    reason: 命中 material risk：租户隔离、来源锁并发与生命周期清除、数据完整性、机械搬运等价性 → do-review 的 safety 轨 + code 轨
blockingDependencies: []
```

`plan.yaml`（字段片段）：

```yaml
schemaVersion: "3.7"
attemptId: initial
releaseOrder: none
predecessors: []
summary: 两张 Ticket，单份 plan：aci-01 忽略机制与界面（后端、已忽略视图、负责人行、折叠行测试），aci-02 已完成营业日页入口与 Journey 造数
schedule:
  - ticketId: aci-01
    arrangement: 四批，见 Ticket；第一批机械搬运先于任何行为改动；批次 4（Journey 走查）排在 aci-02 的造数落地之后
    sharedResources: [与 aci-02 无源码写集重叠；Journey 造数脚本由 aci-02 建、aci-01 批次 4 扩充]
  - ticketId: aci-02
    arrangement: 两批：先建 ac-j1 旅程接线与现金路径造数，再改完成页入口；可与 aci-01 批次 1–3 并行
    sharedResources: [页面文案改动只经新文件里的共享链接构造；不往 daily-cash-center.tsx 增加功能]
harness:
  setup: pnpm qa:journey --journey ac-j1 --run <runId> --isolated
  precheck: pnpm qa:journey:check --journey ac-j1 --run <runId> --isolated
  cleanup: pnpm qa:journey:cleanup --run <runId> --isolated
  isolation: per-run
  firstVisibleStep: {step: J4-S1, ticketId: aci-02}
globalExecutionBoundary:
  rollout: 无数据库迁移、无新增 env、无外部写入；接口变更在功能分支本地生成，合入 develop 后由集成分支重新生成并提交
  targetBranch: 从最新 origin/develop 新建功能分支，PR base 为 develop
  integrationOrder: owner-approved-pre-gate-integration
  preGateIntegrationAuthorization: null
  fileSizePolicy: action-items-workspace.tsx 拆到 800 行以下后从 tooling/file-size-baseline.json 删除；名单只减不增
plannedVerification:
  - scenario: 契约一致
    check: 本地 pnpm openapi:export → pnpm contracts:generate → pnpm --filter @kaispan/web typecheck
    expected: 前端对 canDismiss、dismissed 参数、restore 接口类型通过
    evidenceOwners: [aci-01]
  - scenario: 包级 safety（S-dismiss-int）
    check: pnpm test:integration --spec apps/api/src/action-center/action-item-dismissal.integration.spec.ts
    expected: 租户与权限拒绝、来源锁串行、生命周期清除、失败回滚、恢复事务、大量历史记录夹具通过
    evidenceOwners: [aci-01]
additionalGateCriteria: []
bundleReview:
  mode: full-review
  result: cleared
  ownerApproval:
    status: pending
    statement: null
    commit: null
```

## 2. 单一事实源与按需渲染

### 2.1 现有重复存储与新归属

| 事实 | 现状位置 | 3.7 唯一归属 | 处理 | 证据 |
| --- | --- | --- | --- | --- |
| Gate verdict、Attempt、comparison commit | `gate.md` header；`state.attemptHistory[].gate` 只有部分字段 | `state.json.attemptHistory[].gate`（verdict、comparisonCommit、reason、environment、evidence、durableDeltas、noDurableDeltaReason） | 删 `gate.md` 提交文件；Gate 记录一次写入 state | `references/impl-package-current-state.md:8-10`；`attempt_store.py:240-257`；`cmd_gate.py:372-390` |
| Attempt lifecycle | `gate.md` 推导；`progress.md` 复写；Execution Record header 复写；state `attemptHistory[].lifecycle` | 从 state `attemptHistory[].gate.verdict` 推导 | 不持久化 lifecycle；删除 `_set_execution_record_status`、progress/ER header 投影 | `attempt_store.py:253-257,327-332`；`acceptance.py:340-355` |
| Owner Summary、Journey reach、suite 通过数、amendments 统计 | `gate.md` 的 `## Owner Summary`；`progress.md` | 从 state + `acceptance.yaml` + evidence 派生 | 不再存储；`package render` 按需输出 | `cmd_gate.py:275-323`；`acceptance.py:286-334` |
| Durable Deltas / no-delta reason | `gate.md` 的 `## Durable Deltas`（又被 `collect_sources.py` regex 读取） | `state.json.attemptHistory[].gate.durableDeltas[]` / `noDurableDeltaReason` | 删 Markdown 段落；backfill 从 state 读取 | `collect_sources.py:32-36,129-162,241-247` |
| Progress 投影 | `progress.md` 提交文件，validate 要求与渲染结果逐字一致 | 无存储；`package render --view progress` stdout 派生 | 删文件、删漂移门与 `package refresh-progress` | `acceptance.py:286-355`；`cmd_package.py:263-267`；`current-state.md:88,92` |
| Execution Record header / lifecycle | `execution/<attempt>/execution-record.md` 的 `- Attempt/- Lifecycle/- Gate` header 与章节 | `execution/<attempt>/execution-record.jsonl` 仅保存 judgment/history；lifecycle/Gate 归 state | 删 Markdown parser 与 header 同步；`package render --view execution-record` 供人阅读 | `attempt_store.py:269-332` |
| Plan 的 Predecessors、Harness、Release order | `plan.md` 固定行 + `state.predecessors` + `state.acceptance.releaseOrder/harness` | `plan.yaml`（或 patch plan）唯一声明 | state 不再复制三组值 | `plan_tickets.py:47-72,108-140,158-191`；`validate_state.py:125-143,249-251`；`cmd_package.py:217-218` |
| Ticket Coverage、Required review | `tickets/*.md` 的 `## Coverage`，由 `spec_journey._ticket_coverage` 解析 | `tickets/<slug>.yaml` 的 `coverage` | 删 Markdown 解析；loader 读结构化字段 | `spec_journey.py:341-380` |
| Spec §7 验收三表与无需验收行 | `spec.md §7`，由 `_journey_spec_text` 解析 | `acceptance.yaml` | `spec.md §7` 只留一行引用；章节标题仍参与覆盖检查 | `spec_journey.py:178-289`；`references/impl-package-composition-contract.md:67-91` |
| Spec 设计范围、Status/元数据、Spec Gate 记录 | `spec.md` 顶部与 `Spec 设计范围`、`Spec Gate Record` | `package.yaml` 的 `surfaces`、`specGate`、`contractDesign`；`decision.md` 保留 Decision Gate 记录 | `spec.md` 只保留行为合同正文；删重复字段 | `skills/spec/assets/templates/spec.md:3-42` |
| Plan/Ticket bundle approval | `plan.md` 的 `Bundle Review & Approval` + Owner approval 记录 | `plan.yaml.bundleReview`；`state.contractBaseline.head` 记录 init 基线，不存 approval 字段 | state 与 Plan 不双写 approval；Plan YAML 唯一承载 | `plan.md:68-73`；`plan_tickets.py:158-191` |
| Ticket publication status | `tickets/*.md` 的 `Publication Status` 行，由 `_approve_ticket` 重写 | `tickets/*.yaml.publicationStatus`，仅 `package init` 翻转 | state 不存 Ticket 合同字段，只存运行状态 `tickets[id].state` | `attempt_store.py:260-266` |
| impact 覆盖路径 | Entry / step 文本里的 `covers:` 或路由 token 猜测 | `acceptance.yaml` 的 `suites[].covers[]`、`steps[].covers[]` | 删文本猜测；只保留路径相交计算 | `impact.py:1-12,27-71` |
| 执行发现 | `execution-findings.md` Markdown 章节 | `execution-findings.yaml` | 结构化读取；不存 Gate/progress 投影 | `situation.py:1429-1482,2646-2679` |

### 2.2 按需渲染、不再提交的 Markdown

以下 Markdown 不再作为包内提交文件，只由 `package render` 按需输出到 stdout（不写回包，不要求工作区干净，不改变 Git 历史）：

| 视图 | 数据来源 | 渲染命令 |
| --- | --- | --- |
| progress | state（生命周期、Ticket 状态、evidence、checkpoints、attempt history）+ acceptance 模型 | `python <plugin>/scripts/impl_package_state.py --package <package> package render --view progress [--attempt <id>]` |
| gate | state `attemptHistory[].gate`（含 Owner Summary 派生内容、Evidence、Durable Deltas） | `python <plugin>/scripts/impl_package_state.py --package <package> package render --view gate [--attempt <id>]` |
| execution-record | `execution/<attempt>/execution-record.jsonl` | `python <plugin>/scripts/impl_package_state.py --package <package> package render --view execution-record [--attempt <id>]` |

规则：

- `--attempt` 省略时取 `state.attempt.id`；指定历史 Attempt 时从 `attemptHistory` 与对应 JSONL 读取，不存在报错。
- 渲染是只读命令，stdout 只有 Markdown，stderr 才放诊断；不再支持把渲染结果写回包文件。`package refresh-progress` 退役；调用时报错并提示 `render --view progress`。`package validate` 不再比较 `progress.md` 或 Execution Record header。
- 需要人工查阅时由调用者自行重定向到临时文件或终端，不进入 version control；`gate` 视图包含原 `Owner Summary` 的全部字段。

## 3. 写入方式

### 3.1 合同文件：LLM 直接编辑 + validate

适用文件：`decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、`contract-design.yaml`、`plan.yaml` / `<patch-plan>.yaml`、`tickets/*.yaml`、`execution-findings.yaml`。

- 由 owning skill 的主线程直接使用文件编辑工具写入完整文件，然后运行 `package check-spec`（Spec 阶段，无需 state）与 `package validate`（有 state 时）；失败输出定位到文件与字段/章节，LLM 修正后重跑。
- 合同文件不提供逐字段 CLI 写入器。理由：这些文件的核心内容是语义声明与 Owner 可读文本，LLM 本来就是作者；schema + loader 承担机械校验，Git 承担历史、review 与回滚；避免为嵌套的 Journey/rule/ticket/contract 设计一套与 schema 重复的 CLI 参数面，也避免两套写入口产生格式差异。
- `package validate` 与 `package check-spec` 是只读命令，不写文件。
- Ticket `publicationStatus` 的 `draft → approved` 边界：impl-planning 只创建 `draft`；`package init` 在校验 bundle 完整、Plan 已 `ownerApproval.status = approved` 且当前 Attempt 合法后，把当前 Attempt 的 Ticket YAML 翻为 `approved` 并初始化 state。LLM 不手改该字段；`package validate` 要求 active Attempt 的 Ticket 为 `approved`。
- Amendment 流程：主线程编辑合同文件后，用 `package amendment add --affected <contract file>...` 由 CLI 计算并记录当前 blob；`confirm/supersede/withdraw` 只经 CLI。

### 3.2 运行状态：只经 CLI 写入

适用文件：`.impl-package/state.json`、`.impl-package/attempts/<attempt>.json`、`execution/<attempt>/execution-record.jsonl`、`trail.jsonl`（及 lease 文件）。

- 所有状态变更通过 `impl_package_state.py` 的语义命令组（`package init/validate/archive-attempt/amendment/render`、`ticket satisfy/block/needs-revalidation/pending/retire`、`evidence add/invalidate/carry-forward`、`recovery checkpoint/lease/judgment`、`gate preflight/pass/blocked`、`trail`）完成；CLI 负责 schema 校验、CAS（`--expect` 与 revision 检查）、单写者、原子写入、append-only JSONL 与状态一致性检查。直接手改 `state.json`、`execution-record.jsonl`、`trail.jsonl` 视为无效写入；validate 会因哈希/序号/引用不一致失败。
- 理由：状态由多个 worker/子代理并发回报、需跨 session 恢复、需幂等与原子性、必须执行 Git ancestor、blob baseline、文件存在与 SHA-256、Playwright trace、evidence actor/entry 等硬校验（`journey_evidence.py:102-133,136-221,296-359,443-494,507-516`）。这些约束不能依赖 LLM 手写 JSON 遵守；CLI 是唯一能保证写入前全量校验并失败不落盘的入口。
- 运行状态的事实（Gate 结论、lifecycle、Ticket 状态、Evidence、checkpoint）永不写回合同文件；合同文件只描述预期合同与触发事实。`execution-record.jsonl` 只追加 judgment/history，不产生 active checkpoint（checkpoint 只在 state）。

## 4. `spec.md` 章节覆盖检查

`acceptance.yaml` 与 `spec.md` 分文件后，覆盖检查仍由 `package check-spec` / `package validate` / `package init` 与终态 Gate 执行，步骤：

1. **解析标题树**：只对 `spec.md` 调用保留的 `_chapter_headings`（`spec_journey.py:62-88`），取所有 H2/H3 标题，记录 `level`、`title`、`plainTitle`、`number`、`parent`、`sectionSeven`。
2. **解析引用集合**：从 `acceptance.yaml` 取 `rules[].source[]` 每项与 `unacceptedSections[]` 每项；每项是单个字符串，可为 `§N`、`§N.M` 或标题原文（匹配 `title` 或去编号的 `plainTitle`）。用 `_resolve_chapter_reference`（`spec_journey.py:102-113`）要求唯一标题命中；无命中或命中多个都记录 finding，指出引用原文与位置。
3. **覆盖判定**：沿用 `_spec_coverage_findings` 现有父子规则（`spec_journey.py:160-174`）：
   - 跳过所有 `sectionSeven` 标题（§7 子树整体不参与覆盖检查；`spec.md` 的 §7 只是单行引用，但标题仍保留供章节引用解析）。
   - 若某标题自身被任一 rule 的 `source` 或 `unacceptedSections` 引用，则已分类。
   - H3 未直接命中但父 H2 已分类（被引用或列入 `unacceptedSections`）视为已分类。
   - 只有子节的 H2 若其全部 H3 都已分类，视为已分类。
   - 其余未分类标题逐条报错，提示"在 `acceptance.yaml` 的 `rules[].source[]` 引用该章节，或加入 `unacceptedSections[]`"。
4. **特殊引用**：端到端规则（原 R15 `Source = Journeys`）因为 §7 正文不再含 `Journeys` 标题，改为 `source: ["§7"]`；`§7` 能唯一解析到 H2 标题且因 `sectionSeven` 被排除出必覆盖集合，合法。
5. **`unacceptedSections` 形状**：schema 要求字段必填为数组，可为空数组；每条必须唯一定位标题；重复条目视为错误。原 `- 无需验收的章节：none` 转为 `[]`。
6. **命令**：`package check-spec --spec <repo-relative spec.md> [--acceptance <repo-relative acceptance.yaml>]`，默认使用 `spec.md` 同目录的 `acceptance.yaml`；不要求 state 文件。`package validate` / `package init` 在有 state 时检查同一逻辑；终态 Gate 读取 comparison commit 中的冻结 `spec.md` 与 `acceptance.yaml` 并再用 `contractBaseline`/Amendment blob 证明归属。
7. **不属于本检查的部分**：Journeys 内部约束（step 顺序、入口类型、控件、承接）由 acceptance schema/loader 校验；Ticket 对 step/suite 的认领由 `_journey_coverage_errors` 改为读 model 后校验；`acceptance.yaml` 自身章节引用不互相做章节树检查。

## 5. 按触发条件决定产物深度

触发事实只在 `package.yaml` 申报；schema 校验枚举与形状，loader 校验声明组合与产物存在性。不存在 S/M/L 风险档，也不新增单独的深度字段（如 `decisionDepth`、`riskLevel`）。

### 6.1 触发事实字段

- `assessment.surfaces`：四类 surface 数组，非空表示存在合同对象；对象 ID 用于 contract-design 一一对应。
- `assessment.riskSignals[]`：1.3.2 枚举，是 Plan Review、Safety suite、Safety review 的触发登记。
- `assessment.decision`：`route`、`viableDirections[]`、`directionChanged`、`productPromiseDelta`、`currentProductDefinition`，共同决定 Decision 需要完整 Focused PRD 还是精简块以及是否需要新建 Decision。
- `assessment.contractDesign`：`disposition`、`reason`、`specSections[]`。

### 6.2 产物 × 触发条件 → 要求

| 产物 | 触发事实 / 条件 | 要求 | 机械检查（validate 拒绝） | 审阅判断（reviewer） | 判据来源 |
| --- | --- | --- | --- | --- | --- |
| `contract-design` | `assessment.surfaces` 任一数组非空；或全部为空 | `detailed` 时必须有 `contract-design.yaml` 且四类 ID 与 surfaces 一一对应；`not-required` 时不提交该文件，且 `reason` 非空、`specSections[]` 非空并能解析到 `spec.md` 标题；全部 surfaces 为空时只能 `not-required` | `detailed` 缺文件、文件多余/缺失 surface ID、重复 ID、`not-required` 缺 reason/specSections、无效章节引用、全空 surfaces 仍 detailed、`not-required` 仍存在 contract-design.yaml 均拒绝 | `not-required` 是否真的全部精确语义已在 `spec.md` 完整承担；`detailed` 是否达到 implementation-ready 下限、是否把精确 shape 藏进行为散文 | `skills/spec/SKILL.md:22-24,34-35,50-51`；`references/impl-package-composition-contract.md:14` |
| Plan Review 模式 | `assessment.riskSignals` 非空；为空时也需满足完整、低风险、无 material seam、无安全/数据/外部 mutation、Planned Verification 足以裁决 | riskSignals 非空时 `plan.bundleReview.mode` 必须为 `full-review`；为空时才可 `bundle-admission`，admission 不满足条件时由 reviewer 路由 `full-review` | `riskSignals` 非空而 `mode=bundle-admission` 拒绝；`mode`/`result` 非法枚举拒绝 | 无 signal 时 admission 的 completeness、低风险、material seam、安全/数据/外部 mutation 与 Planned Verification 充分性；是否有漏报 signal | `skills/plan-review/SKILL.md:18-28`；`skills/plan-review/references/subagent-prompts.md:16-22` |
| Decision 深度 | `route`、`viableDirections[]`、`directionChanged`、`productPromiseDelta`、`currentProductDefinition` | `route=initial` 默认完整 Focused PRD；`viableDirections` 存在真实方向比较、`directionChanged=true` 或 `productPromiseDelta != none` 时写完整 Focused PRD；轻量修正（`spec-only` 且无方向/承诺变化）写精简块并指向现有产品定义；无合同影响不进入 Decision（不产生包） | `route=no-contract` 出现在 package 中拒绝；`route=spec-only` 且 `directionChanged=true` 拒绝；`initial` 或 `directionChanged=true` 或 `productPromiseDelta != none` 或 `viableDirections.length >= 2` 时缺 `decision.md` 拒绝；轻量路径缺 `currentProductDefinition` 或指向不存在文件拒绝；字段组合矛盾拒绝 | 承诺/方向是否漏报；完整 Focused PRD 六个稳定问题与质量 rubric；精简块是否只指向现有产品定义、无新方向；`currentProductDefinition` 是否足够承载承诺 | `skills/req-align/SKILL.md:10-18`；`skills/decision/references/decision-gate.md:25-34`；`skills/decision/references/focused-prd.md:3,11-24,46-56`；`skills/decision/SKILL.md:15` |
| Package Safety 套件 | `riskSignals` 命中 `permission-tenant-privacy` 或 `idempotency-data-integrity`（现行 tenant、RBAC/privacy、幂等或数据完整性触发） | 命中时 `acceptance.suites[]` 至少有一个 `kind: safety, scope: package`；未命中且无包级 safety 套件时 `safetyRationale` 必须写明理由 | 命中触发但无包级 safety suite 拒绝；无包级 safety suite 且 `safetyRationale` 缺失/空拒绝；suite `kind/scope` 非法、规则引用未知 suite 拒绝 | 套件入口与环境是否真正覆盖该边界；`safetyRationale` 是否成立；是否漏报 tenant/RBAC/privacy/幂等/数据完整性信号 | `references/impl-package-composition-contract.md:81-83`；`skills/spec/assets/templates/spec.md:129-135`；`skills/spec/SKILL.md:75` |
| Safety review 轨（do-review 路由，补充） | `riskSignals` 命中 Safety admission 信号：`permission-tenant-privacy`、`idempotency-data-integrity`、`concurrency-timing-retry-recovery`、`external-side-effect`、`migration-compatibility`，或 diff/合同事实实际触及 auth/session/credential、权限/租户、数据完整性/持久写/对账、并发/事务/幂等/锁、迁移/回填、外部副作用 | 由 do-review 决定 safety-track 是否适用并记录；terminal-final 适用时显式含 Safety 轨，否则 coverage `INCOMPLETE` | validate 只检查 Ticket `coverage.requiredReview` 形状与必填理由；不替代 do-review topology 判断 | do-review 根据完整 diff 与合同事实判定适用性与覆盖；漏报 Safety 或显式省略须记录 | `skills/do-review/SKILL.md:27-30,51`；`skills/do-review/references/review-topology.md:5-20` |
| Architecture review 轨 Track B（do-review 路由，补充） | 与 Safety 同为条件轨、触发更敏感：diff 或合同触及页面或路由、对外 API/DTO、持久化模型或 schema、跨模块接缝或公开读模型、编排层或新增模块与依赖、跨入口共享组件任一项即适用，拿不准按适用；`initial` 与 `terminal-final` 同一规则；`assessment.surfaces` 非空必然适用 | 终审固定轨只有 Track A、Track C；Track B 适用时加入；`review.terminal_summary` 必须含 `architectureApplicable`，缺字段或适用却无 Track B PASS 即 coverage `INCOMPLETE`，不支持 Gate pass | Gate 校验 `architectureApplicable` 存在且适用时有 Track B PASS；validate 只检查 surfaces 形状 | 适用性判断是否成立（是否漏判）；Track B 发现的分层/接口问题的分类与闭合由 do-review 判断 | Owner 决定（本规格 §11）；`skills/do-review/references/review-topology.md` 的 Track B admission 段 |

### 6.3 两类判据分开

**validate 能机械拒绝的（schema + loader）**：

- 任意枚举值、ID 引用与 cycle、必填字段、数组去重、条件必填（`not-required` 的 reason/specSections、`playwright` 的 reason/steps、`batchEstimate` 的 cutPoints、`safetyRationale`、Ticket AC 冲突）。
- `contract-design.yaml` 存在性与 surface ID 一一对应；`not-required` 不得留文件；全空 surfaces 不得 `detailed`。
- `riskSignals` 非空与 `bundleReview.mode = admission` 矛盾。
- `decision.route/directionChanged/productPromiseDelta/viableDirections/currentProductDefinition` 的组合矛盾与 `decision.md` 存在性；`no-contract` 不产生包。
- 触发 safety suite 的两个 signal 与包级 safety 套件/`safetyRationale` 的矛盾。
- `spec.md` 章节引用解析与覆盖（§5）；Ticket 对 step/ticket-scope suite 的认领；Plan/Ticket 交叉引用。
- state formatVersion 3.7、Gate 写入字段、evidence 硬检查（Git ancestor、blob baseline、SHA-256、Playwright trace、environment 精确匹配）。

**只能靠审阅判断的**：

- `assessment.surfaces` 是否漏报/多报、summary 是否准确；这由 Spec Gate 按当前设计范围、合同与仓库事实核对（`skills/spec/references/spec-gate.md:13-18`）。
- `assessment.riskSignals` 是否漏报：Spec Gate 与 Plan Review 对照合同、Diff 与验证计划核对；validate 不能从事实推导遗漏。
- `not-required` 是否成立：Spec Gate 检查全部精确语义是否真的在 `spec.md` 完整承担；`contract-design.yaml` 是否达到 implementation-ready 下限。
- `bundle-admission` 的真实条件：bundle 完整性、低风险、无 material seam、无安全/数据/外部 mutation、Planned Verification 充分性，由 plan-review reviewer 判定并可路由 `full-review`。
- Decision Focused PRD 质量、承诺覆盖、方向比较是否真实、精简块是否恰当：由 Decision reviewer 与 Owner 核对；validate 不判断承诺漏报或 PRD 内容质量。
- Safety suite 是否足以证明边界、safety 理由是否成立、Safety review 轨是否适用与是否被遗漏：由 Spec Gate / Plan Review / do-review 按完整 Diff 判断。
- 不新增单独的人工 Gate 或人工审批步骤；这些核对并入现有 Spec Gate、Plan Review、Decision 与 do-review 的既有审阅合同。

## 6. 已拍板事项

1. 版本号为 3.7（不升 3.7）。
2. 不做迁移器；旧包冻结；切换前对唯一的 3.6 归档包跑一次 backfill 采集（§9.2）。
3. `contract-design` 的 `not-required` 例外保留：`surfaces` 非空时仍可选 `not-required`，validate 机械要求 `reason` 非空、`specSections[]` 非空且可解析，是否真正完整由 Spec Gate 复核。
4. 依赖：根 `pyproject.toml` 新增 `jsonschema>=4.20,<5`，保留 `pyyaml>=6.0`，两者为必需依赖，缺失即报错（§9.3）。
5. 包级 Safety 套件维持窄触发：只由 `permission-tenant-privacy`、`idempotency-data-integrity` 触发；并发、迁移、外部副作用只触发 Safety review 轨与 Plan Review full-review。
6. `riskSignals` 枚举只保留包自身事实，删除 Ticket 批次、夹具体量、验收合同缺失三项（§1.3.2）。
7. 渲染视图只输出到 stdout，不写回包、不提交。
8. 落地顺序：先删减，再切 3.7，最后合并引擎（§8）。
9. Architecture review（Track B）：与 Safety 同为条件轨但触发更敏感；终审固定轨只有 A、C；`terminal_summary` 必须显式记录 `architectureApplicable`，适用时须有 Track B PASS（§6.2、§10）。

剩余未决项：无。
