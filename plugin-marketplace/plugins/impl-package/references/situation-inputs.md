# Situation 输入字段合同

本文件是 `dev-with-track` situation table 的输入合同。它描述
`plugin-marketplace/plugins/impl-package/scripts/situation.py` 当前真正读取和判定的
package 形状，以及 `dev-with-track` 表保留的 6 条 situation 和 8 个唯一的非 `manual`
`when` key。表只为这些条目保留解析器；其余行已删除。

> 重要边界：本文的“能被推导器识别”首先指 `situation.py render` 的输入合同。完整的
> runtime 还会检查 `plan.md`、`spec.md`、Ticket 的 Publication Status、artifact
> 是否存在、Git revision 是否可解析和 projections；这些额外要求仍以
> `references/impl-package-current-state.md`、`impl-package-composition-contract.md`
> 和 runtime validate 为准。本文不会把 situation parser 偶然接受的宽松形状写成完整
> runtime 的推荐写法。

`skills/dev-with-track/references/runtime-protocol.md` 在 dispatch、worker-return 或恢复的
热路径读取 1.2、3.1 和 4.3 的 trail 合同；其它输入表、fixture 与审计说明仅在排查、构造
fixture 或审计时读取。

## 1. 输入文件、scope 与投影分区

### 1.1 输入文件和 subject

推导器只从下列 package-relative 位置取事实：

| 代号 | 实际路径 | 读取方式 |
| --- | --- | --- |
| S | `.impl-package/state.json` | 严格 JSON object；先做 state schema，再做 Ticket/evidence/checkpoint 交叉校验 |
| T | `tickets/*.md` 的直接子文件 | 按正文里的 Ticket ID 建索引；文件名本身不参与 ID 解析 |
| R | `execution/<attempt-id>/trail.NNN.jsonl` 与 `trail.jsonl` | `<attempt-id>` 来自 `S.attempt.id`；renderer 按编号归档后接活动文件读取；归档只保留 dispatch、worker-return 与 `review.dispatch_pending` fact，其余事实以活动 `trail.jsonl` 为准 |
| G | `gate.md` | 按固定 Markdown 行解析 Verdict 和 Attempt |
| F | `execution-findings.md` | 解析 finding heading；用于 dispatch subject 校验，不再驱动任何 situation 行 |
| P | 调用 `render` 时传入的只读结构化 validation result；见 3.1 | 只有 `package.validate.projection_drift` 使用；不执行另一个 CLI，也不解析错误文本；缺失时为 U |

subject 不是自由标签。`attempt` scope 默认只看 trail 行的 `subject` 为 `attempt`、空值或
缺失的行；`ticket` scope 看 `ticket:<Ticket ID>` 或裸 Ticket ID；`finding` scope 看
`finding:<finding ID>` 或裸 finding ID。

### 1.2 Dispatch、return 与新投影

工作无需候选清单预登记。`candidate_id` 是实际派发工作及其可信续接的身份；同一工作续接使用
新的 `dispatch_id`，已经 `DONE` 的 candidate 不再派发。候选 subject 与 mode 有硬边界：
`implement/fix` 必须使用 `ticket:<存在的 Ticket ID>`；
`attempt` 和 `finding:<id>` 只允许 `investigate/verify`，且 finding ID 必须存在于已解析的
`execution-findings.md`。Ticket/finding subject 都不能用自由标签代替。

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
state-missing、projection-drift 三个全局 P0；局部 foundation/resource/authorization 原因
逐条派生动作进入 `withheld`；`runnable` 展示当前机械事实能推出的业务动作与待派 review；
`in_flight` 按 dispatch_id 展示真实在途工作。这些分区不保证覆盖主控从完整交付范围发现的全部
工作，主控仍需主动扫描和判断。机器只读忽略历史候选清单及其快照关联字段。

### 1.3 unknown、false 和硬失败不是一回事

- **未知（U）**：parser 返回 `Fact(known=False)`。该 key 不满足 row；row 进入 `undetermined`。
- **已知 false（F）**：parser 返回已知值 `False`。row 可以确定不命中。
- **硬失败（HF）**：package/table/CLI 层直接报错并退出，例如 package 不存在、`--at` commit
  无法解析、YAML/table 非法。缺失的 state、trail 或 findings 本身通常不会 HF。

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

### 1.5 3.6 package 的输入

`formatVersion: "3.6"` 的派生事实只有 `attempt.walking_skeleton_overdue` 仍被 situation 表使用：
它来自 state、Spec、Ticket Coverage、evidenceIndex 与 Git 的 Journey acceptance 计算，判断
首可见步骤 Ticket 已 SATISFIED 但同一 run 的有效首步 evidence 尚未登记。state/Spec/revision/
diff 读不到时是 U，不压成 F。

## 2. 8 个 `when` key 合同

表中的“缺失/错误”列同时说明文件不存在、字段不存在、字段形状不对时的行为；`HF：无` 表示该
key 本身不会因该输入缺失直接让 CLI 失败。

