# Impl-Package Current State (3.7)

现役运行格式是 3.7（`state.formatVersion: "3.7"`，合同 YAML 顶层 `schemaVersion: "3.7"`）。runtime 只支持 3.7：其它 `formatVersion` 的旧 package 所有命令统一报 `format <v> is no longer supported; start a new package`，不迁移、不双读。Git commit ID 是历史锚点。合同文件职责与验收语义见 [composition contract](impl-package-composition-contract.md)。

## 文件与事实源

```text
<package>/
├─ decision.md
├─ spec.md
├─ package.yaml
├─ acceptance.yaml
├─ contract-design.yaml              # 仅 disposition = detailed 时存在
├─ plan.yaml | <attempt>.patch-plan.yaml
├─ tickets/<slug>.yaml
├─ execution-findings.yaml
├─ execution/<attempt>/execution-record.jsonl
├─ .impl-package/state.json
└─ .impl-package/attempts/<attempt>.json
```

`state.json` 是 package 唯一可写 current-state，只经 `impl_package_state.py` 语义命令写入；直接手改 `state.json`、`execution-record.jsonl`、`trail.jsonl` 视为无效写入，validate 会因哈希、序号或引用不一致失败。`.impl-package/attempts/` 保存 terminal Attempt 的不可变 Ticket 状态快照，只供历史查看。主 session 是唯一 writer；worker 只返回结构化证据。

已退役的 `progress.md`、`gate.md`、`execution/<attempt>/execution-record.md` 不提交，只由 `package render` 按需输出到 stdout：

```text
python <plugin>/scripts/impl_package_state.py --package <package> package render --view progress [--attempt <id>]
python <plugin>/scripts/impl_package_state.py --package <package> package render --view gate [--attempt <id>]
python <plugin>/scripts/impl_package_state.py --package <package> package render --view execution-record [--attempt <id>]
```

`--attempt` 省略时取 `state.attempt.id`；指定历史 Attempt 时从 `attemptHistory` 与对应 JSONL 读取，不存在报错。渲染只读，stdout 只有 Markdown，不写回包、不进入版本控制。`package refresh-progress` 已退役，调用时报错并提示 `render --view progress`。

路径口径固定：`attempt.plan`、`predecessors`、evidence 与 checkpoint evidence 是 repository-relative；`attemptHistory.executionRecord` 是 package-relative 的 `execution/<attempt>/execution-record.jsonl`。

## State schema

```json
{
  "formatVersion": "3.7",
  "attempt": {"id": "initial", "plan": "docs/implementations/topic/plan.yaml"},
  "attemptHistory": [{
    "id": "initial",
    "plan": "docs/implementations/topic/plan.yaml",
    "gate": null,
    "executionRecord": "execution/initial/execution-record.jsonl"
  }],
  "tickets": {"TKT-01": {"state": "PENDING"}},
  "evidenceIndex": {
    "journey:run-01:J1-S1": [{
      "kind": "journey-step",
      "runId": "run-01", "journeyId": "J1", "stepId": "J1-S1",
      "actor": "<acceptance.yaml 该步的 role>",
      "entry": "<acceptance.yaml 该步的 operationEntry 原文>",
      "surface": "page",
      "inputRef": "<承接的业务对象 ID，handoff 为 null 时 null>", "outputRef": "<本步产出的业务对象 ID>",
      "artifact": "<package-relative file>",
      "revision": "<git commit>",
      "environment": "<run 使用的 environment 字符串>",
      "conclusion": "supporting",
      "invalidatedBy": null
    }]
  },
  "activeCheckpoints": {"attempt": {
    "next": "<one next action>", "blocker": null,
    "evidence": ["<package-relative file>#anchor"]
  }},
  "acceptance": {
    "contractBaseline": {
      "head": "<init HEAD>",
      "files": {"spec.md": "<blob hash>", "package.yaml": "<blob hash>", "acceptance.yaml": "<blob hash>"}
    },
    "amendments": [{
      "id": "AM-1", "summary": "<一句话>", "affected": ["spec.md"],
      "affectedBlobs": {"spec.md": "<registration-time Git blob hash>"},
      "artifact": "amendments/AM-1.md", "status": "PENDING"
    }]
  }
}
```

