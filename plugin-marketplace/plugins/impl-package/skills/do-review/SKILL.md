---
name: do-review
description: 编排独立 leaf reviewer agent，用于 PR/code review、终审（final review / terminal-final）、多轮审阅（N 轮 review、loop/until-converged review）、审阅结果回来后要派修复或判断收敛、自定义 reviewer 选择与 closure verification；先固定不可变的已提交 revision 或隔离的 working-tree snapshot，再为每个 phase 解析 review strategy。
allowed-tools:
  - Read
  - Grep
  - Glob
  - Bash
---

# Do Review

`do-review` 是唯一 orchestrator：固定一个 immutable ReviewRun，解析 topology/capacity，派发独立 leaf，拥有 canonical ledger，验证并分类候选，控制收敛并 fail-closed 报告；main session 不是另一名 reviewer。`dev-with-track` 判断 Impl-Package 的 formal review requirement；本 Skill 负责 requirement 成立后的 topology、coverage 与 closure，普通代码 return 的 delta review 由 Dispatcher 安排。

每个本轮需要运行的 track 恰好派发一次对应的独立 leaf，映射见 [reviewer-registry.json](references/reviewer-registry.json)；leaf 定义拥有 skill 和 leaf brief，parent 传 common ReviewRun 与 phase addendum，派发经 native subagents。leaf 不得调用 `do-review`、再派 agent/subagent、重算 topology/capacity、查看同轮其它 track 输出、分类跨 track 结果或决定总 verdict；review skill 的 primary intent 不是排他能力边界，证据充分的跨域候选回 parent 归因分类。

带到达路径的 claim，reviewer 必须检查证据是否真的走过该路径：连上真实依赖并经过 composition root；只审单层文件不能替代路径证据。

## Gate 0（判断）

1. ReviewRun 优先用已有 commit 固定比较 SHA。审阅未提交改动时不要求先提交：钉住纳入本次 review unit 的确切文件清单与内容哈希，其余 dirty 文件明确记为 out of scope，终审采信前复核这些文件未漂移。合同源始终从固定 `HEAD` 读取。
2. 每个本轮需要运行的 track 恰好派发一次匹配的独立 leaf invocation；terminal-final 中满足复用条件的 B/C/Safety 消费旧 PASS，不重复派发。逐 track 固定派发，才能避免 required coverage 被重复派发或静默漏掉。
3. leaf 或其执行 worker 不可用/未授权时，在创建 ReviewRun 前停止并询问“停止，或授权精确命名的 degraded 单 session 列表”，绝不自行降级。否则缺失的独立证据会被误报为完整 review。
4. scope、phase、topology 固定前不预留 capacity。capacity 不能反过来决定应审哪些 track。
5. 调用方指定模型或 subagent 类型时，用 `review_rounds.py open --track "Track A=<subagent_type>"` 的映射落地：只替换该 track 的 leaf，topology、brief、ledger、轮次状态、等待和 canonical 流程原样执行，不另起流程；这不算 degraded。每个 required track 恰好一个 leaf，不得把两条轨合并给同一个 leaf。

## 判断启发式（保留）

