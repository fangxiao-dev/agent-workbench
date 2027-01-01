# Impl-Package Composition Contract

本文件定义 3.7 任务包各合同文件的职责、交接与验收语义。运行状态 schema、命令、evidence 记录与校验细节见 [current-state](impl-package-current-state.md)；文件字段以 `references/schemas/3.7/*.schema.json` 与 `scripts/impl_package_runtime/package_model.py` 为准。

## 1. 权威边界

| 文件 | 格式 | 写入者 | 唯一职责 |
| --- | --- | --- | --- |
| `decision.md` | Markdown | LLM（主线程） | Owner 可读的方向、完整 Focused PRD 或精简 Decision、Decision 门记录 |
| `spec.md` | Markdown | LLM（主线程） | 行为合同正文 §1–§6、§8；§7 保留标题并写一行指向 `acceptance.yaml` 的引用 |
| `package.yaml` | YAML | LLM（主线程） | 任务触发事实：`assessment.surfaces`、`assessment.riskSignals`、`assessment.decision`、`assessment.contractDesign`、`specGate` |
| `acceptance.yaml` | YAML | LLM（主线程） | Journeys、Journey 变体、规则、套件、无需验收章节、safety 理由、长期规则变更 |
| `contract-design.yaml` | YAML | LLM（主线程） | 仅 `contractDesign.disposition = detailed` 时存在；精确 API/DTO、persistence model、seam、public read model |
| `plan.yaml` / `<attempt>.patch-plan.yaml` | YAML | LLM（主线程） | 一个 Attempt 的执行策略、Predecessors、harness、release order、执行边界、Planned Verification、额外 Gate 判据、bundle review |
| `tickets/<slug>.yaml` | YAML | LLM（主线程）；`publicationStatus` 只由 CLI 翻转 | Ticket scope、AC、batch estimate、contract references、Coverage、typed dependencies、arrival paths、Required review |
| `execution-findings.yaml` | YAML | LLM（主线程） | 已确认的跨 Ticket/Attempt 执行发现；不含 Gate 或 progress 投影 |
| `.impl-package/state.json` | JSON | 仅 CLI | 唯一运行状态 |
| `execution/<attempt>/execution-record.jsonl` | JSONL | 仅 CLI（append） | 追加式 agent judgment / 历史记录 |

- Decision 与 Spec contract ensemble 定义要交付的行为、跨模块数据/API 合同与验收语义。`package.yaml`、`acceptance.yaml` 与（`detailed` 时的）`contract-design.yaml` 从属 `spec.md`，共用审批与 Spec Gate，没有独立 alias、revision、状态或生命周期。
- Plan 定义一个 attempt 的执行策略、验证、Composition 与显式 Predecessors 声明；Ticket 定义纵向验收切片，是 package 唯一持久实施与验收单元。
- `progress.md`、`gate.md`、`execution-record.md`、`tickets/*.md`、`plan.md`、`contract-design.md` 已退役，不再是 3.7 包内提交文件；需要阅读时用 `package render` 输出到 stdout（见 current-state）。
- D/S/P 仅是可选的人类可读别名，不是必填字段；固定比较点只使用 Git commit ID。
- 所有合同 YAML 顶层 `schemaVersion: "3.7"`；`state.json` 顶层 `formatVersion: "3.7"`。单文件类型与枚举由 schema 校验，跨文件引用、章节覆盖与组合矛盾由 `package_model` 校验；合同文件由 owning skill 的 LLM 直接编辑后运行 `package check-spec` / `package validate`，不提供逐字段 CLI 写入器。
- Contract references 写在 Ticket 的 `contractReferences[]`：`file` 只允许 `decision.md | spec.md | contract-design.yaml`（schema 枚举），`section` 为能唯一解析到 `spec.md` H2/H3 的章节引用（`decision.md` 同理定位到章节），`contract-design.yaml` 必须用 `entryPoint` 命中该文件某个对象 ID；不得只裸指整份文档或使用行号。恢复、派发和验收按章节与 entry point 定点检索。

## 2. Composition

