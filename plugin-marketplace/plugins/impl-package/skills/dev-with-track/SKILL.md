---
name: dev-with-track
description: 当批准 implementation plan 正式开始或恢复执行、确定业务重点与候选范围、记录 evidence、处理 findings 或写 Gate 时使用；拥有 Ticket readiness、语义裁决与 State/Evidence/Gate。
---

# Dev With Track

开工只读 `$dispatcher` 执行原则（四行）；按需读 [Composition Contract](../../references/impl-package-composition-contract.md) §7、[Current State](../../references/impl-package-current-state.md) 的“State schema”与“Ticket 与 evidence”节、[progressive-system-evidence](../../references/progressive-system-evidence.md)。本 Skill 按 3.7（Journey 验收）书写；非 3.7 旧包冻结、不迁移。

**执行顺序由 `$dev-loop` 驱动**：开工、恢复和每次收到返回后先运行 `dev-loop status`，从可行动作中选择，到动作所属工具（正式审阅归 `/impl-package:do-review`）登记并执行，再重读状态；直接调用时同样先回到 `dev-loop status`。

## 业务判断点

- **依赖与重点**：`dev-loop status` 给出候选动作；`implementation` edge 阻止绑定未稳定语义的实现；`acceptance` edge 只阻止正式验收与状态宣称；`release` edge 在 Gate 前复核。Decision/Spec 能唯一裁决时按 implementation defect 处理；来源缺失、含糊或冲突时先回 `/impl-package:req-align` 或补证据；多个合理业务结果请求 Owner，结论前不派 mutation。
- **派发**：交给 `$dispatcher` 时提供目标、事实、授权、候选 subject、dependency、acceptance 与禁改范围；主控直接实现时遵守相同 write ownership、自证与独立 delta review。Claude 原生 `Agent`/`Task` 派发声明 `impl-dispatch:` 格式与拒绝处理见 [runtime-protocol](references/runtime-protocol.md#claude-原生派发声明)；Progress/checkpoint 不授权 dispatch。
- **消费返回**：核对可归因 diff、evidence、residue、cleanup 与 review 状态；局部 `DONE`、`PASSED` 或 checkpoint PASS 只释放对应候选，不等于 Ticket/package 完成；finding 等级、disposition、影响范围与期限由本 Skill 判断并用 package CLI 写入。

完成标准：每个状态变化有直接 evidence；局部结果未被误报为 Ticket/package 完成；Gate 只由 current Attempt 的 canonical facts 决定。

## Owner 边界

本 Skill 拥有 Ticket readiness、语义裁决、State、Evidence、Execution Record、Checkpoint 与 Gate；`$dispatcher` 拥有候选选择、委派合同、资源隔离、receipt、return、delta review 和 idle；provider/executor/model/profile 由 Owner 或宿主选择。业务→协作→状态读取 [Control Flow](references/control-flow.md)，恢复、返工、evidence 与 Gate mutation 读 [Runtime Protocol](references/runtime-protocol.md)。证据矛盾、部分写入、跨 stage 对账直接核对 current state 与 artifact，复杂时可委派只读调查。外部副作用（push、merge、发布、生产/shared mutation、数据迁移、删除）需独立授权；高风险动作先有 rollback 与可观察结果。

## Restore

首次确认 package anchor 后，宿主调用 `python <plugin-root>/hooks/impl_package_hooks.py activate --package <package>` 绑定当前 session（其他宿主跳过）。`Impl-Package Resume Capsule v1` 只提供恢复事实，仍复核 package、HEAD 与 initial approval；成功更新按 delta 更新，Capsule 缺失/失配、Hook 异常、warning、未知外部变化或更新失败按 [Runtime Protocol](references/runtime-protocol.md) 完整恢复。下一步由 `dev-loop status` 或 `impl_package_state.py status --json` 给出；偏离或表外行动用 `--override` 记录理由；离开时调用 `deactivate`。

## State、ER 与 Trail

Ticket 状态、Evidence、Checkpoint 与 Trail 都通过 `impl_package_state.py` 语义 CLI 写入（唯一 writer 与 Task/Ticket 关系见 Composition Contract）；被拒按错误信息处理，stale 先重读，worker 只返回结构化事实。显式 handoff 先写 checkpoint 再轮换 trail；trail 写错时追加更正。

## Journey 验收

- 每次合入后按 `$run-acceptance` 从 Journey 第 1 步走到当前最远一步；每个 run 先执行 `plan.yaml` 的 `harness.setup` 与 `harness.precheck` 并登记 `run-setup` evidence，使用自己新建的业务对象（见 `validation-harness`）。
- 按 current-state 登记 `journey-step` evidence：运行时改动后未受影响步骤用 `evidence carry-forward`，波及夹具、迁移、权限、时钟等前置/全局行为整条重走；UI 出现前的 API 预演登记 `surface: api`，只进 `rehearsalReach`。`actor` 取 `acceptance.yaml` 该步 `role` 原文，`entry` 取 `operationEntry` 原文（不是 `control`）；带 `manualBy` 的 page 证据须为图片，可放包内或 git 忽略的 `output/qa/<runId>/…`，截图不进 git；局部测试、mock 与套件结果只定位原因。
- 每次走通后立即登记（`journey-step` 只能在当前比较点登记），后续复测才能按 R1/R2/R3 只补受影响步骤；page 证据是每步截图加 `manualBy`，仅 `evidence.mode = playwright` 且 `playwrightSteps[]` 点名的步骤录 trace；命令见 current-state。
- 套件按 Required Suites 入口与环境运行，结果以 `suite:<id>` 登记；required review 收敛后（首组完成还需新组确认，见 do-review 的 Review group continuation）`review_rounds.py export --ledger <ledger> --apply` 整批写入 review 记录（`review-home:<相对路径>`，带 `reviewGroup`/`reviewRound`）；`export --ledger <ledger>` 只预览。当前目录所属的包与 ledger 头 `Package` 不一致且未传 `--package` 时，export 拒绝并打印完整命令。revision 已合入、入边已释放、负责套件通过且 required review 完成后 `ticket satisfy`；后续提交让旧记录待复验时重跑受影响 Journey，只动 package 内文件的提交不使记录失效。
- 实现中确认会改变用户可见结果的合同澄清，先 `package amendment add --affected <contract file>` 登记并告知 Owner，再继续不依赖它的工作；改合同时不要动 `acceptance.yaml` 的 `suites[].environment`，否则已登记的 suite evidence 会因 environment 不逐字一致被拒。Amendment 待确认或漏登只阻止最终 `gate pass`，`gate blocked` 记录缺口与 next action，不停工；Gate pass 后的纯文字更正用 `amendment add --post-gate` 登记并 `confirm`，不重开 Gate。

## Review、Findings 与人工验收

`/impl-package:do-review` 拥有 initial、topic、finding-closure、terminal-final topology、comparison point、coverage 与 closure；本 Skill 判断 formal review requirement 并消费报告。material risk 命中或 Plan/policy、Ticket Coverage 的 Required review 要求时产生 formal review requirement，触发条件见 [Composition Contract](../../references/impl-package-composition-contract.md#8-formal-review-requirement)；required review 完成前保持 `PENDING_REVIEW`，派发与 reviewer lifecycle 归 Dispatcher，formal topology 与 finding closure 归 do-review。

消费 return 按原因分流：未实现范围继续实施；验收证据缺口保持 `acceptance pending`；真正实现缺陷按影响安排 `fix`；`INCOMPLETE` 只表达局部未完成，formal review requirement 按实际 material risk 判断，不因单一 return 自动改成完整 topology。

已确认 finding 由 Dispatcher 按影响、资源和整合成本安排立即修、随相关下一步修或隔离并行修；延后不能放行依赖它的实现或验收；修复方向失去可信边界、同一机制再现或跨多个 writer/入口/shared authority 时先按 `/diagnosing-bugs` 定位，finding closure 归 do-review。

terminal pass 要求 `review.terminal_summary` 支撑的 terminal-final coverage 明确完整（unknown 时拒绝，含到当前 HEAD 的 deltaReviews PASS 链）且阻断 findings 已闭合；启动条件与复用遵循 do-review。返回 FAIL/INCOMPLETE 后下一步是 `fix` 加 `finding-closure`（一名 reviewer 只核对点名 findings）；修完后按 Verify and Gate 的收口原则补验，并判断是否需要升级整包终审。Planned Verification 有 Owner 本人验项时用 `$run-acceptance` 模板登记。

## Verify and Gate

**收口判断**（没有固定顺序，全量门禁最后在最终 HEAD 上跑一次）：
- 差不多完成时，终审和 Journey 走查同时开始，不规定先后；哪边先出结果就先修哪边：终审结论一回来就分诊、修复；Journey 走完一条、发现一个问题就修一个，不等其余 Journey。若修复会影响正在走的 Journey，在它的下一个集成窗口同步进去，受影响的步骤按影响面补走。
- 修完后按影响面补验：受影响的 Journey 步骤重走（看 `evidence impact`），其余步骤用 `carry-forward` 沿用；修复的 diff 做一次 delta review（`finding-closure` 或独立 reviewer），结果追加到 `review.terminal_summary` 的 `deltaReviews`，字段为 `from`、`to`、`artifact`、`verdict`、`reason`、`judgedBy`；跑聚焦测试。只要有一条从上次终审 HEAD 连到当前 HEAD 且都 PASS 的 `deltaReviews` 链，Gate 即认为终审已覆盖当前 HEAD。
- 只有修复改动了边界、合同、数据模型，或涉及面很广时，才重启整包终审，或从第 1 步重走 Journey；是否升级由主控判断。
- 全量门禁最后在最终 HEAD 上跑一次。

Gate 只判断 current Attempt：`blocked` 保持 active 并记录 gap/next action；`pass` 按 Journey 与 Required Suites 两层核对，并检查 Ticket/依赖、terminal-final review（含到 HEAD 的 PASS `deltaReviews` 链）、Amendment、发布顺序和既有终态条件，必需事实缺失或 unknown 时拒绝；`fail|defer` 如实终结，后续实现进入 patch Attempt。

Completion claim 不能宽于 evidence：只实现 Spec 部分 AC 时只覆盖该子切片；合入但未 Gate 报 `Integrated, gate open`，默认 `gate-before-merge` 下 finalized `pass` 是 merge-ready 前提，pre-gate integration 若无事前记录的 Owner 授权报告为 process violation；evidence 缺失或 stale 报 `implemented, not verified` 或具体 pending gate；相邻 evidence 不能互相替代（lint≠build，unit≠integration，mock 不是真实 browser/provider/E2E）；terminal metadata commit、merge 或 environment 变化后声称前重审 delta；行为代码、合同或影响 behavior 的配置变化使旧 Gate 失效，进入 patch Attempt 重验受影响范围，仅 runtime metadata 变化时复用 provenance 完整的行为 evidence；复用 subagent、Execution Record 或 CI evidence 前对照实际 diff，不只信 success label。

证据待复验时：先 `evidence impact --to HEAD` 分出需重跑与可沿用，重跑受影响项；写 `gate pass` 前先 `gate preflight`，退出码 0 再 pass，别拿 `gate pass` 当探测。`acceptance.yaml` 有 `journeyVariants[]` 时，`gate pass` 前确认变体核对已完成。

流程顺序类拒绝（`gate pass` 的 Journey reach、Required Suite、Ticket/依赖、terminal coverage、活体引用、Amendment、release；`ticket satisfy` 的依赖与证据；派发准入的 Ticket 状态、依赖、DONE 候选、draft Ticket、root-cut plan 轮；`evidence add` 的承接链、首步对象复用、缺 run-setup）可用 `--override "<理由>"` 放行并写入当前 Attempt trail 的 escape 记录（hook 声明行加 `override="<理由>"`，do-review 记 ledger decisions，kickoff 记 overrides）；Owner Summary 会列出 escape。可能写坏或伪造数据的检查不可跳过：terminal Gate comparison commit 必须等于 HEAD、Attempt 已冻结、trail 损坏或冻结、state 无效、artifact 存在性/sha256/trace、evidence revision 祖先、在途重复派发、lease 冲突、kickoff `owner_confirmed`。

terminal Gate 完成 Stage 7：把 Gate verdict、comparison commit、evidence、Durable Delta 与 truth pointer（或 `noDurableDeltaReason`）写入 state `attemptHistory[].gate`，随后冻结 state、checkpoint 与 Execution Record；transport disconnect 后从幂等事实恢复。由本 Skill 根据 canonical facts 判断 Ticket 总数、剩余数、blocker、是否 closed 和需要 Owner 的决定；`package render --view gate` 按需生成 Owner Summary（Journey 走通进度、套件、待确认 Amendment、发布顺序、最终版本），汇报先说产品结果。