- **Safety admission**：diff 触及 auth/session/credential、authorization/permission/tenant isolation、data integrity/durable write/reconciliation/money/order/customer state、concurrency/transaction/idempotency/locking/retry、schema migration/backfill/rollback 或 payment/webhook/job/remote storage/third-party mutation 等 external side effect 时适用；`package.yaml` 的 `assessment.riskSignals` 中 `permission-tenant-privacy`、`idempotency-data-integrity`、`concurrency-timing-retry-recovery`、`external-side-effect`、`migration-compatibility` 是这些边界的结构化触发登记（前两项同时要求包级 safety 套件）。关键词与 riskSignals 只是线索，必须记录匹配边界与 diff/contract 事实；validate 只检查 Ticket `coverage.requiredReview` 的形状，不替代本判断。Safety 适用却未列入显式 `terminal-final` → coverage `INCOMPLETE`，不能支持 terminal PASS。
- **Track B admission**：diff 或合同触及页面或路由、对外 API/DTO、持久化模型或 schema、跨模块接缝或公开读模型、编排层或新增模块与依赖、跨入口的共享组件时适用；比 Safety 更敏感，拿不准时按适用处理；`package.yaml` 的 `assessment.surfaces` 非空必然适用（contract-design 四类 surface 即这些合同面）；关键词只是线索，必须记录匹配表面与 diff/contract 事实。`initial` 与 `terminal-final` 同用本规则；终审时 parent 必须在 ledger 和 `terminal_summary` 中明确记录 Track B 是否适用及依据，适用却未列入时 coverage 为 `INCOMPLETE`，不能支持 terminal PASS。
- **Aggregate fail-closed**：无 required track → `INCOMPLETE`；任一 required `FAIL` → Overall `FAIL`；否则任一 required `UNCERTAIN` → Overall `UNCERTAIN`；否则任一 required track 不是 `PASS`（含缺 verdict）→ `INCOMPLETE`；只有每个 required track 都 PASS 才 PASS。terminal Safety / Track B 遗漏沿用各自 admission 规则。
- **Finding acceptance/dedup/classification**：leaf 输出先是 candidate evidence，parent 写入唯一 canonical ledger 后才采信；按 broken invariant/observable failure 去重，不按 path/reviewer。blocker 是业务数据、money、inventory、order、customer state、安全或 runtime-visible product data 风险；follow-up 真实但不阻断；backlog 是非紧急清理。证据不足只能 disputed/downgraded/out-of-scope/`UNCERTAIN`，不能变成 verified blocker。
- **Track C 合同缺口**：coverage 的“合同缺口（待裁决）”非空时，由父级转 Owner 或走 Spec 修订，不进入 finding closure。
- **Track C source recheck**：finding 被接受并归类为 Spec fidelity 后，移交 implementation 前做一次 fresh independent reviewer source recheck，范围限 accepted finding、fixed-head 的 immutable `decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、`contract-design.yaml`（`disposition = detailed` 时）和直接引用的 Ticket/cross-module authority；结果只记录一次，不能再派第二次。记录为 sources uniquely decide、require contract revision 或 leave an owner decision；source recheck 不可用或 incomplete 阻断 handoff，不能跳过；`disposition = not-required` 时没有 `contract-design.yaml` 本身不是 gap。
- **Loop convergence**：口径只有一个，见 [review-topology.md](references/review-topology.md) 的 Review group continuation：组状态与问题状态的转移表由 `review_rounds.py status --group` 给出，每一步都是一条命令。收敛 = 一个全新审阅组完成且自己没提出设计类问题，否则新组接手这些问题，再换下一组确认；同组代码轮最多 5 轮是兜底，不设跨组总轮数上限。只有用户可见行为与数据安全算阻断，parent 采信 finding 前先用资深工程负责人的视角过滤；同类问题第二次出现先做源头裁剪。严重度与设计类/控制类归类由 parent 在 evidence verification、dedup、classification 后判断，控制类由 parent 直接修，不再开轮。只看对本 ReviewRun 的 phase 与 change unit 有价值的 finding；backlog 和属于其他阶段的候选只记录、转交。
- **Closure ≠ terminal**：`finding-closure` 只核对命名 findings，不能替代 `terminal-final`；`terminal-final` 在已知仍会改变实现或合同的事项闭合后启动，必须固定最终 implementation `HEAD`，按终审 admission 规则处理候选轨。沿用已 PASS 的轨不等于用 closure 顶替终审：closure 只核对点名 findings；沿用 PASS 的依据是该轨输入未变、结论继续成立。两者依据不同，不可互相替代。

跨票专题审阅由主控判断：所有 Ticket 票级审阅后、包级 `terminal-final` 前，票间接缝或共同主题需要审阅时可选开启，不增加 Gate。例如同一业务事实在多条写路径上改状态、多个写入口争同一锁、一张票的输出是另一张票的输入且口径可能不同。每个专题用 `create --topic "<主题>" --ticket T01 --ticket T02` 建 ledger；全范围轮使用 `topic`，缺省 Track A，可选 Track C 和 Safety。专题组 complete 即 converged，无需新确认组；plan 和 finding-closure 不变。详见 [review-topology.md](references/review-topology.md)。

## 1. Create One Immutable ReviewRun

1. 确定完整 change unit 与可靠 base/head refs；审查 supplied PR/package/branch range 的全部可达 package commits，不只看 `HEAD^`。完整 change unit 是后续 coverage 的边界，避免只凭最近一个父提交漏掉可达变更。
2. 按 tracker references → user paths → matching `docs/`、`specs/`、`.scratch/` → Impl-Package Decision/Spec/Plan/DAG 的顺序发现 Spec evidence，并记录搜索及空结果；无可用 evidence 时合理则询问，继续时记录 gap 且保留默认 Track C。记录空结果是为了让缺失合同成为可见 gap，而不是被静默当成没有约束。

3. 用 `scripts/review_ledger.py create` 原子创建 ledger 与 fixed scope，并为每个 path contract 重复 `--source`；Impl-Package target 传 `--package <package> --ticket <Ticket>`（ledger 名由票号生成），ledger 落在包外可推算目录（`IMPL_PACKAGE_REVIEW_HOME` 优先，否则按平台默认），返回 `ledgerPath`（绝对）与 `ledgerRef`（`review-home:<相对>`），ledger 头记录所属包与 Tickets，并给出首条 `next` 命令；后续 `review_rounds.py` 只传 `--ledger`，从 ledger 头推出包与 Tickets。leaf 的报告路径放在 ledger 同目录，避免落到宿主不允许写入的目录。CLI 负责解析 commits、拒绝空三点 diff、在写入前读取 resolved head 的 UTF-8 Git blob；working-tree 模式在临时 Git 仓库固定内容并复核源内容未在采集期间变化。把返回的 ledger path、resolved SHAs、`diff_range` 和每个 `contract_sources` 的 path/object ID/SHA-256 当作 canonical ReviewRun；失败停在 reviewer selection 前，名称冲突用新 timestamp 重试。原子创建和 fixed scope 让后续 leaf 共享同一个不可变审查对象。

4. Contract source 是 immutable revision evidence：reviewer 只能用 `git show <resolved-head>:<path>` 读取，不能从 working tree 读，也不能做第二次 hash/capture；tracker-only 内容留在 discovery record，不伪造 repository path。这样 reviewer 不会把可移动工作树或重复 capture 当成同一份合同证据。
5. 按 [subagent-briefs.md](references/subagent-briefs.md) 准备 common context：target、mode/round/cap、phase、resolved SHAs/range、included commits、constraints、standards、contract sources、Spec discovery/gap、Safety decision、Track B decision、user policy、prior canonical ledger、assigned track/name/path；每个 leaf 收同一个 ReviewRun，Impl-Package target 的 lifecycle/Gate 仍由 `/impl-package:dev-with-track` 拥有。共同上下文保证各 track 在同一比较点上工作，而不让 leaf 重新裁决 lifecycle/Gate。

## 2. Resolve Mode, Phase, Topology And Capacity

1. 选择 `N rounds`（默认一轮）、`Loop`（不设跨组总轮数上限；每组代码轮最多 5，连续 3 个新组仍未收敛时 `open` 告警）或只针对命名 findings 的 `Closure verification`，再读 [review-topology.md](references/review-topology.md) 处理 Safety admission、Track B admission、`initial`/`topic`/`finding-closure`/`terminal-final`、final-HEAD 和 Loop lifecycle。先确定 phase 和 lifecycle，避免把 closure 当成 terminal 或把 Loop 的规则临时改写。
2. 无显式 reviewer 时，`initial` 从 registry `default_tracks`（Track A/C）起步，按 Safety admission 条件追加 `safety-review`，按 Track B admission 条件加入 Track B（两条件均由 parent 判断，脚本不强制）；Impl-Package 的 Ticket 级 `initial` 例外：主审按复杂度二选一——触及权限、并发、公开接口或跨前后端用 Track A，照既有结构实现或改动小用一个 independent `reviewer`；Ticket Coverage 的 Required review 或 Safety admission 命中时加 Safety，需要核对合同、文案或 Journey 控件时加 Track C，并在 ReviewRun 记录选择理由；`terminal-final` 无显式 reviewer 时始终从 registry `terminal_tracks`（Track A/C）起步——不受本次 ReviewRun 中 `initial` 或任何更早阶段实际选中子集的影响——按 Safety admission 条件追加 Safety，按 Track B admission 条件加入 Track B；`finding-closure` 只用一个 independent `reviewer`，不按 registry 拆 track，也不另起 Safety leaf，reviewer 只检查 named findings 内的 safety implications；复用遵循 `$dispatcher` 的 reviewer lifecycle。显式 closure selection 仍必须解析成恰好一个 leaf，其它 phase 按声明顺序运行并顺序编号 label。这样 closure scope 不会被扩成一次新的全量发现。
3. reviewer 的 worker 选择独立于 topology，由 worker skill 负责 model/effort defaults，其它 phase 使用当前 host 对 caller target class 的 defaults（受显式约束）。worker 选择不应反向改变 required topology。

4. 通过 [reviewer-registry.json](references/reviewer-registry.json) 与 matching leaf-agent map 解析 track，并在 dispatch 前用 `verify-reviewer-skills.py` 校验 canonical skill path；ambiguous、unreadable、escaping 或 frontmatter mismatch 一律拒绝。主 session 不加载 selected track skill，由 leaf agent 的 `skills` 字段加载；仅为本轮需要运行的 leaf 预留 slot，能并发则并发，显式 reviewer selection 按声明的完整列表运行，capacity 不能删除 reviewer。路径校验失败或 capacity 不足时不能用近似 leaf 填空。

## 3. Dispatch Independent Rounds

0. `review_ledger.py create --package P --base B --head H --source S --ticket T01` 之后（终审 ledger 另加 `--terminal`，全范围轮缺省 `terminal-final`），每一步都照上一条命令（或 `review_rounds.py status`）输出里的 `next` 执行（closure、新组确认也由 `next` 给出），需要判断时才用 `alternatives`；不要另拼序列。偏离两者时照常可执行，在 `open`、`triage` 或 `export --apply` 上加 `--reason <原因>`（CLI 自动记入 ledger 的 `decisions`）。

`open` 的 group/phase/succeeds/track 都按状态缺省：首轮 `g1` + `initial` + Track A/C，plan 阶段 Track C，closure 阶段单个 Closure，终审 ledger 全范围轮缺省 Track A/C，新组自动 `--succeeds` 链尾组。`record` 从报告四行头读 verdict/track/head，最后一轨返回时自动关轮；`close` 仅保留为幂等别名。`next` 是唯一主命令，`alternatives` 列出主控按报告判断时可选的其他合法命令（例如 `triage done --reason` 放弃候选、`triage reopen`、同 phase 重跑）。错误写 `<状态>: <原因>` 与 `改正：<命令>`。所有命令输出都带 `state`/`next`/`alternatives`。轮次关闭前不得派修复、不得报告本轮结论。组未收敛时 `export` 拒绝；收敛后 `export --ledger L --apply` 经现有 `evidence add` 整批写入 `supporting` 记录（`reviewGroup`/`reviewRound`/revision 相同即幂等），`export --ledger L` 只预览 `records`；当前包目录与 ledger 头 `Package` 不同（如换了 worktree）时加 `--package <当前包目录>`，写入目标以它为准。组名在一个审阅目录内只归属一个 ledger：重名 `open` 会拒绝，续审回原 ledger，换新组用本 ledger 的 `next`（`--succeeds` 只接受本 ledger 的组）。

1. 先读 [subagent-briefs.md](references/subagent-briefs.md)：common block 每轮使用，closure brief 只给 Closure verification，anti-duplicate addendum 只在 round 1 后使用。派发 matching leaf，不让 generic subagent 自己拼 track brief（调用方指定了 subagent 类型时，parent 按 subagent-briefs.md 的 Caller-Assigned Leaf 补全 skill 路径和 leaf 合同）；传入 verified reviewer `SKILL.md` path、canonical ledger path 和 leaf 独占的 report artifact path。brief 由 parent 固定，避免 generic worker 临场改变 track 合同。

2. Round 1 不传 prior findings；后续只传 parent 已验证的上一轮 canonical context，不传 raw reviewer output。第 2 轮起续用同一审阅组的 leaf 会话，每轮写明“重新分析”或“只核实关闭”，组内问题全部核实关闭（或降级）且最近一轮没有新的设计类问题后，换全新一组做一轮全量审阅（同组代码轮最多 5 轮为兜底），规则见 [review-topology.md](references/review-topology.md) 的 Review group continuation，普通审阅与终审都适用。按已解析 topology 与 matching leaf 执行本轮审查，逐项返回 PASS/FAIL/UNCERTAIN；canonical context 保持轮次之间的证据边界。
3. timeout、cancellation、`PARTIAL` 或缺 evidence 都是 incomplete，不是 PASS。等待本轮登记的全部 track（核实轮只登记所需的轨，其余轨沿用上轮 PASS）；缺失或 incomplete 会阻断，除非用户授权了该精确 degraded topology。否则“没有返回”会被错误收敛为通过。

leaf 只返回文本而未写报告文件时，parent 用 `review_rounds.py record --ledger L --report <路径> --stdin` 落盘 leaf 的完整报告原文。

## 4. Canonicalize The Round

1. 所有 leaf 返回后按 [output-templates.md](references/output-templates.md) 校验 ledger fields、evidence、dedup key、finding classification、convergence 和 atomic update；leaf 输出在 parent 写入唯一 canonical ledger 前只是 candidate，不建 per-round ledgers。Impl-Package 的 ledger 和报告在包外审阅目录；登记到 state/trail 的包外 artifact 写成 `review-home:<相对审阅根的路径>`，不存绝对路径。四行头由 `record --report` 当场校验；Gate 对 `review-home:` 只做语法校验（相对、无 `..`），不要求文件存在。先 canonicalize 再采信，才能防止 candidate evidence 绕过 parent 的验证与去重。
2. 用 Codex 并行跑 Track A/C/D（Track B 按 admission 适用时用 `--tracks A,B,C,D` 选入，`## Track B` 段给 verified `architecture` skill path 并按独立 leaf 合同走 `review` 的 terminal checkpoint）终审时可用 `python <plugin-root>/scripts/review/codex_round.py --package <package> --run <id> --base <commit> --prompt-file <f> (--new | --sessions A,C,D) --model <m> --effort <e>`：`<f>` 开头写公共部分，之后每轨一段、段标记为独占一行的 `## Track A` / `## Track C` / `## Track D`（选入 Track B 时加 `## Track B`）；脚本只把公共部分和对应轨段落发给该会话，所选轨缺段或完全没有段标记会在启动前报错。它校验报告四行头、把报告写入当前 Attempt 的包外审阅目录，并输出可直接 `trail append` 的 `review.terminal_summary` fact（artifact 为 `review-home:<相对路径>`）；每轨 codex 原始输出另存为 `<run>-track-<x>.raw.md`，`--new` 模式还会打印 `sessions: A=<id>,C=<id>,...` 并写入 `<run>-sessions.json`，可直接作为下一轮 `--sessions`。
3. Track C 的 source recheck 属于当前 ReviewRun 的 post-classification check，不创建新 phase/lifecycle；其它 accepted finding 和 unaccepted candidate 不触发它。将 recheck 限在已接受的 Spec fidelity finding，避免重复派发或把未采信候选升级成 handoff 阻断。