- `attemptHistory` 只作轻量导航，不含持久化 `lifecycle`；`lifecycle`（`active`/`frozen`）由当前 Attempt 的 `gate.verdict` 推导，terminal verdict 为 `pass | fail | defer`。
- Gate 记录写入当前或历史 `attemptHistory[].gate`：`verdict`（`pass | fail | blocked | defer`）、`comparisonCommit`、`reason`、可选 `environment`、`evidence[]`、`durableDeltas[]`（`{deltaId, statement}`）、无 delta 时必填 `noDurableDeltaReason`。不再写 `gate.md`、Execution Record header 或 progress 投影。
- `releaseOrder`、`harness`、`predecessors` 不复制进 state，以 `plan.yaml` 为唯一声明源。
- `evidenceIndex` 与 `activeCheckpoints` 只覆盖 current Attempt；`activeCheckpoints` 覆盖写当前值，是正常跨 session 唯一恢复事实源。
- `acceptance.contractBaseline.files` 必含 `spec.md`、`package.yaml`、`acceptance.yaml`；`decision.md`、`contract-design.yaml` 存在时也必须列入；只允许这五个键，值为完整 Git blob hash。
- `amendments[].affected` 只允许五个合同文件键；登记时的 blob 写入 `affectedBlobs`（匹配规则见下文 Amendment 匹配）。
- terminal Gate 自动写入 `.impl-package/attempts/<attempt>.json`；历史缺档时只能用明确 Git revision 执行 `package archive-attempt`，已有不同快照时命令失败，不覆盖。

## Ticket 与 evidence

Ticket 状态为 `PENDING | BLOCKED | NEEDS-REVALIDATION | SATISFIED | RETIRED`；`RETIRED` 必须带 `disposition: waived | superseded` 与 evidence，superseded 还需 successor。`NEEDS-REVALIDATION`、`BLOCKED` 不释放依赖；依赖释放与 release 边规则见 composition contract §6。恢复只认 `activeCheckpoints`，runtime 不从 Execution Record 推导 active checkpoint。

`execution-record.jsonl` 每行一个 JSON object，必填 `id`（`<attempt>-ER-<n>` 连续递增）、`seq`（等于 n）、`purpose`、`subject`、`title`、`content`（Markdown 文本）；可选 `nextAction`、`evidence[]`、`ts`。禁止 `lifecycle`、`gate` header 字段；追加由 `recovery judgment` 等 CLI 完成。

`execution-findings.yaml` 顶层含 `schemaVersion`、`status`（`active | paused | closed`）、`created`、`findings[]`；每条 finding 必填 `id`、`date`、`attempt`、`summary`、`promotion`（`decision | spec | execution-record | durable-delta | none`），可选 `reviewTrack`、`triagePending`、`sourceRecheckPending`、`gradingPending`。

`evidenceIndex` 按 `evidenceKey` 索引，key 由 runtime 从 record 推出（传入的 `evidenceKey` 必须与推导一致）；`timing` 可省略；`artifact` 默认是 package 内路径（`<package-relative file>`，如 `execution/<attempt>/reviews/…`），`kind=review` 也接受 `review-home:<相对审阅根的路径>`，其余 kind 拒绝 `review-home:`；`conclusion` 取值为 `supporting | contradictory | inconclusive`。

| kind | 必填的专有字段 | evidenceKey | 说明 |
| --- | --- | --- | --- |
| `journey-step` | `runId`、`journeyId`、`stepId`、`entry`、`surface`（`page \| file \| log \| api`） | `journey:<runId>:<stepId>` | 校验对照 `acceptance.yaml` 规范化模型：`actor` 必须等于该步 `role`，`entry` 等于 `operationEntry`；`page` 默认是截图加 `manualBy`（截图在 package 内，或直接用被 git 忽略的 `output/qa/<runId>/…` 本地路径，相对主工作区），`acceptance.yaml` 中 `evidence.mode = playwright` 且 `playwrightSteps[]` 点名的步骤才用 package 内 trace `.zip`（动作须含对该步 `control` 的 click/press/fill，否则拒绝）；`file` 需用户实际收到的文件（不接受 .md/.txt/.log），runtime 存其 sha256；`log`（对应 `entryType = record` 步）的 artifact 须为 package 内文件；`api` 恒接受；同一 run 内顺序只约束承接链（`handoff` 为 null 的步骤开新链，可单独起 run 或补走；链内按 `acceptance.yaml` 步骤顺序登记），也可追加到已有 run 补走；有承接的步骤另开 run 起步时 `inputRef` 须等于其他 run 上一步有效记录的 `outputRef`，但该 run 缺前序步骤，不计入 reach；`handoff` 非 null 时，`inputRef` 必须等于同一 run 上一步的 `outputRef`，否则 `evidence add` 拒绝；失败不覆盖旧 run，另起新 run |
| `run-setup` | `runId` | `run-setup:<runId>` | artifact 为 `plan.yaml` 的 `harness.setup` 与 `harness.precheck` 输出（package 内文件）；某 runId 的 `journey-step` 必须在该 run 已有有效 `run-setup` 后才被接受 |
| `suite` | `suiteId` | `suite:<id>` | `environment` 必须等于 `acceptance.yaml` 中该套件的 `environment`；归属由 Ticket `coverage.suites[]` 反查 |
| `review` | `ticket`（Ticket ID 或 `package`） | `review:<ticket>` | 报告模式的包不用此记录，`ticket satisfy` 与 Gate 直接读审阅报告（见 do-review `references/report-mode.md`）。其他包：per-Ticket required review 的结果；由 `review_rounds.py export --ledger <ledger> --apply` 生成，包外 artifact 写 `review-home:<相对审阅根的路径>`，旧包内相对路径继续有效；最终 HEAD 的 review 仍由 terminal-final 承担 |
| `release` | 无 | `release` | artifact 为 package 内发布顺序表 |