### 2.1 package、attempt 与 Gate

| key 名 | 数据来源与实际计算 | 合法取值 | 缺失/错误行为 | 被哪些行使用 |
| --- | --- | --- | --- | --- |
| `package.state_invalid` | S：整个 `.impl-package/state.json` 的解析/校验结果；缺文件、JSON 非 object、顶层 key 不对、formatVersion 不对、Ticket/evidence/checkpoint 交叉校验失败都算 invalid | `true` = state 缺失或非法；`false` = situation parser 认为 state 合法 | 缺失/非法是**已知 true**，并保留 reason；合法是 F；HF：无 | `package.record.state-missing` |
| `package.validate.projection_drift` | P：`--validation-result` 传入的 JSON object | 布尔；规范形状 `{"projection_drift":true/false}` | 没有 P = U；顶层、字段或类型错误 = HF；`--at` 不改变判定 | `package.record.projection-drift` |
| `attempt.ready_ticket_count` | S + T：收集所有 `PENDING` Ticket，只有 implementation dependencies 全部由 `SATISFIED`、`RETIRED/waived` 或已释放 successor 释放时才进入 ready list；返回 list 长度 | 非负整数；表比较 `">1"` | state/Ticket/dependency 不可判定 = U；合法空图返回 0；HF：无 | `attempt.readiness.multiple-ready-tickets` |
| `attempt.walking_skeleton_overdue` | 3.6 state + Spec + evidenceIndex + Git 的 Journey acceptance 状态 | 布尔 | 尚未进入 3.6 验收计算或无法计算 = U；首可见步骤已走通则 F | `attempt.accept.walking-skeleton-overdue` |
| `gate.terminal` | G 的 `Verdict`；`pass/fail/defer` 属于 terminal；`- Attempt:` 必须存在并与 state.json 的当前 attempt id 相等 | 布尔 | G 缺失 = 已知 F；有文件但 Verdict 缺失/格式错 = U；`blocked/undecided` = F；Verdict 是 terminal 但 Attempt 不匹配 = F；Attempt 归属不可判定 = U | `attempt.gate.terminal-frozen` |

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

### 3.1 trail event schema、fact 通道和 validation result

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
| `fact` | `subject`、`kind:"fact"`、`key`、`value`、`ts`，可选 `seq` | 读取 3.1 封闭 fact key 集合中的最新事实；当前业务消费 `review.terminal_summary` 与 `review.dispatch_pending` |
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

#### Projection validation result

`package.validate.projection_drift` 从只读结构化 validation result 得到：

```text
python plugin-marketplace/plugins/impl-package/scripts/situation.py render \
  --package <package> --validation-result '{"projection_drift":true}' --json
```

也可把同样 JSON object 放入 `--validation-result <file>`。object 只允许 `projection_drift`
布尔字段和可选的非空 `source` 字符串；未知字段或错误类型是 HF。没有传入时该 key 为 U。
该输入不启动 `impl_package_state.py`，也不解析 stdout/stderr，因此 `--at <commit>` 可以用同一
个结构化 result 回放快照。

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

下面的“合法”以 `situation.py render` 能读取并产生确定事实为准；文件中的字段同时尽量
遵守 runtime 规定。示例使用 `initial`，所有引用的 Ticket ID、Attempt ID 必须一致。

### 4.1 state.json

`state.json` 的硬 schema 要求顶层 key **恰好**为 `formatVersion`、`attempt`、`attemptHistory`、
`predecessors`、`tickets`、`evidenceIndex`、`activeCheckpoints`、`acceptance`；
`formatVersion` 必须是 `"3.6"`；`attempt` 必须恰好只有 `id`、`plan`，两者都是非空字符串。
`acceptance` 必须恰好有 `contractBaseline`（`head` 与 `files`，`files` 含 `spec.md`，值为
7–64 位十六进制）、`releaseOrder`（`required | none`）、`amendments`（list）、`harness`
（`setup/precheck/cleanup/isolation/firstVisibleStep`）。`isolation` 必须是 `per-run`。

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

state 缺失或非法不是“没有处境”：`package.state_invalid` 返回已知 true 并进入 `blocking`。

### 4.2 tickets/*.md

Ticket metadata：`Ticket ID`、`Attempt ID` 必须与 state 匹配。`## Coverage` section 必须恰好
给出 `- Journey steps:`、`- Suites:`、`- Required review:` 三行且都非空（没有内容写 `none`）。
typed dependency 只在 heading `## Blocking Dependencies` / `## 阻塞依赖` 中解析：
`- implementation: TKT-01`、`- acceptance: TKT-01`、`- release: TKT-01`；无依赖用 `- 无` 或
`- none`。未知 target 或 cycle 会使 state invalid。

`situation.py` 不读取 Ticket 的 Publication Status；完整 runtime 要求其为 `Draft` 或
`Approved` 并校验 Coverage 引用。

