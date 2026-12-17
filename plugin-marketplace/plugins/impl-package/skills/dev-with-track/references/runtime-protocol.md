# Runtime Protocol

运行状态唯一来源是 `.impl-package/state.json`；格式和命令见 `../../../references/impl-package-current-state.md`。

## Codex Resume Capsule

Codex Hook 已激活 current package 时，`SessionStart` 可注入 `Impl-Package Resume Capsule v1`。Capsule 只提供 session/package、Attempt、HEAD、state-valid、blocking/next/stages 与在途/待审摘要；它不拥有业务裁决，也不充当 Evidence、Acceptance、Gate、closure 或 dispatch 授权。

Capsule 与 current package/HEAD/approval 匹配时可作为恢复入口；首次恢复缺失/失配、Hook 不可用、读取 warning、未知外部状态变化、状态更新失败（含 CAS 失败）或部分写入时执行完整恢复。已知 CLI 成功更新后按 delta 更新当前事实。Capsule、checkpoint、笔记和旧状态都不授予权限；状态未变不代表最新决定或授权未变。

Capsule 的 `projection-complete: false` 表示宿主长度预算只能承载摘要；先按其中命令读取完整只读 JSON 状态，再判断候选或写入。完整状态由 `python <plugin-root>/scripts/impl_package_state.py status --package <package> --json` 提供（`dev-loop status` 输出同一引擎结果）。

## 恢复顺序

1. 运行 `package validate`；有错误时按输出定位到文件与字段修复。
2. 用 `package render --view progress` 查看当前 Attempt、lifecycle、Gate、blocker、active checkpoint 和恢复入口；需要 Gate 或执行记录时用 `package render --view gate` / `--view execution-record`（stdout 输出，不写回包）。
3. 运行 `dev-loop status` 或 `impl_package_state.py status --json` 取得 blocking、stages、下一步与备选（同一 next-step 引擎）；Progress/checkpoint 不授权 dispatch，引擎输出不替代主控扫描剩余工作。
4. 即使状态与 HEAD 无冲突，也按当前动作核对最新决定、后续更正与授权原文（Owner 指令、Decision/Spec/Amendment、plan authorization、trail 后续记录），并核对在途派发、待消费回执与失效项（`NEEDS-REVALIDATION`、`invalidatedBy`、superseded/withdrawn Amendment）。状态未变但已撤权或决定反转时按新决定停止旧动作；授权或证据不全时暂停受影响动作，不重复派发在途工作。
5. 只打开当前候选需要的 `plan.yaml`、`tickets/*.yaml`、`execution/<attempt>/execution-record.jsonl` 与 evidence。
6. 记录派发、返回或恢复待派审增量时，读取 [Current State](../../../references/impl-package-current-state.md) 的 Trail 合同；取得真实 receipt 后记录 dispatch，消费结果后用语义 Ticket/evidence/recovery/trail 命令写权威事实。

## Claude 原生派发声明

已绑定实施包的 Claude Code 会话，`Agent`/`Task` 由插件的 PreToolUse / PostToolUse hook 自动审批与记账。先读 `dev-loop status` 选候选；每次派发的 prompt 第一行写一行声明：

```text
impl-dispatch: candidate=<candidate_id> subject=<ticket:<id>|finding:<id>|attempt> mode=<investigate|implement|fix|verify> [resources=<key,key>] [override="<理由>"]
```

- 可选的 `override="<理由>"`（引号内可含空格）用于放行流程顺序类拒绝（Ticket 非 PENDING、implementation 依赖未释放、候选已 DONE、draft Ticket、root-cut 未过 plan 轮）：hook 会在 trail 追加 `kind=escape` 记录后放行；在途重复派发、trail 损坏、state 无效、Attempt 冻结、lease 冲突仍硬拦。
- `mode` 与 subject 遵循 Trail 合同：`implement`/`fix` 只能用于 `ticket:<id>`，`attempt` 与 `finding:<id>` 只用于 `investigate`/`verify`。方案复审用 `mode=verify`；`plan` 阶段记录在 do-review ledger，不能写成执行 trail 的 `review_phase`。
- PreToolUse 从声明构造 dispatch intent（`dispatch_id` 由 hook 生成，`worker` 取 `subagent_type`，`chosen` 取 `mode`，`resource_keys` 取声明的 `resources`；带 `resources` 时当场 acquire lease），并当场执行现有准入检查（draft Ticket、全局阻断、trail 坏行、subject/mode、依赖与在途工作、方案门禁）。不通过即 deny 并给出原因；没有声明行也 deny 并提示格式。未绑定包的会话照旧放行。
- PostToolUse 用宿主返回的 agent id 作为 `receipt`，把 `outcome=RUNNING`、`returned=false` 的 dispatch 自动追加到 canonical trail；宿主未返回 agent id 或记账失败时，自动释放本次预取的 lease。
- 声明行之后的 prompt 正文照常写给 worker。`trail append` 手动路径保留给 CLI 与 Codex。

