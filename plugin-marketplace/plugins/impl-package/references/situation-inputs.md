# Situation 输入字段合同

本文件是 `dev-with-track` situation table 的输入合同。它描述
`plugin-marketplace/plugins/impl-package/scripts/situation.py` 当前真正读取和判定的
package 形状，以及 `dev-with-track` 表保留的 5 条 situation 和 7 个唯一的非 `manual`
`when` key（另有共享 parser `attempt.terminal_coverage_complete`，共 8 个）。表只为这些条目
保留解析器；其余行已删除。

> 重要边界：本文的“能被推导器识别”首先指 `situation.py render` 的输入合同。所有合同文件、
> Ticket 与 state 都经 `impl_package_runtime.package_model.load` 统一读取和校验，3.6 包不再
> 被读取（旧包冻结）。完整 runtime 的 artifact 存在性、Git revision、evidence 等硬检查仍以
> `references/impl-package-current-state.md`、`impl-package-composition-contract.md` 和
> runtime validate 为准。

`skills/dev-with-track/references/runtime-protocol.md` 在 dispatch、worker-return 或恢复的
热路径读取 1.2、3.1 和 4.3 的 trail 合同；其它输入表、fixture 与审计说明仅在排查、构造
fixture 或审计时读取。

## 1. 输入文件、scope 与投影分区

### 1.1 输入文件和 subject

推导器只从下列 package-relative 位置取事实：

| 代号 | 实际路径 | 读取方式 |
| --- | --- | --- |
| M | 3.7 package 合同与状态（`package.yaml`、`acceptance.yaml`、`contract-design.yaml`、`plan.yaml`、`tickets/*.yaml`、`execution-findings.yaml`、`.impl-package/state.json`） | 统一经 `package_model.load(package, at=...)` 校验并规范化；`--at` 从指定 commit 读取 |
| S | `.impl-package/state.json`（M 的一部分） | 3.7 schema 与跨文件校验由 M 完成；缺失或非法时 `package.state_invalid=true` |
| T | `tickets/*.yaml`（M 的一部分） | 由 model 过滤当前 Attempt 后给出 `tickets[]` 与 `dependencies` 图 |
| R | `execution/<attempt-id>/trail.NNN.jsonl` 与 `trail.jsonl` | `<attempt-id>` 来自 `S.attempt.id`；renderer 按编号归档后接活动文件读取；归档只保留 dispatch、worker-return 与 `review.dispatch_pending` fact，其余事实以活动 `trail.jsonl` 为准 |
| G | `state.json.attemptHistory[current].gate`（M 的一部分） | 直接读 state Gate 记录（`verdict`、`comparisonCommit`）；不再读取 `gate.md` |
| F | `execution-findings.yaml`（M 的一部分） | 结构化 findings 列表；用于 dispatch subject 校验，不再驱动任何 situation 行 |

subject 不是自由标签。`attempt` scope 默认只看 trail 行的 `subject` 为 `attempt`、空值或
缺失的行；`ticket` scope 看 `ticket:<Ticket ID>` 或裸 Ticket ID；`finding` scope 看
`finding:<finding ID>` 或裸 finding ID，finding ID 必须存在于 model 读到的
`execution-findings.yaml.findings[].id`。

模型加载失败（合同文件缺失/非法、state 非法、跨文件引用不一致等）是 fail-closed：推导器不
退出，而是把 state 视为 invalid 并给出包含加载错误的 reason，命中 `package.record.state-missing`
进入 `blocking`；不推进任何 done 状态。

### 1.2 Dispatch、return 与新投影

工作无需候选清单预登记。`candidate_id` 是实际派发工作及其可信续接的身份；同一工作续接使用
新的 `dispatch_id`，已经 `DONE` 的 candidate 不再派发。候选 subject 与 mode 有硬边界：
`implement/fix` 必须使用 `ticket:<存在的 Ticket ID>`；
`attempt` 和 `finding:<id>` 只允许 `investigate/verify`，且 finding ID 必须存在于
`execution-findings.yaml`。Ticket/finding subject 都不能用自由标签代替。