每个 Attempt 由 Ticket 组成，依赖写在 Ticket 的 `blockingDependencies[]`（`kind` 为 `implementation`、`acceptance` 或 `release`、`ticketId`、可选 `note`）；依赖图拒绝未知 Ticket ID 与 cycle。Ticket ID 是交叉引用主键，全包唯一；`attemptId` 不属于当前 Attempt 的 Ticket 文件由 loader 忽略。

## 3. 固定位置

- initial plan：`plan.yaml`；patch plan：`<attempt-id>.patch-plan.yaml`
- Tickets：`tickets/<slug>.yaml`
- current state：`.impl-package/state.json`；Attempt 快照：`.impl-package/attempts/<attempt>.json`
- Execution Record：`execution/<attempt>/execution-record.jsonl`
- 执行发现：`execution-findings.yaml`
- Trail 与其余 runtime 记录：`.impl-package/` 下既有位置

外部引用一律保存为仓库相对路径。现役流程只访问这些固定位置与显式路径。

## 4. 生命周期

1. `decision` 写定方向与业务承诺（`decision.md` 与 `package.yaml.assessment.decision`），通过 Decision Gate。
2. `spec` 写 `spec.md`、`package.yaml`、`acceptance.yaml`、（`detailed` 时）`contract-design.yaml`，运行 `package check-spec`，在 `package.yaml.specGate` 记录 Spec Gate。
3. `impl-planning` 创建 `plan.yaml` 与 Draft Ticket YAML；联合检查 coverage、typed dependency、证据可行性与集成顺序，调用 `/impl-package:plan-review`，将 verdict 与 owner approval 写入 `plan.yaml.bundleReview`。
4. `package init` 发布当前 Attempt 的 Ticket（`publicationStatus: approved`）、初始化 state 与 `acceptance.contractBaseline`，进入执行。
5. 执行与恢复都从 `dev-loop status` 开始：它读取 package model、state、trail 与审阅事实，列出可行动作；主控选择后到对应工具执行，dev-with-track 负责业务判断，通过 CAS 更新状态并写 checkpoint/judgment。
6. dev-with-track 的 Verify and Gate 审计 completion claim。
7. Gate 记录写入 state `attemptHistory[].gate`；`pass` 表示本 Attempt 证据齐备，能否合入见下方[合入条件](#合入条件)。terminal verdict 冻结整个 Attempt，后续实现进入 patch Attempt，不改写旧记录。
8. durable delta 按需回刷稳定文档。

owner approval 绑定当时明确展示的 bundle；跨 session 恢复时用批准所在的 Git commit 加当前 diff 判断是否仍适用，不创建额外 receipt。Plan、Ticket 的语义变化只使受影响范围的 approval/validation 失效；修正后只重审受影响部分。

### 合入条件

合入与 Gate 分开，默认不等 Gate `pass`。以下全部满足即可合入 `targetBranch`：

- 审阅收敛；`acceptance.yaml` 有 Journey 时走查通过。
- 最终提交的类型检查、架构检查、相关单测通过。
- 决定数据写不写、归给谁、删不删的集成测试通过。
- 有事前的 Owner 合入授权，普通授权记录即可。

其余集成测试后台跑，不挡合入，失败另开修复。Gate 仍要求证据齐全；合入后 Gate 未 `pass` 如实报 `Integrated, gate open`。`plan.yaml` 写 `integrationOrder: gate-before-merge` 的包另须 Gate `pass` 后合入。

## 5. Readiness

- 新 package 的 readiness 只由 Ticket `blockingDependencies[]` 与 state 中的 Ticket state 判断。
- Ticket acceptance 由 Ticket AC、typed dependency、Ticket state 与 evidence 判断（满足条件见 current-state）。
- `BLOCKED` 必须有直接原因和 evidence；checkpoint 只提供恢复上下文，不释放依赖。
- terminal gate 后若继续实现，创建新 patch attempt；不要改写旧 commit 来伪装原判决仍适用。
- Ticket dependency 必须拒绝未知 dependency 与 cycle，只允许 `implementation | acceptance | release`。

## 6. Ticket 运行边界

- Ticket barrier：未释放 `implementation` 边的 Ticket 不进入 `readyTickets`；`acceptance` 边允许实施但阻止最终 `SATISFIED`；`release` 边只在发布/Gate 前复核。
- early evidence 只能索引真实产物，不能把 Ticket 推进到中间 acceptance 状态。
- 第一条可执行路径必须保持 tenant、RBAC、privacy、幂等和数据完整性不变量；早期路径可以窄，但不能薄。
- 跨 session 续接沿用既有默认：交接前写 active checkpoint，长期判断写 execution-record judgment；compact 只作异常兜底。
- package session 主线程是 `state.json` 唯一 writer；worker 只返回结构化 evidence。
- `RETIRED/superseded` 的 successor 默认是同 Attempt 的 Ticket ID，也可写 `<attempt>/<ticket>` 指向另一个 Attempt 的 Ticket（视为已释放）。`RETIRED` 是原 `WAIVED`/`SUPERSEDED` 的统一 terminal 状态，必须带 `disposition: waived | superseded`。

## 7. Journey 验收合同

**验收对象由 `acceptance.yaml` 定义，归属由 Ticket YAML 声明。** `spec.md` 的 §7 只保留标题与一行指向 `acceptance.yaml` 的引用，不点名 Ticket；字段形状见 `references/schemas/3.7/acceptance.schema.json` 与 `skills/spec/references/acceptance-contract.md`。

| 对象 | 关键约束 |
| --- | --- |
| `journeys[]` | `id` 形如 `J<n>`；`title` 写终态；`preparation` 写由 harness 预置的前置条件或 `null`；`steps[]` 写 `id`（`<J>-S<m>` 连续递增）、`role`、`entryType: page \| file \| record`、`control`、`operationEntry`、`observationSurface`、`expected`、`handoff` 与可选 `covers[]`。第 1 步不能是 `record`，不能全是 `record`；`page` 的 `control` 必填，其余为 `null`；第 1 步 `handoff` 为 `null` |
| `journeys[].evidence` | `mode: browser \| playwright`；`playwright` 时必填 `playwrightReason`（点名 step 与测量量）和 `playwrightSteps[]`（本 Journey 的 step ID） |
| `journeyVariants[]` | 每个 `stepId` 引用已存在 step 且不重复；每项写 `dataToRead` + `variants[]`（`actor`、`precondition`、`expected: complete \| partial \| reject`、`observable`、`mustVerify`），或写 `notApplicableReason` |
| `rules[]` | `id` 形如 `R<n>`；`source[]` 是 `spec.md` 章节引用（`§N`、`§N.M` 或标题原文）；`suiteId` 必须是 `suites[].id`；写 `statement` 与 `oracle` |
| `suites[]` | `id`、`kind: rule \| safety`、`scope: ticket \| package`、`entry`、`environment`（evidence 按字符串精确匹配）、可选 `covers[]`（显式影响路径） |
| `unacceptedSections[]` | 无需验收的 `spec.md` 章节引用，可为空数组 |
| `safetyRationale` | 无 `kind: safety, scope: package` 套件时必填非空 |
| `ruleChanges` | `mode: skip \| none \| changes`；`changes[]` 为 `{id, action: add \| modify \| remove, collection}` |

- **章节覆盖**：除 §7 外，`spec.md` 每个 H2/H3 标题都要被某条规则的 `source[]` 引用（引用父章节覆盖子章节；只含子节的父标题在其全部子节已分类时自动视为已分类），或列入 `unacceptedSections[]`；§7 标题保留供 `source: ["§7"]` 等引用但不参与覆盖。`package check-spec` / `package validate` 列出遗漏标题。
- **包级 safety 套件**：`package.yaml` 的 `assessment.riskSignals` 命中 `permission-tenant-privacy` 或 `idempotency-data-integrity` 时必须至少有一个 `kind: safety, scope: package` 套件；未命中且无包级 safety 套件时 `safetyRationale` 必须写明理由。套件清单是随 Spec Gate 审批的合同，Plan 与 Gate 不临时补造。
- **Ticket 归属**：Ticket 的 `coverage.journeySteps[]`、`coverage.suites[]`、`coverage.rules[]` 分别引用 `acceptance.yaml` 的 step ID、suite ID、rule ID；`journeySteps` 与 `suites` 不得同时为空；每个 step 与每个 `scope = ticket` 的套件至少被一张 Ticket 认领；`coverage.requiredReview` 写 `required` 与 `reason`。
- **Ticket `SATISFIED`**：`--revision` 已合入（当前 HEAD 的 ancestor）、Coverage 里负责的套件都有有效 evidence、Required review 有有效结果，且 implementation/acceptance 入边已释放。Journey step 不是 Ticket 的满足条件，它归 Gate，下游因此不必等上游走通整条旅程。
- **Journey 走通**：用 `journey-step` evidence 登记，每条带 `surface`（`page | file | log | api`）。面向客户的端到端验收是页面级（或用户实际收到的文件）；API 跑 Journey 是早期预演，在 UI 出现前让进度可见。`reach` 从第 1 步起按 `acceptance.yaml` 的 `entryType` 与声明的 surface 一致计算，Gate 只认它；`rehearsalReach` 不限 surface。取证方式取自 `journeys[].evidence`；页面步默认截图加 `manualBy`，Playwright 步录 trace 且动作须含对该步 `control` 的 click/press/fill。记录字段、有效性与沿用规则见 current-state。
- **Harness 与 run 隔离**：`plan.yaml` 的 `harness.setup/precheck/cleanup/isolation/firstVisibleStep` 声明验证 harness，`isolation` 恒为 `per-run`；`firstVisibleStep.step` 必须引用 `entryType = page | file` 的 step，`firstVisibleStep.ticketId` 必须引用当前 Attempt 的 Ticket。缺失或无效时 `package init/validate` 拒绝。每个 run 先登记 `run-setup` evidence（setup 与 precheck 输出），该 run 的 `journey-step` 才被接受；第 1 步的 `outputRef` 不得出现在其他 run。方法见 `validation-harness`。
- **Gate 分两层核对**：产品层（Journey，取自 `acceptance.yaml`）与规则/安全层（Required Suites）；其余是 Ticket 与合入、terminal-final review 及其覆盖到当前 HEAD 的 PASS `deltaReviews` 链、Amendment、发布顺序和既有终态条件。任一必需事实 unknown 即不放行。

**Amendment** 登记批准后改变用户可见结果的合同修订，Owner 确认绑定具体修订版本；待确认或漏登的 Amendment 只阻止 `gate pass`，已授权且不依赖该语义的工作继续。`affected[]` 白名单、blob 匹配、supersede/withdraw/post-gate 的登记流程与命令见 current-state；终版 Gate pass 后的纯文字更正不得改变 Journey 步骤、Required Suites 或 Rule→Suite 绑定，否则开新 Attempt。

**发布顺序** `plan.yaml` 的 `releaseOrder: required` 时是一条 `release` evidence，artifact 为 package 内的发布顺序表（合入、fixture/backfill、开关/发布、清理），不逐条记录 worker dispatch。

## 8. Formal review requirement

材料风险（material risk）命中时，当前 Ticket 需要独立 formal review（不是 do-review 的 Safety 选轨；Safety admission 见 do-review 的 review-topology）：

- shared seam：改变多个执行方共同依赖的接口、协议、模块或集成边界；
- 安全：改变身份、信任边界或敏感数据暴露；
- 数据完整性：可能造成已写数据丢失、重复、错配、越界或不可恢复；
- 并发：改变多个执行路径读写同一可变状态的顺序；
- migration：改变既有数据的 schema 或语义；
- 权限：改变谁能执行动作、读取数据或触发外部副作用；
- 不可逆外部副作用：效果不能靠重跑或回滚撤销。

Plan/policy 或 Ticket Coverage 的 Required review 明确要求时同样产生 formal review requirement；required review 完成前保持 `PENDING_REVIEW`。该判据只决定是否需要 formal review；具体 topology、coverage 与 finding closure 归 do-review。