这道宿主拦截覆盖安装了该 hook 且按实际 session ID 绑定实施包的 Claude 原生工具。旧的 `default` 仓库绑定只供恢复，不授权或拦截其它会话的派发。CLI、外部进程和其它宿主不经过这个宿主拦截；它们仍受语义 CLI 的登记准入约束。启动后发现新阻断，先保留已启动 worker 的真实回执并处理在途工作；新阻断只影响后续准入，不抹掉已发生的派发。

## Evidence 与 Execution Record

Evidence 使用存在的仓库相对路径，可带 anchor，并足以解释状态变化；3.7 package 的 artifact 必须落在 package 内，唯一例外是 review artifact 可写 `review-home:<相对审阅根的路径>`（只做语法校验）；record 带 `kind` 与 `evidenceKey`（见 current-state）。登记多条 evidence 时一律用数组一次提交，一次登记一个 revision：bash 用 `printf '<array-json>' | python impl_package_state.py --package <package> evidence add`；PowerShell 先把整段 JSON 数组 `Set-Content` 到临时 `evidence.json`，再 `Get-Content -Raw evidence.json | python impl_package_state.py --package <package> evidence add`，不要在 shell 里现场拼 hashtable。整批合法才写入，非法批次不部分写入。checkpoint 是恢复边界；judgment 记录执行期 decision、finding disposition、failure learning 与外部证据解释。关键取舍在发生时用 `recovery judgment` 写明结论、理由、否决原因、授权出处、必要证据与未决问题，后续修订注明替代关系；方向或合同修订进 Decision/Spec 并标明替代，不另建决定日志。routine state change、普通 PASS 和可从 Git/state 推导的事实不重复写入 Execution Record。

## Readiness、返工与调度

- 新 package 由 Ticket typed dependency 决定业务 readiness；Dispatcher 只执行已获业务放行的候选。
- plan/contract 变化只使 affected subset 进入 revalidation，并沿用 initial bundle approval。
- worker return 不可归因或 `INCOMPLETE` 时，核对 dispatch identity、进程、diff、residue 与上下文。边界可信则沿原 worker 恢复；边界失真则由 Dispatcher 先调查受影响范围再决定 worker。业务 `BLOCKED` 原样保留。
- 恢复旧 Attempt 时，机器只读忽略历史候选清单；主控读取旧 trail/候选清单及 Execution Record、checkpoint、handoff，沿用其中仍成立的授权和资源限制，无需重写旧记录。
- native dispatch 已成功但 CLI 因全局 blocking 未记入 trail 时，保留真实 receipt 与 `dispatch_id`，刷新 canonical facts 后补齐该次记录；记账恢复不得重派 worker。

## Findings、Review 与 Gate

- accepted Track C finding：先消费 do-review 在同一 ReviewRun 内完成的独立 source recheck；该动作不改变 Ticket/Attempt 状态。
- current sources uniquely decide：把 finding 作为 implementation/evidence defect，保留原始意见、定位和裁决，交 Dispatcher 按影响、资源和整合成本安排 fix。
- source missing/ambiguous/conflicting：回 req-align；多个合理业务结果请求 Owner，结论前不派 mutation。
- 其他 accepted finding：沿用 implementation、安全、证据或知识分流；review topology 与 closure 由 do-review 拥有。
- durable knowledge：Stage 7 把 durable delta 与 truth pointer 写入 state Gate 记录，后续交 backfill。

Gate 记录写入 state 的 `attemptHistory[].gate`（verdict、comparisonCommit、reason、environment、evidence、durableDeltas、noDurableDeltaReason）；需要阅读时用 `package render --view gate`，不手写文件。terminal Gate 同时生成 `.impl-package/attempts/<attempt>.json` 的只读 Ticket 快照。历史快照缺失时只用明确 revision 运行 `package archive-attempt` 补录。terminal Gate 后全部 runtime mutation fail closed。