**登记 revision**：`journey-step`、`run-setup`、`suite` 的 `revision` 只须是当前 HEAD 的 ancestor（非 ancestor 拒绝；`journey-step` 引用的 `run-setup` 按其自身 revision 核对）；是否过期由有效性规则判定，过期的记录重验或 `evidence carry-forward`。

**有效性**：记录的 `conclusion` 为 `supporting` 且未被 `invalidatedBy` 标记；`revision` 等于 Gate comparison commit，或两者之间在本 package 目录外只改动了非运行时路径（默认 `docs/**`、`**/*.md`、`.agents/**`、`.claude/**`，不可配置），或两者之间有运行时改动但记录带 `carriedForward` 且 `to` 等于 comparison commit（或为其祖先、`to..comparison` 之间仅非运行时改动）；suite evidence 的 environment 与 `acceptance.yaml` 字符串精确匹配，同一 Journey run 的 step evidence 使用同一 environment；active Attempt 的包内 artifact 文件存在，`review-home:` artifact 只做语法校验（相对、无 `..`），不要求文件存在。不满足的记录待复验，旧记录保留。Gate 只在缺少当前有效替代时保留 stale blocker：非 Journey evidence 需同 key 的当前有效 supporting 记录；Journey 历史 step/setup 需该 Journey 的完整有效覆盖（同一 run）。invalidated 或非 supporting 记录不构成替代。terminal Gate 在任何持久化写入前按 comparison commit 的完整冻结合同（`spec.md`、`package.yaml`、`acceptance.yaml`、存在时的 `contract-design.yaml`）校验，并由 `contractBaseline` 或已登记 Amendment 的 blob 证明归属；历史合同缺失或 blob 不匹配时拒绝。活动 Attempt 校验工作区合同。

**进度**由 `journey-step` 记录派生，不存储：**reach** 是同一 run 内从第 1 步起（沿用步按 `carriedForward` 计入，不跨 run 合并）、surface 与 `acceptance.yaml` 该步 `entryType` 一致（page—page、file—file、record—log）的连续有效步数，Gate 只认它；**rehearsalReach** 不限 surface。链尾步骤也可在原 run 重登；补走 `handoff` 为 null 的步骤用原 `runId` 追加；该 run 的 `run-setup` 已过期时需 `evidence carry-forward` 或同 `runId` 补登新的 `run-setup`。Owner Summary 由 `package render --view gate` 派生，形如 `J1 …：页面走通 2/4 · API 预演 4/4`，并列出走查步骤与被 `carriedForward` 沿用的证据（key、from→to、reason、judgedBy；同样出现在 Gate 评估的 `carriedForwardEvidence`）。`carriedForward` 是可选字段 `{ "to": <commit>, "reason": <非空文本>, "judgedBy": <非空文本> }`，只由 `evidence carry-forward` 写入（`evidence add` 不接受）；`invalidatedBy` 优先，仍可推翻沿用。

**impact 覆盖路径**：`evidence impact` 只读 `acceptance.yaml` 的 `suites[].covers[]` 与 `steps[].covers[]`，与运行时改动路径求交；未声明 `covers[]` 时按不可推出处理（保守视为受影响），不从 Entry 文本或路由 token 猜测。