4. Loop 在分类后按 topology 的 review group 转移表推进（`status --group`）；`finding-closure` 不能冒充 `terminal-final`，terminal result 必须在最终 implementation `HEAD` 以完整适用 topology 复核。只有完成分类与最终 HEAD 复核，收敛或 terminal PASS 才有完整证据。terminal_summary 的 Track A 不能 `reused`，必须在最终 HEAD 重审（`export` 对终审 ledger 会提示，不要等 Gate 预检才发现）。事后补登多张票时，组名在审阅目录内全局唯一，每张票用不同组名（如 `<package>-0N-g1`）。terminal-final 落盘 output-templates 中的 `review.terminal_summary`，运行时核对 required 结果；包外报告不由运行时读取正文核对同一 ReviewRun，四行头在 `record --report` 时当场校验，运行时/Gate 对 `review-home:` 只做语法校验，不要求文件存在。

## 5. Report

1. 读 `output-templates.md` 并使用最小匹配报告：先给 review phase、Safety applicability/coverage、Track B applicability/coverage、每个 selected track verdict（terminal-final 中复用旧 PASS 的 track 写明复用的 PASS `HEAD` 与 admission delta）、material findings、stop reason 和 next action；ledger path 默认内部。先报告 coverage 与 stop reason，读者才能区分没有 finding、没有证据和没有运行 required track。
2. 任何 required `FAIL` 都 fail，随后 required `UNCERTAIN` 为 uncertain，其余只有所有 required track PASS 才 pass；无 required track、required 缺 verdict 或适用的 Safety / Track B 未列入显式 terminal-final 都不能报告 PASS。fail-closed 把缺失或不确定证据留在可见状态，不会被压成绿色结论。

## Guardrails

leaf 写入指定的审阅报告；业务 code、issue、源仓库 Git state、data 与 external system 保持原样。不得把 Closure 扩成无关问题搜寻，也不得隐藏 unavailable/incomplete topology；不得创建、请求或推断 owner approval。GO attempt 将 findings 返回 `/impl-package:dev-with-track`，直接调用停在 review checkpoint；只有 reviewer skill 定义变化时才调整 reviewer responsibility/topology。