新 dispatch 必须带 `dispatch_id/candidate_id/subject/resource_keys/receipt/mode/chosen`。派发前
`trail append` 直接按当前状态检查全局 blocking，不需要携带指纹。CLI 机械校验 identity、
subject/mode 形状、implementation dependency、同一工作 in-flight 与全局 blocking；授权和资源
冲突由主控根据当前事实判断，并由 dispatch 记录选择结果。投影不承担主控工作清单，也不为
dispatch 授权。

worker 返回使用 `kind=worker-return`，以 `of` 指向 dispatch_id，并带唯一 `return_id`。含代码
增量时同时带完整 SHA 的 `code_delta={base,head}` 与 `consumption_id`。真实 delta review dispatch
用 `reviews=<return_id>`、相同 code_delta/consumption_id 关联；无法立即派审时用
`review.dispatch_pending` 记录欠项，value 保留 `return_id/code_delta/consumption_id/reason`。
renderer 对每个 dispatch 只采纳同 subject 的首个有效 return；迟到、重复、错 subject 和普通
Ticket 状态转换不会覆盖它。

render 输出 `blocking/runnable/withheld/in_flight`。`blocking` 只含 terminal-frozen、
state-missing 两个全局 P0（progress 投影与 `package.record.projection-drift` 已随 3.7 退役）；
局部 foundation/resource/authorization 原因逐条派生动作进入 `withheld`；`runnable` 展示当前
机械事实能推出的业务动作与待派 review；`in_flight` 按 dispatch_id 展示真实在途工作。这些分区
不保证覆盖主控从完整交付范围发现的全部工作，主控仍需主动扫描和判断。机器只读忽略历史候选
清单及其快照关联字段。

### 1.3 unknown、false 和硬失败不是一回事

- **未知（U）**：parser 返回 `Fact(known=False)`。该 key 不满足 row；row 进入 `undetermined`。
- **已知 false（F）**：parser 返回已知值 `False`。row 可以确定不命中。
- **硬失败（HF）**：package/table/CLI 层直接报错并退出，例如 package 不存在、`--at` commit
  无法解析、YAML/table 非法、compaction pressure 参数非法。缺失的 state、trail 或 findings
  本身通常不会 HF；package model 加载失败按 1.1 fail-closed 处理。

对一个含多个 `when` 的 row，**任意一个 U 都使整行成为 unknown**，即使另一个 key 已知
false；只有没有 U 且所有比较都相等时才是 true。

### 1.4 `when` 比较表达式语法

| YAML 中的 expected | 语义 | 例子 |
| --- | --- | --- |
| JSON/YAML boolean | 精确相等 | `true`、`false` |
| 普通字符串 | 字符串/枚举精确相等，大小写不自动归一化 | `PENDING` |
| 形如 `op number` 的字符串 | 数值比较；`op` 只能是 `> >= < <= == !=` | `">1"`、`"==0"` |
| YAML number | 直接值相等 | `1`、`0` |

数值正则允许负数和小数及操作符与数字间的空格。不匹配数值语法时退回普通相等比较。

### 1.5 3.7 package 的输入

所有合同与状态由 `package_model.load` 读取：`package.yaml`、`acceptance.yaml`、
`contract-design.yaml`（如存在）、`plan.yaml`、`tickets/*.yaml`、`execution-findings.yaml`
（如存在）与 `.impl-package/state.json`。3.7 state 顶层 key 恰好为 `formatVersion`（`"3.7"`）、
`attempt`、`attemptHistory`、`tickets`、`evidenceIndex`、`activeCheckpoints`、`acceptance`；
`acceptance` 只含 `contractBaseline` 与 `amendments`。Attempt lifecycle 不持久化，由当前
Attempt 的 `attemptHistory[].gate.verdict` 推导（`pass/fail/defer` 为 frozen，其余为 active）。

