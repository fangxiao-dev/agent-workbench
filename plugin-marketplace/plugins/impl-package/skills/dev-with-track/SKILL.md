---
name: dev-with-track
description: 当批准 implementation plan 正式开始或恢复执行、确定业务重点与候选范围、记录 evidence、处理 findings 或写 Gate 时使用；拥有 Ticket readiness、语义裁决与 State/Evidence/Gate。
---

# Dev With Track

开工只需读 `$dispatcher` 的执行原则（四行）；其余材料按需读：登记 evidence 或核对 claim 时读 `../../references/impl-package-composition-contract.md` §7，恢复或核对 state 时读 `../../references/impl-package-current-state.md` 的“State schema”与“Ticket 与 evidence”节，当前 Attempt 涉及 material seam、browser/provider/native-tool 或真实系统运行验证时读 [`../../references/progressive-system-evidence.md`](../../references/progressive-system-evidence.md)。

本 Skill 按 3.7（Journey 验收）书写；`formatVersion` 不是 3.7 的旧 package 不再支持，旧包冻结、不迁移。

**执行顺序由 `$dev-loop` 驱动**：开工、恢复和每次收到返回后先运行 `dev-loop status`，从它列出的可行动作中选择，到动作所属工具（正式审阅归 `/impl-package:do-review`）登记并执行，再重读状态。本 Skill 提供这些动作所需的业务裁决、Ticket 合同、Evidence 与 Gate 判断；直接调用本 Skill 恢复时同样先回到 `dev-loop status`。合同改动先 `amendment add`、审阅意见先 `triage add`、派活先看 `status` 下一步——这三件只走脚本，并行派发与分层验证的节奏同样遵循 `$dev-loop` 模式二的“只走脚本的动作”与“调度与验证节奏”。

## 业务判断点

`dev-loop status` 给出候选动作；主控选定动作时，本 Skill 回答其中需要判断的部分：