### 4.3 trail.jsonl

主入口是 `impl_package_state.py --package <package> trail append`：事件 JSON 从 stdin 传入，
CLI 补全 `v/seq/ts/head` 并校验 `kind` 与 fact key。`kind=dispatch` 直接检查当前全局 blocking，
有 blocking 即拒绝并列出 slug。最小 dispatch/return 事件链：

```jsonl
{"subject":"ticket:TKT-01","kind":"dispatch","dispatch_id":"dispatch-01","candidate_id":"candidate-01","resource_keys":["worktree:a"],"receipt":"thread-01","mode":"implement","chosen":"implement","outcome":"RUNNING","worker":"worker-01","returned":false}
{"subject":"ticket:TKT-01","kind":"worker-return","of":"dispatch-01","return_id":"return-01","outcome":"DONE"}
```

同一个 `of` 只接受一个 `worker-return`；相同事件跨归档重试幂等。

### 4.4 execution-findings.md

finding ID 合同：在二级至六级 heading 中出现 `F-<token>`、`FND-<token>`、`FIND-<token>` 或
`FINDING-<token>`；前缀大小写不敏感，结果转大写；`<token>` 以字母或数字开头，后续可含字母、
数字、`.`、`_`、`-`。该列表只用于校验 dispatch 的 finding subject 是否存在；finding 的等级、
triage、source recheck 等字段不再驱动 situation 行或 dispatch 准入。

### 4.5 gate.md

Verdict 行必须独占一行，格式为 `- Verdict: pass|fail|blocked|defer|undecided`，也接受
`- 判定：...`；解析结果转小写。renderer 核对 `- Attempt:` 与当前 attempt id：

- 没有 `gate.md`：`gate.terminal=false`；
- 文件存在但 Verdict 缺失/格式错，或缺少 Attempt：`gate.terminal=U`；
- 只有上一个 Attempt 遗留的 Gate：`gate.terminal=false`；
- 属于当前 Attempt 且 Verdict 为 `pass/fail/defer`：`gate.terminal=true`；
- `blocked/undecided` 不是 terminal。

完整 runtime 还会检查 comparison commit、Owner Summary、Evidence 与 Durable Deltas，并不把
renderer-only 的 `undecided` 当作可发布 Gate 状态。

## 5. 当前 6 条 situation 完整映射

`situations.yaml` 的 6 行逐行展开。命中严格指在相应 subject context 中所有条件都比较为真
（AND）；任一判据 key 为 U 则整行进入 `undetermined`。scope：`package.*` 在 package context
评估一次，`attempt.*`/`gate.*` 在 attempt context 评估，`ticket.*` 对每个已解析 Ticket 分别评估。

### 5.1 P0：全局 blocking（有序层）

三个 slug 同时是 `GLOBAL_BLOCKING_SLUGS`；命中时清空新投影的 `runnable`。

| slug | 完整命中条件 | U key | 说明 |
| --- | --- | --- | --- |
| `attempt.gate.terminal-frozen` | `gate.terminal = true` | `gate.terminal` | 当前 Attempt 已有 terminal Gate；不再推进该 Attempt。 |
| `package.record.state-missing` | `package.state_invalid = true` | 无 | state 缺失或不合法（含 schema、Ticket、evidence、checkpoint 交叉校验失败）。 |
| `package.record.projection-drift` | `package.validate.projection_drift = true` | `package.validate.projection_drift` | 必须传入结构化 `--validation-result` 且为 true。 |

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
   且合法；HF 时停止。
2. **建立 contexts。** 从 state、Ticket 与 findings 建立合法 subject，对 6 行求值。真值进入
   `matches`，缺输入进入 `undetermined`；`manual` 行（当前无）保持单独列出。
3. **先看 `blocking`。** 只有 terminal-frozen、state-missing、projection-drift 三类全局事实
   阻止本轮全部 dispatch。
4. **核对 `in_flight`。** 按 dispatch_id 列出已派发且没有匹配 worker-return 的工作；它不自动
   压掉无关 runnable。
5. **读取派生分区。** `runnable/withheld` 只展示 renderer 从当前机械事实推出的业务动作；
   `implement/fix` 仍绑定存在且 ready 的 Ticket；attempt/finding 只承载 investigate/verify。
6. **扫描完整范围。** 主控结合批准合同、剩余工作、现有 ER/checkpoint/handoff 与现场事实发现
   其它工作，并自行判断授权和资源边界。
7. **保留 legacy 输出。** `selected/parallel_matches/other_matches/suppressed_matches` 继续按
   旧优先级生成，主控不依据它们裁掉新分区中的工作。

缺失 trail 时，依赖 ticketing/trail 的 `ticket.investigate.no-carrier` 与
`attempt.walking_skeleton_overdue`（当 3.6 输入不可计算时）保持 unknown，不能用“没有事件”
替代证据；state/gate 类事实仍按第 2 节判定。