`attempt.walking_skeleton_overdue` 来自 model 的 acceptance/plan、state、evidenceIndex 与 Git
的 Journey acceptance 计算，判断首可见步骤 Ticket 已 SATISFIED 但同一 run 的有效首步
evidence 尚未登记。

## 2. 7 个 `when` key 合同

表中的“缺失/错误”列同时说明文件不存在、字段不存在、字段形状不对时的行为；`HF：无` 表示该
key 本身不会因该输入缺失直接让 CLI 失败。

### 2.1 package、attempt 与 Gate

| key 名 | 数据来源与实际计算 | 合法取值 | 缺失/错误行为 | 被哪些行使用 |
| --- | --- | --- | --- | --- |
| `package.state_invalid` | M：`package_model.load` 是否成功且 `model.state` 存在 | `true` = state 缺失/非法，或 package model 任意校验失败；`false` = model 与 3.7 state 均合法 | 缺失/非法是**已知 true**，并保留 reason；HF：无 | `package.record.state-missing` |
| `attempt.ready_ticket_count` | S + T：收集所有 `PENDING` Ticket，只有 implementation dependencies（`blockingDependencies[].kind=implementation`）全部由 `SATISFIED`、`RETIRED/waived` 或已释放 successor 释放时才进入 ready list；返回 list 长度 | 非负整数；表比较 `">1"` | state/model/Ticket/dependency 不可判定 = U；合法空图返回 0；HF：无 | `attempt.readiness.multiple-ready-tickets` |
| `attempt.walking_skeleton_overdue` | M + S + evidenceIndex + Git 的 Journey acceptance 状态（`acceptance._acceptance_status`） | 布尔 | state 无效/未进入验收计算 = F；state 有效但 model/仓库/HEAD 缺失或计算失败 = U；首可见步骤已走通 = F | `attempt.accept.walking-skeleton-overdue` |
| `gate.terminal` | G：当前 Attempt 的 `gate.verdict`；`pass/fail/defer` 属于 terminal；`blocked` 不是 terminal；Gate 记录归属当前 Attempt 由它在 `attemptHistory[]` 中的位置保证 | 布尔 | state 缺失或没有 Gate 记录 = 已知 F；model 加载失败 = U；verdict 缺失/格式错 = U；`blocked` = F；`pass/fail/defer` = T | `attempt.gate.terminal-frozen` |

### 2.2 ticket

| key 名 | 数据来源与实际计算 | 合法取值 | 缺失/错误行为 | 被哪些行使用 |
| --- | --- | --- | --- | --- |
| `ticket.state` | S：当前 ticket subject 的 `tickets[identifier].state` | `PENDING`、`BLOCKED`、`NEEDS-REVALIDATION`、`SATISFIED`、`RETIRED` | 非 ticket subject、state 无效、Ticket ID 不存在 = U；合法时返回枚举原值 | `ticket.investigate.no-carrier` |
| `ticket.investigation_carrier_present` | R：当前 Ticket 有结构化 investigate 派发/结果（`situation` 以 `ticket.investigate.` 开头，chosen 含 investigate，outcome 为 `EVIDENCE_GAP/EVIDENCE_SUFFICIENT`，或 dispatch/result 带 `mode=investigate`） | 布尔 | 无/坏 trail = U；没有 investigate 派发/结果 = F | `ticket.investigate.no-carrier` |
| `ticket.investigation_context_clear` | R：当前 Ticket 与 attempt scope 没有 typed fact，也没有该 Ticket 带 `of` 的 result-like 记录 | 布尔 | 无/坏 trail = U；任一相关 typed fact 存在 = F；没有 typed fact = true | `ticket.investigate.no-carrier` |

### 2.3 Gate 直接消费的旁路事实