- **依赖与重点**：`implementation` edge 阻止绑定未稳定语义的实现；`acceptance` edge 只阻止正式验收与状态宣称；`release` edge 在 Gate 前复核。Decision/Spec 能唯一裁决时按 implementation defect 处理；来源缺失、含糊或冲突时不独断，先回 `/impl-package:req-align` 或补决定性证据；仍存在多个合理业务结果时请求 Owner，结论前不派 mutation。
- **派发**：交给 `$dispatcher` 时提供业务目标、事实、授权、候选 subject、dependency、acceptance 与禁改范围；主控直接实现时遵守相同 write ownership、自证与独立 delta review。Progress/checkpoint 不授权 dispatch。已绑定包的 Claude 原生 `Agent` / `Task` 在 prompt 首行写 `impl-dispatch: candidate=<id> subject=<ticket:<id>|finding:<id>|attempt> mode=<investigate|implement|fix|verify> [resources=<key,key>]` 声明，PreToolUse 当场准入并自动取得声明的资源租约，PostToolUse 用宿主 agent id 自动写 trail；格式与拒绝处理见 [派发声明](references/runtime-protocol.md#claude-原生派发声明)。
- **消费返回**：核对可归因 diff、evidence、residue、cleanup 与 review 状态；局部 `DONE`、`PASSED` 或 checkpoint PASS 只释放对应候选，不等于 Ticket/package 完成。finding 的等级、disposition、影响范围与期限由本 Skill 判断，结果用 package CLI 写入。

完成标准：每个状态变化有直接 evidence；局部结果没有被误报为 Ticket/package 完成；Gate 只由 current Attempt 的 canonical facts 决定。

## Owner 边界

本 Skill 拥有 Ticket readiness、语义裁决、State、Evidence、Execution Record、Checkpoint 与 Gate；`$dispatcher` 是通用执行协作入口，拥有候选选择、委派合同、资源隔离、receipt、return、delta review 和 idle。provider、executor、model 或 agent profile 由 Owner 或宿主选择。

需要定位业务→执行协作→状态写入时读取 [Control Flow](references/control-flow.md)；恢复、返工、evidence 或 Gate mutation 时读取 [Runtime Protocol](references/runtime-protocol.md)。证据矛盾、部分写入、跨 stage 对账或异常排查时，主 session 直接核对 current state 与相关 artifact；复杂时可用 Dispatcher 委派只读调查。

外部副作用（push、merge、发布、生产/shared mutation、数据迁移、删除）需要独立授权；高风险动作先有 rollback 与可观察结果。

## Restore

首次确认 package anchor 后，宿主（Codex/ZCode/Claude Code）从当前已加载 Skill 解析 plugin root，并调用 `python <plugin-root>/hooks/impl_package_hooks.py activate --package <package>` 绑定当前 session；Codex 与 Claude Code 经 session 环境变量绑定，ZCode 拿不到 session id 时自动落为仓库级 default 绑定；其他宿主跳过。匹配当前 session/package 的 `Impl-Package Resume Capsule v1` 只提供恢复事实，仍复核 package、HEAD 与 initial approval，不把 Capsule 当 acceptance、Gate evidence 或 dispatch credential。

已知 CLI 成功更新后按 delta 更新当前事实；Capsule 缺失或失配、Hook 未信任/禁用、读取 warning、未知外部状态变化或状态更新失败时，按 [Runtime Protocol](references/runtime-protocol.md) 执行完整恢复。下一步由 `dev-loop status` 或 `impl_package_state.py status --json`（同一 next-step 引擎）给出（`trail append` 会自行检查全局 blocking）；偏离建议或表外行动使用 `escape` 记录理由。

显式离开 package 工作时，同一宿主调用同一脚本的 `deactivate`。Restore 只恢复范围与事实，不推进 Gate。

## State、ER 与 Trail

- Ticket 状态、Evidence、Checkpoint 与 Trail 都通过 `impl_package_state.py` 语义 CLI 写入（唯一 writer 与 Task/Ticket 关系见 Composition Contract）；被拒就按错误信息处理，stale 先重读。worker 只返回结构化事实。
- 显式 handoff 先写 checkpoint 再轮换 trail；trail 写错时追加更正。

## Journey 验收

- 每次合入后，按 `$run-acceptance` 的走查手册从 Journey 第 1 步走到当前能到的最远一步；每个 run 先执行 `plan.yaml` 的 `harness.setup` 与 `harness.precheck` 并登记 `run-setup` evidence，使用自己新建的业务对象（方法见 `validation-harness`）。
- 按 current-state 登记 `journey-step` evidence：同一 environment（reach 只按同一 run 计：承接为 null 的步骤可用原 runId 追加补走，受影响的承接链新开 run 从第 1 步走；运行时改动后未受影响步骤 `evidence carry-forward`（多条用 `--select run:<runId> --reason <理由>` 等批量写法一次完成，先 `--dry-run` 看各组的运行时改动文件）；波及夹具、迁移、权限、时钟等前置/全局行为时整条重走），artifact 在 package 内，承接步带 `inputRef`/`outputRef`；UI 出现前的 API 预演登记 `surface: api`，只进 `rehearsalReach`。`actor` 取 `acceptance.yaml` 该步 `role` 原文，`entry` 取 `operationEntry` 原文（不是 `control`）；带 `manualBy` 的 page 证据，artifact 必须是图片（`.png`/`.jpg`/`.jpeg`/`.webp`），可以是包内文件，也可以直接写被 git 忽略的本地路径 `output/qa/<runId>/…`（相对主工作区，文件存在即可），截图不进 git。失败后另起 run 从第 1 步重走（失败步承接为 null 且其后无承接记录时可在原 run 追加重登），局部测试、mock 和套件结果只用来定位原因。
- journey-step 只能登记在当前比较点上：某个 run 之后有运行时提交时，这个 run 整条都登记不进去；所以每次走通后立即登记，后续复测才能按 R1/R2/R3 只补受影响步骤，否则只能在最新 HEAD 整条重走。
- reach 让 Owner 看到产品结果逐步前移；Gate 要的是最终版本上每条 Journey 的一次完整走通。
- page 证据是每步截图加 `manualBy`；只有 `acceptance.yaml` 中 `journeys[].evidence.mode = playwright` 且 `playwrightSteps[]` 点名的步骤才录 trace。命令与格式见项目 QA 入口和 current-state。
- 套件按 Required Suites 的入口与环境运行，结果以 `suite:<id>` 登记；required review 的审阅组收敛后（首组完成还要有新组确认，见 do-review 的 Review group continuation）用 `review_rounds.py export --ledger <ledger> --apply` 整批写入 review 记录（artifact 为 `review-home:<相对路径>`，带 `reviewGroup`/`reviewRound`，不手写字段）；`export --ledger <ledger>` 只预览 `records`；未收敛或仍有未分诊 FAIL 轮时 export 拒绝并给出下一步命令。revision 已合入、入边已释放、负责的套件通过且 required review 完成后 `ticket satisfy`。后续提交让旧记录待复验时重跑受影响的 Journey；只动 package 内文件的提交不使记录失效。
- 实现中确认的合同澄清若改变用户可见结果，先 `package amendment add --affected <contract file>` 登记并告知 Owner，再继续不依赖它的工作；只写进 ER 而不登记，Gate 就看不到这条修订。`add` 会记录受影响合同文件当时的 blob，之后再改该文件，旧条目的 `confirm` 会以 `no longer matches affected file contents` 拒绝；此时再 `add` 一条覆盖当前内容的新条目，用 `amendment supersede --id <旧> --by <新>` 取代旧条目（已不适用的条目用 `amendment withdraw --id <id> --reason <原因>` 撤回），只确认新条目，旧条目不再挡 `gate pass`。改合同时不要动 `acceptance.yaml` 的 `suites[].environment`，已登记的 suite evidence 会因 environment 不逐字一致而被拒。Amendment 待确认或漏登只阻止最终 `gate pass`，`gate blocked` 记录缺口与 next action，不停工。Gate pass 后发现的纯文字更正（不改步骤入口、Suites、Rule 绑定）用 `amendment add --post-gate` 登记并 `confirm`，不重开 Gate。

## Review、Findings 与人工验收

`/impl-package:do-review` 拥有 initial、topic、finding-closure、terminal-final topology、comparison point、coverage 与 closure；本 Skill 判断 formal review requirement 并消费报告。

以下任一 material risk 命中时，当前 Ticket 需要独立 formal review：

- shared seam：改变多个执行方共同依赖的接口、协议、模块或集成边界；
- 安全：改变身份、信任边界或敏感数据暴露；
- 数据完整性：可能造成已写数据丢失、重复、错配、越界或不可恢复；
- 并发：改变多个执行路径读写同一可变状态的顺序；
- migration：改变既有数据的 schema 或语义；
- 权限：改变谁能执行动作、读取数据或触发外部副作用；
- 不可逆外部副作用：效果不能靠重跑或回滚撤销。

Plan/policy 或 Ticket Coverage 的 Required review 明确要求时同样产生 formal review requirement。required review 完成前保持 `PENDING_REVIEW`；具体派发和 reviewer lifecycle 归 Dispatcher，formal topology 与 finding closure 归 do-review。

消费 return 时按原因分流：已知未实现范围继续实施；验收证据缺口保持 `acceptance pending`，不阻塞无关实现；真正实现缺陷按影响安排 `fix`。`INCOMPLETE` 只表达局部未完成，formal review requirement 仍按实际 material risk 判断，不因单一 return 自动改成完整 topology。

已确认 finding 可立即修、随相关下一步修或隔离并行修，由 Dispatcher 根据影响、资源和整合成本安排。延后不能放行依赖该缺陷的实现或验收。修复方向已失去可信边界、同一机制再次出现或影响跨多个 writer/入口/shared authority 时，先按 `/diagnosing-bugs` 定位；finding closure 仍归 do-review。

terminal pass 要求 `review.terminal_summary` 支撑的 terminal-final coverage 明确完整（unknown 时拒绝），且阻断 findings 已闭合；启动条件与结果复用遵循 do-review。terminal-final 返回 FAIL/INCOMPLETE 后的下一步是 `fix` 加 `finding-closure`（一名 reviewer 只核对点名 findings），不是再起一轮 terminal-final；accepted findings 全部闭合、没有在途 fix、HEAD 不再变化时才在最终 HEAD 再起一次 terminal-final，B/C/Safety 按 admission 复用旧 PASS。Planned Verification 有须 Owner 本人验的项时，用 `$run-acceptance` 的走查记录模板登记通过标准与待 Owner 步骤。

## Verify and Gate

**【重要】收口顺序**（终审闭合前不要跑全量门禁）：实现与修复全部合入 → terminal-final（A/C，按条件追加 Safety/Track B）→ `fix` 加 `finding-closure` 直到 accepted findings 闭合 → 冻结 HEAD → 在冻结 HEAD 上取最终 Journey 走通与 Required Suites 证据（未受影响步骤按影响范围沿用）→ `gate pass`。最终证据不早于 terminal-final 闭合，否则修复会让证据失效；冻结后只允许非运行时提交（证据、文档、state）。此前的走查只作 rehearsal 与问题发现。

Gate 只判断 current Attempt：`blocked` 保持 active 并记录 gap/next action；`pass` 按 Journey 与 Required Suites 两层核对，并检查 Ticket/依赖、terminal-final review、Amendment、发布顺序和既有终态条件，必需事实缺失或 unknown 时拒绝；`fail|defer` 如实终结，后续实现进入 patch Attempt。

Completion claim 不能宽于 evidence；准备写 terminal pass 或声称 complete/closed/fixed/merge-ready/release-ready 时，逐条核对 claim 与 evidence：

- 只实现 Spec 部分 AC 时，claim 只覆盖该子切片，除非 Decision/Spec/Plan 已收窄或拆分 Attempt。
- 已合入但无 terminal Gate 的真实状态是 `Integrated, gate open`；默认 `gate-before-merge` 下，current Attempt 的 finalized `pass` 是 merge-ready 前提，pre-gate integration 若无 integration 前记录的 Owner 授权，报告为 process violation。
- evidence 缺失或 stale 时报告 `implemented, not verified` 或具体 pending gate，实现本身不因此被否定。
- 相邻 evidence 不能替代：lint≠build，unit≠integration，mock 不是真实 browser/provider/E2E，套件通过不是 Journey 走通。
- terminal metadata commit、merge 或 environment 变化后，声称前重审 delta。
- 行为代码、合同或影响 behavior 的配置变化使旧 Gate 失效，进入 patch Attempt 重验受影响范围；仅 runtime metadata 变化时复用 provenance 完整的行为 evidence。
- 复用 subagent、Execution Record 或 CI evidence 前对照实际 diff，不只信 success label。

收尾顺序：后续提交使证据待复验时，先 `evidence impact --to HEAD` 分出需重跑与可沿用，重跑受影响的、直接执行它给出的 `carry-forward` 批量命令；写 `gate pass` 前先 `gate preflight`，一次看清全部缺口及修复命令，退出码 0 再 pass，别拿 `gate pass` 当探测。

`gate pass` 前先确认机械前置条件，否则会被逐条拒绝：
- `review.terminal_summary` 的 `comparisonHead` 是当前 HEAD 的完整 SHA，`safetyApplicable` 与 `architectureApplicable` 都必须显式给出布尔值；Track A 的 `reviewedHead` 必须是当前 HEAD，不能复用；B、C 和 Safety（适用时）可以凭 reuseEvidence 复用；例外：该 commit 到 HEAD 只改了本包目录、`docs/`、`.agents/`、`.claude/` 或 `.md`（可用环境变量 `IMPL_PACKAGE_NON_RUNTIME_PREFIXES=ops/,x/` 追加前缀）时各轨视为有效，只提交文档不必重审；`gate pass --commit` 成功后只把本包目录提交为一个无署名 commit；
- 登记证据本身会推进 HEAD，所以收口按这个顺序一气做完：登记全部证据并提交 → 在新 HEAD 上写 `review.terminal_summary`（`comparisonHead` 取这个 HEAD）→ 立即 `gate preflight` → `gate pass`；中间不再插入其他提交；
- ledger 是在另一个 worktree 打开的时候，`review_rounds.py export --apply` 带 `--package <当前包目录>`，否则证据会写进 ledger 头记录的那个 worktree；
- 仓库存在 `docs/implementations/retired.json`（至少 `{"packages": []}`）；
- `ticket satisfy` 需带 `--expect <当前状态>`；`--revision` 默认 HEAD。

`acceptance.yaml` 有 `journeyVariants[]` 时，`gate pass` 前确认 `run-acceptance` 收口的变体核对已完成（runtime 不检查）。

terminal Gate 完成 Stage 7：把 Gate verdict、comparison commit、evidence、Durable Delta 与 truth pointer（或 `noDurableDeltaReason`）写入 state `attemptHistory[].gate`；随后冻结 state、checkpoint 与 Execution Record。transport disconnect 后从幂等事实恢复。

先由本 Skill 根据 canonical facts 判断 Ticket 总数、剩余数、blocker、是否 closed 和需要 Owner 的决定；`package render --view gate` 按需生成 Owner Summary（Journey 走通进度、套件、待确认 Amendment、发布顺序、最终版本），汇报先说产品结果。
