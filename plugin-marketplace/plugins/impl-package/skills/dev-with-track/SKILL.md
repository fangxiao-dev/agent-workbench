---
name: dev-with-track
description: 当批准 implementation plan 正式开始或恢复执行、确定业务重点与候选范围、记录 evidence、处理 findings 或写 Gate 时使用；拥有 Ticket readiness、语义裁决与 State/Evidence/Gate。
---

# Dev With Track

主控依据已批 Plan 判断哪些 Ticket 能开工、哪些结果能验收，凭当前 Attempt 的直接证据写 Gate。适用 3.7 Journey，其他旧包冻结、不迁移。
开工只读 `$dispatcher` 的执行原则。业务、协作与状态的分工见 [Control Flow](references/control-flow.md)。

## Restore

报告模式的包（所有 Ticket 写了 `requiredReview.tracks`）不需要绑定和 `impl-dispatch:` 声明，审阅与分诊按 do-review 的 [report-mode](../do-review/references/report-mode.md)，status、satisfy 与 Gate 从报告和 git 推导。其他包首次确认 package anchor 后，支持绑定的宿主用 `python <plugin-root>/hooks/impl_package_hooks.py activate --package <package>` 绑定当前 session，离开时 `deactivate`。
`Impl-Package Resume Capsule v1` 只提供入口。复核 package、Attempt、HEAD、checkpoint 与 initial approval，按 [Runtime Protocol](references/runtime-protocol.md#codex-resume-capsule) 判断完整恢复或增量更新。
按[恢复顺序](references/runtime-protocol.md#恢复顺序)核对最新决定、后续更正、授权原文、在途、待消费回执与失效项。即使状态未变，撤权或改向也要停止旧动作。笔记不授权，证据或授权不足只暂停受影响动作。

## 业务判断点

1. 开工、直接调用、恢复、派发前和每次返回后，先看 `$dev-loop` 的 `dev-loop status`（同源 JSON 用 `impl_package_state.py status --package <package> --json`）。
   先查 `blocking`、`inFlight` 和 `pending_returns`，先消费已有回执，不重派在途工作。有全局阻断时先解除。
   主控结合剩余工作和 `actions` 判断 `next` 与 `alternatives`，交所属工具登记执行，再刷新状态。偏离或表外行动按命令用 `--reason` 或 `--override` 记理由。
2. **依赖与重点**。`implementation` 阻止绑定未稳定语义的实现，`acceptance` 只阻止正式验收与状态宣称，独立实现可并行。`release` 在 Gate 前复核。
   Decision/Spec 能唯一裁决就按实现缺陷处理。来源缺失、含糊或冲突先补证据或回 `/impl-package:req-align`。有多个合理业务结果交 Owner，裁决前不派相关写入。
3. **派发**。给 `$dispatcher` 目标、事实、授权、候选 subject、依赖、验收条件与禁改范围。主控自做同样遵守写入归属、自证与独立 delta review。
   Claude 原生 `Agent`/`Task` 按[派发声明](references/runtime-protocol.md#claude-原生派发声明)写 `impl-dispatch:` 并处理拒绝。Progress/checkpoint 不授权派发。
4. **消费返回**。核对可归因 diff、证据、残留、清理和审阅状态。局部 `DONE`、`PASSED` 或 checkpoint PASS 只释放对应候选。`INCOMPLETE` 只说明局部未完成。
   未实现部分继续实施，缺验收证据保持 `acceptance pending`，真实缺陷按影响安排 `fix`。每次状态变化须有直接 evidence。

## Owner 边界

- 主控负责 Ticket readiness、语义裁决、State、Evidence、Execution Record、Checkpoint 与 Gate。Dispatcher 管候选选择、委派合同、资源隔离、receipt、return、delta review、reviewer lifecycle 与 idle。
- Owner 或宿主选择 provider/executor/model/profile。push、merge、发布、生产或共享环境写入、数据迁移、删除需独立授权。高风险动作先明确 rollback 与可观察结果。

## State、ER 与 Trail

- `.impl-package/state.json` 是运行事实源。worker 只返回结构化事实，主控用 `impl_package_state.py` 语义 CLI 写入。被拒按报错处理，stale 先重读。矛盾、部分写入或跨阶段对账直接核对 state 与 artifact，复杂时可委派只读调查。
- 查唯一 writer、Task/Ticket 关系或 Journey 合同（§7）用 [Composition Contract](../../references/impl-package-composition-contract.md)。
- 查字段、命令与派发回执用 [Current State](../../references/impl-package-current-state.md) 的 State schema、Ticket 与 evidence、Trail 合同。
- 恢复、返工、写 evidence 或 Gate 时按 [Runtime Protocol](references/runtime-protocol.md)。关键取舍当场写回 Decision/Spec 或 `recovery judgment`，修订标明替代关系，不另建决定日志。
- 显式 handoff 先写 checkpoint 再轮换 trail，写错追加更正。连接中断后按幂等事实恢复。

## Journey 验收

1. 每次合入后按 `$run-acceptance` 从第 1 步走到当前最远一步。每个 run 先执行 `plan.yaml` 的 `harness.setup` 与 `harness.precheck`，登记 `run-setup`，用自己新建的业务对象（见 `validation-harness`）。
2. 每步走通立即按 Current State 登记当前比较点的 `journey-step`。`actor`、`entry` 分别逐字取 `acceptance.yaml` 的 `role`、`operationEntry`，不能用 `control`。
   page 每步截图加 `manualBy`，图片可放包内或忽略的 `output/qa/<runId>/…`，截图不进 git。仅 `evidence.mode = playwright` 且 `playwrightSteps[]` 点名时录 trace。
   UI 就绪前 API 预演记 `surface: api`，只计 `rehearsalReach`。局部测试、mock 和套件只帮助定位。分层取证按需查 [progressive-system-evidence](../../references/progressive-system-evidence.md)。
3. Required Suites 按指定入口与环境跑，登记 `suite:<id>`。合同修订保持 `suites[].environment` 逐字一致，否则旧证据会被拒。
   澄清会改变用户可见结果时先 `package amendment add --affected <contract file>` 登记并告知 Owner，再继续不依赖它的工作。Amendment 待确认或漏登只阻止最终 `gate pass`。
   Gate pass 后纯文字更正用 `amendment add --post-gate` 登记并 `confirm`，不重开 Gate。Planned Verification 点名 Owner 亲验时用 `$run-acceptance` 模板登记。

## Review、Findings 与人工验收

- 主控按 [formal review requirement](../../references/impl-package-composition-contract.md#8-formal-review-requirement) 判断重大风险和 Plan/policy、Ticket Coverage 的 Required review。命中即保持 `PENDING_REVIEW` 至完成，单个 return 不决定审阅范围。
- `/impl-package:do-review` 管 initial、topic、finding-closure、terminal-final 的选轨、比较点、覆盖和闭合。主控消费报告，裁定 finding 等级、disposition、影响与期限，用 package CLI 写入。
- Dispatcher 按影响、资源和整合成本安排立即修、随相关下一步修或隔离并行修。延后仍挡依赖它的实现与验收。方向失去可信边界、同机制再现或跨多个 writer、入口、shared authority 时先用 `/diagnosing-bugs` 定位。
- 终审 FAIL/INCOMPLETE 后 `fix`，再由一名独立 reviewer 做 `finding-closure`，只核点名 findings。整包重审由主控按下节判断。
- required review 按 do-review 的 Review group continuation 收敛后，`review_rounds.py export --ledger <ledger> --apply` 批量写入 `review-home:<相对路径>` 记录，含 `reviewGroup`、`reviewRound`。
  去掉 `--apply` 只预览。当前目录所属包与 ledger 头 `Package` 不符且未传 `--package` 时按拒绝提示核对完整命令。
- revision 已合入、入边已释放、负责套件通过且 required review 完成后才 `ticket satisfy`。

## Verify and Gate

1. 临近完成时终审与 Journey 并行，哪边先出结果先分诊修复，逐条处理走查问题。影响在走 Journey 的修复在下个集成窗口同步。
2. 修后跑聚焦测试。证据待复验时先 `evidence impact --to HEAD`，按 R1/R2/R3 重走受影响步骤，其余 `evidence carry-forward`。只改包内文件不使记录失效。
   波及夹具、迁移、权限、时钟等前置或全局行为时整条重走。仅修复改变边界、合同、数据模型或范围很广时，主控判断升级整包终审或从第 1 步重走。
3. 终审后每次修复由 `finding-closure` 或独立 reviewer 审 diff，向 `review.terminal_summary.deltaReviews` 追加 `from`、`to`、`artifact`、`verdict`、`reason`、`judgedBy`。
   terminal pass 要求阻断 findings 已闭合，`review.terminal_summary` 证明 terminal-final 覆盖完整，从终审 HEAD 到当前 HEAD 有连续 PASS 链。unknown 拒绝。
4. 全量门禁最后在最终 HEAD 上跑一次，不作为合入前提；此前通过且不受后续改动影响的集成证据按第 2 条沿用。只查 current Attempt，按 Journey 与 Required Suites 两层核对，检查 `journeyVariants[]`、Ticket/依赖、终审、Amendment、发布顺序及既有终态条件。
   缺必需事实或 unknown 时拒绝通过。先 `gate preflight`，退出码 0 再 `gate pass`。`gate blocked` 保持 active，记录缺口与 next action，继续独立工作。`fail|defer` 如实终结，后续实现进 patch Attempt。
5. terminal Gate 完成 Stage 7。将 verdict、comparison commit、evidence、Durable Delta 与 truth pointer（或 `noDurableDeltaReason`）写入 `attemptHistory[].gate`，随后冻结 state、checkpoint 与 Execution Record。

**流程例外**。仅流程顺序拒绝可用 `--override "<理由>"`，在当前 Attempt trail 留 escape，Owner Summary 列出。hook 声明用 `override="<理由>"`，do-review 记 ledger decisions，kickoff 记 overrides。
- 可放行范围为 `gate pass` 的 Journey reach、Required Suite、Ticket/依赖、terminal coverage、活体引用、Amendment、release，以及 `ticket satisfy` 的依赖与证据。
- 派发限 Ticket 状态、依赖、DONE 候选、draft Ticket、root-cut plan 轮。`evidence add` 限承接链、首步对象复用、缺 run-setup。
- 不可跳过 terminal Gate comparison commit 等于 HEAD、Attempt 冻结保护、trail 完好且未冻结、state 有效、artifact 存在性/sha256/trace、evidence revision 祖先、在途去重、lease 冲突与 kickoff `owner_confirmed`。

**完成声明不能宽于 evidence**。只实现部分 Spec AC 就只报该子切片。证据缺失或 stale 报 `implemented, not verified` 或具体 pending gate。
- 能否合入按[合入条件](../../references/impl-package-composition-contract.md#合入条件)判断，`gate-before-merge` 的包照其要求。合入未 Gate 报 `Integrated, gate open`。合入缺事前 Owner 授权记录须报 process violation。
- 复用 subagent、Execution Record 或 CI 证据先对照实际 diff，不能只信成功标签。lint≠build，unit≠integration，mock 不是真实 browser/provider/E2E。
- terminal metadata commit、merge 或环境变化后，声明前重审 delta。行为代码、合同或影响行为的配置变化使旧 Gate 失效，进入 patch Attempt 重验受影响范围。仅 runtime metadata 变化可复用来源完整的行为证据。
- 汇报先说产品结果，依据权威事实给出 Ticket 总数、剩余数、blocker、是否 closed 和待 Owner 决定项。按需用 `package render --view gate` 查看 Journey、套件、待确认 Amendment、发布顺序与最终版本。