`attempt.terminal_coverage_complete` 仍是 `WHEN_PARSERS` 中的共享 parser，由
`terminal_coverage_fact(package)` 提供给 `gate pass` / `gate preflight` 和 dev-loop，但不作为
situation 表的 when 条件。规则见 3.1 的 `review.terminal_summary`。

## 3. 比较、subject 和 per-package override 的实用规则

### 3.1 trail event schema、fact 通道

renderer 的 trail 输入是按编号排序的 `execution/<attempt-id>/trail.NNN.jsonl`，随后接活动
`trail.jsonl`；每个非空行必须是 JSON object。归档文件只带入 `dispatch`、`worker-return` 与
`review.dispatch_pending` 行；活动文件中的 fact 参与最新值判定。正式事件公共字段：

| 字段 | 作用 | 要求 |
| --- | --- | --- |
| `v` | 轨迹 schema 版本 | 可选；reader 不因缺失而拒绝旧行 |
| `seq` | attempt 内顺序 | 可选；同一 `ts` 下用于 fact 的后写覆盖 |
| `ts` | ISO 8601 事件时间 | `kind=fact` 必填 |
| `subject` | 事实作用域 | `attempt`、`ticket:<id>`、`finding:<id>` |
| `kind` | 事件语义 | 见下方事件类型 |
| `head` | 事件发生时的 Git SHA | 保留字段；当前表不据此判定 |

事件类型：

| `kind` | 正式形状 | renderer 消费 |
| --- | --- | --- |
| `dispatch` | `subject`、`dispatch_id`、`candidate_id`、`resource_keys`、`receipt`、`mode`、`chosen`、`outcome:"RUNNING"`、`returned:false`、`worker`；可带 `lease_id` | CLI 校验 identity、subject/mode、implementation dependency、同一工作 in-flight 与全局 blocking；`in_flight[]` 与待派 review 读取 |
| `worker-return` | `subject`、`outcome`、`of`、`return_id`；代码增量同时带 `code_delta/consumption_id` | 关闭对应 dispatch；`review.dispatch_pending` 与 `pending-review` 候选读取 |
| `fact` | `subject`、`kind:"fact"`、`key`、`value`、`ts`，可选 `seq` | 读取封闭 fact key 集合中的最新事实；当前业务消费 `review.terminal_summary` 与 `review.dispatch_pending` |
| `escape` | `subject`、`deviation`、`reason`；可带 `of` | 记录偏离或表外决定；不进入 fact 通道 |
| `result` | `subject`、`outcome`；返回 decision 时带 `of` | 只读兼容旧 decision/result 配对；不再驱动 situation 行 |
| `checkpoint`、`handoff`、`judgment`、`integration`、`review` | 普通旧事件 | 没有当行 fact 语义；不参与 situation 判定 |

示例：

```json
{"v":1,"seq":12,"ts":"2026-08-15T12:00:00Z","subject":"attempt","kind":"fact","key":"review.terminal_summary","value":{"reviewRunId":"run-1","comparisonHead":"<HEAD>","safetyApplicable":false,"architectureApplicable":false,"results":[]}}
```

`review.dispatch_pending` 是结构化待派审欠项：value 带
`return_id/code_delta/consumption_id/reason`。`review.terminal_summary` 是 attempt-scoped
终审结果事实，见本节末。

#### 封闭的 fact key 集合与缺省语义

新 `kind=fact` 和兼容读取的旧 `facts` object 只能使用下表的 canonical key；语义 CLI 拒绝
未知 key，renderer 读取历史未知行时忽略并给出 warning。表外的自动计算 key 不接受 fact 覆盖。
当前没有缺省值：没有显式 fact 时返回 unknown。

| fact key | 缺省语义 | 用途 |
| --- | --- | --- |
| `review.dispatch_pending` | `unknown` | 待派审欠项（`pending-review` 候选） |
| `review.terminal_summary` | `unknown` | `terminal_coverage_fact` 的输入 |