**Amendment 匹配**：`affected[]` 只允许 `decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、`contract-design.yaml`。合同文件当前 blob 不同于 `contractBaseline` 时，必须有一条 Amendment 为该路径记录相同 blob；旧 state 中没有 `affectedBlobs` 的 Amendment 不覆盖当前内容。每条 Amendment 都需 Owner 确认后才不再阻止 `gate pass`；登记后合同文件又变化时，先 `amendment add` 覆盖当前内容的新条目，再 `amendment supersede --id <旧 id> --by <新 id>`（新条目须包含旧条目的全部 `--affected`）；已不适用的 PENDING 条目用 `amendment withdraw --id <id> --reason <原因>` 撤回（状态 WITHDRAWN，不阻止 Gate）。终版 Gate pass 冻结 Attempt 后，Owner 同意的纯文字更正用 `package amendment add --post-gate` 登记再 `confirm`；Journey 步骤的非预期字段、Required Suites、Rule→Suite 绑定必须与 Gate 时的合同一致，否则开新 Attempt。

## 命令

根 router 的语义组为 `package`、`ticket`、`evidence`、`recovery`、`gate`，另有低层 `trail` 组（dispatch/return 记账，见下文 Trail 合同）。长参数表以 `--help` 为准。`gate pass`、`ticket satisfy`、`evidence add`、`trail append` 接 `--override "<理由>"`：只放行流程顺序类缺口，并把 `kind=escape`（deviation=命令名+缺口摘要，reason=理由）追加到当前 Attempt trail；trail 损坏或冻结、Attempt 已冻结、artifact/sha256/trace/revision 祖先、`--expect` CAS 与在途/lease 等硬检查不受影响。Owner Summary（`package render --view gate`）列出当前 Attempt 的 escape 记录。

```text
python <plugin>/scripts/impl_package_state.py status --package <package> [--json]   # 只读下一步引擎：blocking / stages / next / alternatives / reminders
python <plugin>/scripts/impl_package_state.py --package <package> package check-spec [--spec <repo-relative spec.md>] [--acceptance <repo-relative acceptance.yaml>]
python <plugin>/scripts/impl_package_state.py --package <package> package init --attempt <id> --plan <repo-relative-plan>
python <plugin>/scripts/impl_package_state.py --package <package> package validate [--commit <commit>]
python <plugin>/scripts/impl_package_state.py --package <package> package render --view progress|gate|execution-record [--attempt <id>]
python <plugin>/scripts/impl_package_state.py --package <package> package archive-attempt --attempt <id> --from-revision <commit>
python <plugin>/scripts/impl_package_state.py --package <package> package amendment add --id <id> --summary <text> --affected <contract path> [--affected <contract path> ...] [--artifact <package 内路径>] [--post-gate]
python <plugin>/scripts/impl_package_state.py --package <package> package amendment supersede --id <旧 id> --by <新 id>
python <plugin>/scripts/impl_package_state.py --package <package> package amendment withdraw --id <id> --reason <原因>
python <plugin>/scripts/impl_package_state.py --package <package> package amendment confirm --id <id> [--id <id> ...] --confirmed-by <owner> [--confirmed-revision <commit，默认 HEAD>]
printf '<json>' | python <plugin>/scripts/impl_package_state.py --package <package> evidence add [--override "<理由>"]   # 单个对象、JSON 数组或 JSON Lines（每行一条）；整批合法才写入，报错带行号
python <plugin>/scripts/impl_package_state.py --package <package> evidence invalidate --key <evidenceKey> --invalidated-by <reason>
python <plugin>/scripts/impl_package_state.py --package <package> evidence carry-forward --key <evidenceKey> --to <commit> --reason <text> --judged-by <who>
python <plugin>/scripts/impl_package_state.py --package <package> evidence carry-forward --to <commit> --judged-by <who> --select run:<runId> --reason <text> --select kind:suite --reason <text> [--dry-run]
python <plugin>/scripts/impl_package_state.py --package <package> evidence impact --to <commit> [--judged-by <who>] [--json]
python <plugin>/scripts/impl_package_state.py --package <package> ticket satisfy <id> [--expect <state>] [--revision <commit，默认 HEAD>] [--environment <id>] [--override "<理由>"]
python <plugin>/scripts/impl_package_state.py --package <package> ticket block <id> [--expect <state>] --evidence <path>
python <plugin>/scripts/impl_package_state.py --package <package> ticket needs-revalidation <id> [--expect <state>] --invalidated-by <reason> [--evidence <path>]
python <plugin>/scripts/impl_package_state.py --package <package> ticket pending <id> [--expect <state>] [--revalidation-plan <path>]
python <plugin>/scripts/impl_package_state.py --package <package> ticket retire <id> [--expect <state>] --disposition waived|superseded --evidence <path> [--successor <id | attempt/ticket>]
python <plugin>/scripts/impl_package_state.py --package <package> recovery checkpoint --subject attempt|ticket:<id> --next <text> [--blocker <text>] [--evidence <path>] [--handoff]
python <plugin>/scripts/impl_package_state.py --package <package> recovery lease acquire --owner <worker-id> --key <resource-key> [--key <resource-key> ...]
python <plugin>/scripts/impl_package_state.py --package <package> recovery lease release --lease-id <id> --owner-token <token>
printf '<json>' | python <plugin>/scripts/impl_package_state.py --package <package> recovery judgment
python <plugin>/scripts/impl_package_state.py --package <package> gate preflight [--comparison-commit <commit，默认 HEAD>] [--durable-delta "<delta-id>: <事实增量及 truth pointer>" | --no-durable-delta-reason <text>] [--json] [--quiet --summary]
python <plugin>/scripts/impl_package_state.py --package <package> gate pass --comparison-commit <commit> --reason <text> [--override "<理由>"] (--durable-delta "<delta-id>: <事实增量及 truth pointer>" ... | --no-durable-delta-reason <text>)
python <plugin>/scripts/impl_package_state.py --package <package> gate blocked --comparison-commit <commit> --reason <gap and next action>
```

`package check-spec` 运行 `package_model` 的 Spec 阶段校验（schema、跨文件引用、`spec.md` 标题覆盖、surface 与 contract-design 对应、组合矛盾），不依赖 state；默认 `--spec` 为 `<package>/spec.md`，`--acceptance` 为同目录 `acceptance.yaml`。对已有 active Attempt 再次 `package init` 只发布/对齐当前 Attempt 的 Ticket，不删票；废弃旧票用 `ticket retire`。

`evidence add` 从 stdin 接受一个 evidence object 或一个非空 evidence object array。单对象输出为 `{evidenceKey, idempotent}`；数组输出为 `{records: [按输入顺序的单条结果], added, duplicates}`。批量输入先完成全部记录的规范化与校验，任一元素非法则整批失败且不写入 state；完全重复（含批内重复）只返回幂等结果。整批合法才原子保存 state。

`ticket satisfy|block|needs-revalidation|pending|retire` 的 `--expect` 可省略：省略时读取该 Ticket 在 state 中的当前状态作为期望值，显式提供时仍按 CAS 校验。`--revision`、`--comparison-commit` 等 commit 参数接受 `HEAD` 及 `git rev-parse --verify` 可解析的符号引用，入口统一解析为完整 SHA 后再校验并写入 state。`ticket satisfy` 的 `--revision` 省略时取当前 HEAD，提供时须是当前 HEAD 的 ancestor；被拒时一次列出全部缺口（套件、review、未释放入边）并附 `evidence add` 补登模板；负责套件与 required review 有有效 evidence，且 implementation/acceptance 入边已释放。`ticket needs-revalidation` 把 Ticket 置为 `NEEDS-REVALIDATION`（不释放依赖），并失效该 Ticket 自有的 evidence（`review:<id>` 与其 `coverage.suites[]` 中 `scope = ticket` 的套件记录，reason 为 `--invalidated-by`）；Journey step 与 package 级套件的 evidence 被多个 Ticket 共享，只用 `evidence invalidate --key` 失效。`gate pass` 把完整 Gate 记录写入 state `attemptHistory[].gate`，需要阅读时用 `package render --view gate`；待确认或漏登的 Amendment 只阻止 pass。`gate blocked` 记录缺口与 next action，Attempt 保持 active。`recovery lease acquire|release` lease 文件位于 `execution/<attempt>/leases/`。


## 下一步引擎（status）

`impl_package_state.py status --package <package> [--json]`（或 `dev-loop status`，`dev-loop view`）只读调用 `impl_package_runtime/next_engine/`，输出 `formatVersion`、`package`、`attempt`、`head`、`blocking`、`stages`、`next`、`alternatives`、`reminders`、`tickets`、`inFlight`、`agents`、`reviews`、`warnings`。读取失败（package model 加载失败、state/trail 不可读）一律 fail-closed：对应阶段为 `attention`，`blocking` 写入 `state-missing` 原因，`next` 只给出解除阻断的命令。

剩余规则集中在 `impl_package_runtime/next_engine/rules.py`：
- 全局阻断 `state-missing`（`blocking[].fix` 指向 `package validate` / `package init`）与 `terminal-frozen`（terminal Gate 已冻结 Attempt，新工作走 patch Attempt）；
- 动作 `multiple-ready-tickets`（`next` 派发首个 ready Ticket，其余入 `alternatives`）与 `no-carrier`（PENDING Ticket 无 investigate 载体且上下文未污染时给 `dispatch-investigate`）；
- 提醒 `walking-skeleton-overdue`（进入 `reminders`，同时列在 Gate 汇总中）。

`blocking` 非空时 `next` 只能是解除阻断的命令，`alternatives` 为空。

## Trail 合同

trail 是 `trail append` 写入的追加式 JSONL，路径为 `execution/<attempt-id>/trail.NNN.jsonl` 归档后接活动 `execution/<attempt-id>/trail.jsonl`；归档只带入 `dispatch`、`worker-return` 与 `review.dispatch_pending` 行，其余 fact 以活动文件为准。reader 作为 `next_engine` 的输入读取它，同时供 `dispatch_audit.py` 审计。

- subject 作用域：`attempt`、`ticket:<Ticket ID>`（或裸 ID）、`finding:<finding ID>`（或裸 ID，必须存在于 `execution-findings.yaml.findings[].id`）。`attempt` scope 默认只看 subject 为 `attempt`、空值或缺失的行。
- 每个非空行是 JSON object；公共字段 `v`（可选，reader 不因缺失拒绝旧行）、`seq`（可选，同一 `ts` 下 fact 后写覆盖）、`ts`（ISO 8601，`kind=fact` 必填）、`subject`、`kind`、`head`（记录时 Git SHA）。
- 事件类型：`dispatch`（`dispatch_id/candidate_id/subject/resource_keys/receipt/mode/chosen/outcome:"RUNNING"/returned:false/worker`，可带 `lease_id`）、`worker-return`（`subject/outcome/of/return_id`；代码增量同时带 `code_delta={base,head}` 与 `consumption_id`）、`fact`（`subject/key/value/ts`，可选 `seq`）、`escape`（`subject/deviation/reason`，可带 `of`；结构化事件，不进入 fact 通道）、兼容旧 `result` 及普通旧事件（`checkpoint`、`handoff`、`judgment`、`integration`、`review`）。
- 新 dispatch 必须带完整 identity；`implement/fix` 必须使用 `ticket:<存在的 Ticket ID>`；`attempt` 与 `finding:<id>` 只允许 `investigate/verify`。派发前 `trail append` 直接检查当前全局 blocking（`state-missing`、`terminal-frozen`），不需要携带指纹；CLI 机械校验 identity、subject/mode、implementation dependency、同一工作 in-flight、已 DONE candidate、draft Ticket 拒绝派发与全局 blocking。
- 封闭 fact key：`review.dispatch_pending`（待派审欠项，value 带 `return_id/code_delta/consumption_id/reason`）与 `review.terminal_summary`（attempt-scoped 终审结果事实）。未知 `kind=fact` key 由语义 CLI 拒绝；reader 读取历史未知行时忽略并给出 warning。兼容旧 candidate 清单的三个 key（`dispatch.candidates`、`trail.handoff_recovery_needed`、`trail.handoff_target_corrected`）仍可读取但不产生投影。
- 同一 `of` 只接受一个 `worker-return`；迟到、重复、错 subject 与普通 Ticket 状态转换不会覆盖首个有效 return；相同事件跨归档重试幂等。
- `review.terminal_summary` 形状与写入时机见 `../skills/do-review/references/output-templates.md`；读取时核对 `reviewRunId`、`comparisonHead`（当前 HEAD 完整 SHA，或到 HEAD 仅改非运行时路径）、`safetyApplicable`/`architectureApplicable`（必须为布尔值；缺字段即不完整）、必需轨 PASS（`Track A`、`Track C`，`safetyApplicable=true` 追加 `Track D`，`architectureApplicable=true` 追加 `Track B`）、每轨独占 artifact 与 `reused`/`reuseEvidence`（Track A 不可复用）。
- `review.dispatch_pending` 作为待派审欠项由 `dispatch_audit.py` 消费；`gate pass` / `gate preflight` 读取 `terminal_coverage_fact` 判定终审覆盖。