兼容旧 candidate 清单的三个 key 仍可读取但不产生投影：
`dispatch.candidates`、`trail.handoff_recovery_needed`、`trail.handoff_target_corrected`。

#### 终审结果事实

`review.terminal_summary` 是 attempt-scoped structured fact，形状与写入时机见
`../skills/do-review/references/output-templates.md`。renderer 读取包内相对路径或
`review-home:` report 的四行头，核对：

- `reviewRunId`、`comparisonHead`（必须是当前 HEAD 完整 SHA，或到 HEAD 仅改非运行时路径）；
- `safetyApplicable` 与 `architectureApplicable` 必须都是布尔值；缺字段或非布尔即 coverage 不完整；
- 必需轨 PASS：`Track A`、`Track C`；`safetyApplicable=true` 时追加 `Track D`；
  `architectureApplicable=true` 时追加 `Track B`（Track B 是条件轨，不是恒必需）；
- 每轨独占 artifact；`reviewedHead` 不是当前 HEAD 时，`Track A` 不可复用；`Track B/C/D`
  可带 `reused: true` 与 `reuseEvidence`，且 report 的 `review-run` 必须等于同一 `reviewRunId`。

`attempt.terminal_coverage_complete` 只由这些结果证据计算。`trail append --help` 给出该 fact
的最小示例，Gate 拒绝时的 reason 会指出具体缺项。

### 3.2 旧四键 JSON 兼容

`selected/parallel_matches/other_matches/suppressed_matches` 继续按旧优先级算法输出：P0 是有序
list，P1-P5 是无序 set；P0 存在时低层进入 `suppressed_matches`，否则最高命中层进入
`parallel_matches`。主控运行时读取 `blocking/runnable/withheld/in_flight`，不把 legacy
`selected` 当成唯一下一动作。

### 3.3 package-level `situations.yaml` override

如果 package 根目录有 `situations.yaml`，只允许：

```yaml
extends: dev-with-track
skip: []
add: []
```

`skip` 只能引用已有 slug；`add` 必须是完整 situation mapping，且合并后仍要通过正式表的
version/stage/object/phase/priority/when parser 校验。

## 4. 从零构造一个最小合法 package

下面的“合法”以 `package_model.load` 与 `situation.py render` 能读取并产生确定事实为准；
字段级 schema 与跨文件规则见 `docs/workbench-design/impl-package-structured-package-spec.md`
§1 与 `references/schemas/3.7/`。

### 4.1 合同与 state

- `package.yaml`：`schemaVersion: "3.7"`、`packageId`（等于目录名）、`slug`、`created`、
  `assessment.surfaces`（四类）、`assessment.riskSignals`、`assessment.decision`、
  `assessment.contractDesign`、`specGate`。
- `acceptance.yaml`：`schemaVersion`、`journeys[].steps[]`、`journeyVariants`、`rules[]`、
  `suites[]`、`unacceptedSections`、`ruleChanges`。
- `contract-design.yaml`：`assessment.contractDesign.disposition=detailed` 时必填，否则不得存在。
- `plan.yaml`：`attemptId`、`releaseOrder`、`predecessors`、`schedule`、`harness`（含
  `firstVisibleStep`）、`plannedVerification` 等。
- `tickets/*.yaml`：`schemaVersion`、`id`、`attemptId`、`title`、`publicationStatus`、`scope`、
  `batchEstimate`、`contractReferences`、`acceptanceCriteria`、`arrivalPaths`、`coverage`
  （`journeySteps/suites/rules/requiredReview`）、`blockingDependencies[]`（`kind/ticketId`）。
- `execution-findings.yaml`（可选）：`schemaVersion`、`status`、`created`、`findings[]`（`id/date/
  attempt/summary/promotion`，可选 `reviewTrack/triagePending/sourceRecheckPending/
  gradingPending`）。
- `.impl-package/state.json`：顶层 key 恰好为 `formatVersion`（`"3.7"`）、`attempt`（`id`、
  `plan`）、`attemptHistory[]`（`id`、`plan`、`gate`、`executionRecord`）、`tickets`、
  `evidenceIndex`、`activeCheckpoints`、`acceptance`（`contractBaseline` 与 `amendments`）。
  `attempt.plan` 与 `attemptHistory[].plan` 是 repo-relative 路径，须位于包内且与加载到的 plan
  一致；当前 Attempt 必须位于 `attemptHistory` 末尾。

state 缺失或 package model 加载失败不是“没有处境”：`package.state_invalid` 返回已知 true 并
进入 `blocking`。

`tickets` 每个 value 的合法形状：

| state | value 必须的 key | 合法示例 |
| --- | --- | --- |
| `PENDING` | 只有 `state` | `{"state":"PENDING"}` |
| `BLOCKED` | `state`、`evidence` | `{"state":"BLOCKED","evidence":"<package-relative file>"}` |
| `NEEDS-REVALIDATION` | `state`，可选 `evidence` | `{"state":"NEEDS-REVALIDATION"}` |
| `SATISFIED` | `state`、`acceptance`；acceptance 有 `revision`，可选 `environment` | `{"state":"SATISFIED","acceptance":{"revision":"5f299f3"}}` |
| `RETIRED` | `state`、`disposition`、`evidence`；若 superseded 再加 `successor` | `{"state":"RETIRED","disposition":"waived","evidence":"<path>"}` |

`evidenceIndex` 按 `evidenceKey` 到 record list 索引；record 必有 `kind`、`artifact`、
`revision`、`environment`、`conclusion` 及该 kind 的专有字段（`journey-step`、`run-setup`、
`suite`、`review`、`release`）。`activeCheckpoints` 的 subject 只能是 `attempt` 或存在于
`tickets` 的 `ticket:<id>`；value key 必须恰好是 `next`、`blocker`、`evidence`。

### 4.2 Gate 记录

Gate 记录写在当前 Attempt 的 `attemptHistory[].gate`，不再有 `gate.md`：

- `gate: null` 或没有记录：`gate.terminal=false`，lifecycle 为 `active`；
- `verdict` 为 `pass/fail/defer`：`gate.terminal=true`，lifecycle 为 `frozen`；
- `verdict` 为 `blocked`：不是 terminal，lifecycle 为 `active`；
- 记录必须带 `comparisonCommit`、`reason`、`evidence`、`durableDeltas`，`durableDeltas` 为空时
  还要带非空 `noDurableDeltaReason`（由 schema/loader 强制）。

### 4.3 trail.jsonl

主入口是 `impl_package_state.py --package <package> trail append`：事件 JSON 从 stdin 传入，
CLI 补全 `v/seq/ts/head` 并校验 `kind` 与 fact key。`kind=dispatch` 直接检查当前全局 blocking，
有 blocking 即拒绝并列出 slug。最小 dispatch/return 事件链：

```jsonl
{"subject":"ticket:aci-01","kind":"dispatch","dispatch_id":"dispatch-01","candidate_id":"candidate-01","resource_keys":["worktree:a"],"receipt":"thread-01","mode":"implement","chosen":"implement","outcome":"RUNNING","worker":"worker-01","returned":false}
{"subject":"ticket:aci-01","kind":"worker-return","of":"dispatch-01","return_id":"return-01","outcome":"DONE"}
```

同一个 `of` 只接受一个 `worker-return`；相同事件跨归档重试幂等。

### 4.4 execution-findings.yaml

finding ID 来自 `execution-findings.yaml.findings[].id`。该列表只用于校验 dispatch 的 finding
subject 是否存在；`triagePending/sourceRecheckPending/gradingPending` 等布尔字段保留在解析结果
中，但当前 situation 表没有 finding 行，也不再驱动 dispatch 准入。

## 5. 当前 5 条 situation 完整映射

`situations.yaml` 的 5 行逐行展开。命中严格指在相应 subject context 中所有条件都比较为真
（AND）；任一判据 key 为 U 则整行进入 `undetermined`。scope：`package.*` 在 package context
评估一次，`attempt.*`/`gate.*` 在 attempt context 评估，`ticket.*` 对每个已解析 Ticket 分别评估。

### 5.1 P0：全局 blocking（有序层）

两个 slug 同时是 `GLOBAL_BLOCKING_SLUGS`；命中时清空新投影的 `runnable`。

| slug | 完整命中条件 | U key | 说明 |
| --- | --- | --- | --- |
| `attempt.gate.terminal-frozen` | `gate.terminal = true` | `gate.terminal` | 当前 Attempt 已有 terminal Gate；不再推进该 Attempt。 |
| `package.record.state-missing` | `package.state_invalid = true` | 无 | state 缺失或不合法，或 package model 加载失败（含合同/跨文件校验错误）。 |

### 5.2 P1：准入

| slug | 完整命中条件 | U key | 说明 |
| --- | --- | --- | --- |
| `attempt.readiness.multiple-ready-tickets` | `attempt.ready_ticket_count > 1` | `attempt.ready_ticket_count` | 需要完整 Ticket/dependency 图；在途 dispatch 另列于 `in_flight[]`。 |

### 5.3 P2：调查

| slug | 完整命中条件 | U key | 说明 |
| --- | --- | --- | --- |
| `ticket.investigate.no-carrier` | `ticket.state = "PENDING"` AND `ticket.investigation_carrier_present = false` AND `ticket.investigation_context_clear = true` | 三个 key 全部 | carrier 只由当前 Ticket 的 investigate 派发/结果建立；任一相关 typed fact 或带 `of` 的 result 会清空 `context_clear`。 |

### 5.4 P4：acceptance

| slug | 完整命中条件 | U key | 说明 |
| --- | --- | --- | --- |
| `attempt.accept.walking-skeleton-overdue` | `attempt.walking_skeleton_overdue = true` | `attempt.walking_skeleton_overdue` | 首可见步骤 Ticket 已合入但尚未在同一 run 走通首步。 |

P3 与 P5 当前为空层（保留 P0-P5 六层结构）。

## 6. 关键分区与预测

1. **确认硬失败。** package 路径、`--at` commit、正式/override table 和结构化外部输入必须可读
   且合法；HF 时停止。package model 加载失败不是 HF，而是 fail-closed 的 state invalid。
2. **建立 contexts。** 从 model、state、Ticket 与 findings 建立合法 subject，对 5 行求值。真值
   进入 `matches`，缺输入进入 `undetermined`；`manual` 行（当前无）保持单独列出。
3. **先看 `blocking`。** 只有 terminal-frozen、state-missing 两类全局事实阻止本轮全部 dispatch。
4. **核对 `in_flight`。** 按 dispatch_id 列出已派发且没有匹配 worker-return 的工作；它不自动
   压掉无关 runnable。
5. **读取派生分区。** `runnable/withheld` 只展示 renderer 从当前机械事实推出的业务动作；
   `implement/fix` 仍绑定存在且 ready 的 Ticket；attempt/finding 只承载 investigate/verify。
6. **扫描完整范围。** 主控结合批准合同、剩余工作、现有 ER/checkpoint/handoff 与现场事实发现
   其它工作，并自行判断授权和资源边界。
7. **保留 legacy 输出。** `selected/parallel_matches/other_matches/suppressed_matches` 继续按
   旧优先级生成，主控不依据它们裁掉新分区中的工作。

缺失 trail 时，依赖 trail 的 `ticket.investigate.no-carrier` 保持 unknown，不能用“没有事件”
替代证据；state/gate 类事实仍按第 2 节判定。
