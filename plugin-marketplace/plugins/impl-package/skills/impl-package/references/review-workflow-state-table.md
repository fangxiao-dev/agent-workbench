# 正式审阅工作流：状态表（实现规格 v3）

本文规定 `review_rounds.py` 的 `next`、导出门槛和看板颜色。**原则：沿用 main 的组状态与收敛语义（review-topology.md），本规格只做三件事——把既有语义映射成唯一的下一步命令、堵住已发现的漏洞、删掉兼容负担。** 不新增 Gate 规则、不新增必填参数。

小工具，可大胆重构：只保留包外审阅目录这一种 ledger，删除 Temp ledger、旧包内 ledger 兼容分支与 `record --verdict/--track` 特例。

## 1. 对象（与 main 相同，仅列差异）

- 终审 ledger 用 `review_ledger.py create --terminal` 建立，头部多一行 `- Terminal: `true``；其全范围轮（首轮、新组确认、封顶接替）缺省 `terminal-final`，closure 与 plan 不变；`terminal-final` 缺省轨道为 Track A/C，Track B 与 Safety 同为条件轨（触发比 Safety 更敏感），`initial` 与 `terminal-final` 同用 Track B admission 判断，终审须在 ledger 与 `terminal_summary` 显式记录 Track B 是否适用及依据。状态表模板里的 `{full_phase}` 即这个缺省（普通 ledger 为 `initial`）。
- 专题 ledger 用 `create --topic "<主题>" --ticket T01 --ticket T02` 建立，头部记录 `Topic`，全范围轮使用 `topic`；专题组 complete 即 converged，无需新确认组。plan、closure、分诊、封顶与导出门槛不变。
- 组归开出它首轮的 ledger。局面推导、链尾组、`--succeeds` 缺省、缺省组和导出门槛只沿本 ledger 拥有的组链（本 ledger 的组及其 `succeeds` 前序组）；组、finding 与 `--succeeds` 都只能操作本 ledger 的组。同目录其他 ledger 只用于组名唯一性（新组号全目录递增）。
- ledger 头固定 `Package`、`Tickets`、base、head。`--ticket` 单票时可由调用上下文给出，必填（证据归属需要）。
- 组名在审阅目录内唯一，缺省自动 `g1, g2…`；新组 `succeeds` 链尾组。
- 轮：`plan / initial / topic / finding-closure / terminal-final`，轨道每轮由 `open` 决定（见 §4），不在 ledger 固定。
- finding 状态、reopen root-cut、5 轮上限、control 自验、downgrade：全部 main 语义。

## 2. 组状态（main 的状态 + 一处漏洞修补）

沿用 main `group_status`：`plan-open / plan-pass / code-open / code-closed / converged`，以及 `complete`、`capReached`。

专题组 complete 即 converged；普通组与终审组沿用原有 complete/converged 语义。 唯一新增的是**导出门槛**（直接导出正式证据是本分支新加的能力）：main 的 `converged`，且 `succeeds` 链上所有组的每个已关闭非 PASS 代码全范围轮都留有主控的分诊记录——登记过 finding，或用 `triage done --reason` 写明候选不成立，或同组之后同 phase 的全范围轮 PASS（证据不足已靠重跑补上）。主控判断候选都不成立时不必编造 finding，也不必重跑，写一条原因即可。目的只是不让“FAIL 而无人处理”被静默导出。

“最新代码轮”一律指最新的 `initial / topic / finding-closure / terminal-final` 轮，plan 轮不参与代码完成判定。

## 3. 下一步（由状态 + finding 状态唯一推出）

输出：`{"state", "group", "next", "alternatives"}`。`next` 是唯一主命令；`alternatives` 列出主控按报告判断时可选的其他合法命令（不需要时为空）。占位只有调用者独有值：`<报告>`、`<summary>`、`<P0|P1|P2>`、`<修复提交>`、`<id>`。

表中为简写：实际输出的每条命令都带解释器、脚本绝对路径和 `--ledger L`，id、组名、轨道等可推出的值全部填实。

按顺序第一条成立即取：

<!-- BEGIN:REVIEW_WORKFLOW_STATE_TABLE -->
| # | 局面 | 判定条件 | next 模板 | alternatives 模板 | 可能的出边 | 图列 |
|---:|---|---|---|---|---|---|
| 1 | `no-group`（无组） | `_no_group`：没有审阅轮次 | `open --phase {full_phase} {rerun_tracks}` | `open --phase {full_phase} {variant_tracks}`；`open --phase plan --track "Track C"` | `no-group → round-open` open（普通或终审 A/C；专题 A；或 plan）（cross） | main |
| 2 | `round-open`（轮次进行中） | `_round_is_open`：存在未关闭轮 | `record --report <报告>` | — | `round-open → round-open` record（还有轨未回）（loop）；`round-open → needs-triage` 最后一轨 record，非 PASS（cross）；`round-open → needs-verify` closure 轮关闭（direct）；`round-open → complete` 普通或终审全范围轮 PASS，无未决 finding（outer-right）；`round-open → fixing` record（接替组仍有未决 finding）（inner-right）；`round-open → converged` 最后一轨 record（专题完成，或接替完成组且未提出 design finding）（outer-right）；`round-open → plan-pass` plan 轮 PASS（direct） | main |
| 3 | `needs-triage`（待分诊） | `_needs_triage`：有未分诊的非 PASS 全范围轮，或导出链上有阻塞轮 | 导出链阻塞且有候选：`triage add --group {blocked_group} --round {round} --candidate {candidate} --severity <P0|P1|P2> --class <design|control>`；导出链阻塞且无候选：`triage add --group {blocked_group} --round {round} --summary <summary> --severity <P?> --class <design|control>`；本组有候选：`triage add --group {tail} --round {round} --candidate {candidate} --severity <P0|P1|P2> --class <design|control>`；本组无待登记候选：`triage add --group {tail} --round {round} --summary <summary> --severity <P?> --class <design|control>` | 导出链阻塞：`triage done --group {blocked_group} --round {round} --reason <原因>`；非导出链阻塞时，本组候选不成立：`triage done --group {tail} --round {round} --reason <原因>`；非导出链阻塞且证据不足时同 phase 重跑：`open --group {tail} --phase {phase} {rerun_tracks}`；同上且该阶段声明了可选附加轨（终审：Safety / Track B；专题：Track C / Safety）：`open --group {tail} --phase {phase} {variant_tracks}` | `needs-triage → fixing` triage add（impl-drift）（direct）；`needs-triage → plan-fixing` triage add（plan-gap）（cross）；`needs-triage → complete` triage done（候选不成立，普通审阅）（left-gap）；`needs-triage → converged` triage done（候选不成立，专题审阅）（outer-right）；`needs-triage → round-open` 证据不足，同 phase 重跑（return-left） | main |
| 4 | `needs-verify`（待核实） | `_needs_verify`：fixed 的 impl-drift finding 有后续已关闭轮 | 结论 PASS：`triage verify --id {finding}`；结论 FAIL/UNCERTAIN：`triage reopen --id {finding}`；第二次 reopen：`triage reopen --id {finding} --root-cut <shrink|keep> --root-cut-reason <说明或合同依据>`；缺逐条结论：`null` | `triage verify --id {finding}`；`triage reopen --id {finding}`；`open --phase finding-closure --track "Closure"` | `needs-verify → complete` verify（该条 PASS，且无其他未决）（direct）；`needs-verify → converged` verify（专题或接替组最后一条，且无其他未决）（outer-right）；`needs-verify → fixing` reopen（该条 FAIL/UNCERTAIN）（return）；`needs-verify → capped` reopen / verify 后已达 5 个代码轮（cross） | main |
| 5 | `plan-fixing`（方案修订中） | `_has_open_plan_gap`：存在 open 的 plan-gap | `triage fixed --id {finding} --commit <修复提交>` | `triage downgrade --id {finding} --reason <原因>` | `plan-fixing → plan-recheck` triage fixed --commit（direct）；`plan-fixing → plan-pass` triage downgrade（plan-gap 全部降级）（return-left） | plan |
| 6 | `plan-recheck`（待方案复审） | `_needs_plan_recheck`：plan-gap 已 fixed，或 plan 尚未通过且没有代码轮（该组 plan-gap 全部 downgraded 视同通过，不进本行） | `open --group {tail} --phase plan --track "Track C"` | — | `plan-recheck → round-open` open --phase plan（return-left） | plan |
| 7 | `capped`（封顶） | `_is_capped`：code-closed 且代码轮达到 5 轮、仍未完成 | `open --group {fresh_group} --phase {full_phase} {rerun_tracks} --succeeds {tail}` | `open --group {fresh_group} --phase {full_phase} {variant_tracks} --succeeds {tail}` | `capped → round-open` open --succeeds（新组，未决 finding 迁入）（return-right） | cap |
| 8 | `fixing`（修复中） | `_has_open_finding`：存在 open finding | `triage fixed --id {finding} --commit <修复提交>` | 仅 control finding：`triage fixed --id {finding} --commit <修复提交> --self-verified`；`triage downgrade --id {finding} --reason <原因>`；`triage add --summary <summary> --severity <P?>` | `fixing → needs-closure` triage fixed --commit（direct）；`fixing → complete` fixed --self-verified / downgrade（普通审阅最后一条）（left-gap）；`fixing → converged` fixed --self-verified / downgrade（专题审阅最后一条）（outer-right） | main |
| 9 | `needs-closure`（待复审） | `_has_fixed_finding`：存在 fixed finding，且没有后续已关闭轮 | `open --phase finding-closure --track "Closure"` | — | `needs-closure → round-open` open --phase finding-closure（direct） | main |
| 10 | `plan-pass`（方案通过） | `_plan_passed`：plan 已通过（或该组至少一条 plan-gap 且全部 downgraded）且尚无代码轮 | `open --phase {full_phase} {rerun_tracks}` | `open --phase {full_phase} {variant_tracks}` | `plan-pass → round-open` open（initial）（cross） | plan |
| 11 | `complete`（组完成） | `_is_not_converged`：组已完成，或前述优先局面均不成立且尚未收敛 | `open --group {fresh_group} --phase {full_phase} {rerun_tracks} --succeeds {tail}` | `open --group {fresh_group} --phase {full_phase} {variant_tracks} --succeeds {tail}` | `complete → round-open` open --succeeds（新组全范围确认）（return-right） | main |
| 12 | `converged`（已收敛） | `_is_converged_unexported`：已收敛、导出门槛通过且尚未导出 | `export --apply` | `export` | `converged → exported` export --apply（链上 FAIL 轮都有分诊记录）（direct） | main |
| 13 | `exported`（已导出） | `_is_exported`：审阅证据已导出 | `null` | — | — | main |
<!-- END:REVIEW_WORKFLOW_STATE_TABLE -->

说明：
- **分诊由主控判断**：`record` 读报告 `## Findings` 索引作为候选（leaf 本就返回此索引，报告 artifact 在四行头后附同一段，brief 与 agent 定义同步要求）。next 逐条给 `triage add --candidate N`；主控不接受其余候选时一条 `triage done --reason` 结束。全部接受时无需 done。报告无索引段时退回手写 `triage add --summary --severity`，并在 alternatives 给出 `triage done`。
- 第 4 行：closure 结论按 finding 处理；main 的 `fixedSeq < closeSeq` 保证 reopen 后再修复的 finding 不复用旧 closure，回到第 9 行。
- 第 9 行与第 4 行按每条 finding 各自的修复时序选择具体 id（先处理已被覆盖的，再为未覆盖的开 closure）。
- 不会出现历史轮补登：`open --succeeds` 在被接替组仍有缺分诊记录的 FAIL 轮时拒绝，next 指回该轮的分诊。因此第 3 行只作用于当前链尾组。
- 封顶行排在分诊、消费 closure 结论、plan-gap 处理之后（与 main `capReached` 一致）：第五轮若是 closure，先 verify/reopen，再判断是否仍未完成需接替。
- 分诊先于封顶：第五轮的候选先登记，第 7 行再把未决 finding 迁入新组；不设“视为移交”例外。
- converged 但有非 PASS 代码轮缺分诊记录：`export` 拒绝，next 为该轮的 `triage add --candidate` 或 `triage done --reason`。
- plan FAIL 同样先走第 3 行分诊，不会无限重跑 plan。

## 4. 轨道缺省（不新增参数）

每阶段的轨道仍由主控按当前事实判断（main 规则）。`next` 只把建议写成显式参数，主控照抄或改：
- `initial` / 新组：建议 `--track "Track A" --track "Track C"`；上一 initial 含 Safety 时建议里带上，并在 alternatives 给出去掉 Safety 的版本；未含时 alternatives 给出加 Safety 的版本。
- `topic`：建议 `--track "Track A"`；Track C 和 Safety 的组合放在 alternatives。
- `finding-closure`：`--track Closure`（单个 reviewer）。
- `plan`：建议 `--track "Track C"`。
- `terminal-final`：建议 A/C；Safety 与 Track B（architecture checkpoint；两者同为条件轨，Track B 触发比 Safety 更敏感，终审需显式记录是否适用及依据）及两者组合放在 alternatives（终审 ledger 的全范围轮，以及终审轮 FAIL 后的同 phase 重跑），由主控按本次 diff 判断；复用沿用 main 的报告头与 trail 方式，不新增参数。
`open` 不带 `--track` 时直接采用建议值（与 next 一致）。

## 5. 导出

- `export --ledger L [--apply]`；无 `--group`/`--ticket`/`--environment`，只导出链尾组。
- 门槛 = main 的 `converged` + §2 导出门槛；不额外要求全轨 PASS。
- 证据 artifact 仍是 `review-home:<ledger 相对路径>`；另加字段 `reviewGroup`、`reviewRound`（同步放开 `journey_evidence.py` 等处 review 证据的字段允许列表及读写），其中 `reviewRound` 固定为提供 revision 的那一轮（链尾组最新代码轮，可能是 closure），写入与幂等查询都用它，导出身份（ledger、组、轮、revision、票）全部可从 state 还原，用于幂等判断。
- revision = 链尾组最新代码轮的 reviewed-head（来自报告头）。
- `--apply` 调用现有 `evidence add` 整批写入，失败不写。“是否已导出”不存标志，而是查 state 中是否已有 ledger、链尾组、`reviewGroup`/`reviewRound`、revision 都相同的 review 证据，且 ledger 的每个 Ticket 都有一条——写入成功即可恢复，重复 apply 幂等。
- 导出后本 ledger 再有新轮，旧证据不自动作废（沿用 main 的 evidence 失效规则），next 回到表中相应行。

## 6. dev-loop 与看板

- return 归属：Tickets 含该票、同包，且 **return head 是该 ledger 最新代码轮 reviewed-head 的祖先或相等**（`git merge-base --is-ancestor`）；否则为待审。
- 已导出或 Ticket 已 SATISFIED 的 ledger 不产生漂移告警。
- 看板颜色按 Owner 规则：组 complete 时各轨显示通过；否则每轨取最新结论，该轨 FAIL 提出的 finding 已全部 verified 时显示通过。finding 的轨道由 `triage add --candidate` 从报告自动带入；手写 finding 可选 `--track`；无法确定归属时该轨显示“无法判定”，不显示原 FAIL。
- 推算目录无 ledger、但有审阅迹象时告警写明当前审阅根。

## 7. CLI（相对 main 的增删）

| 变化 | 内容 |
|---|---|
| 删 | `close`（最后一轨自动关轮，保留为幂等别名亦可）；`export --evidence --group --ticket --environment`；Temp/旧包内 ledger；`create --slug`（由票号生成） |
| 改 | 所有命令输出带 `state/next/alternatives`；错误 stderr `<状态>: <原因>\n改正：<next>` |
| 加 | `triage add --candidate N`（从报告候选取字段）；`triage done --reason`（仅在放弃剩余候选时用）；`export --apply`；`open` 的 group/phase/succeeds/track 按状态缺省 |

常规一次审阅（初审两轨 FAIL、一条 finding、closure、新组两轨 PASS）：create 1 + open 3 + record 5 + add/fixed/verify 3 + export 1 = **13 条**（main 15 条且不含证据登记）。

## 8. 验收

驱动程序只执行 `next`（占位用脚本给定值），断言到达第 14 条后 `ticket satisfy` 成功，总步数 ≤ 40，且每步状态数据有推进：
1. 初审 PASS → 新组 PASS。
2. 初审 FAIL 两条 finding → closure → 一条 verify、一条 reopen（走 alternatives）→ 再修 → 新 closure → verify → 新组。
3. FAIL 零 finding → 重跑（alternatives）→ PASS。
4. 新组提出 design finding → 第三组收敛。
5. plan FAIL → plan-gap → plan PASS → 代码轮。
6. 达 5 轮上限 → 接替 → 收敛。
7. control 自验完成。

拒绝测试：FAIL 未分诊导出被拒；非 converged 导出被拒；重复 apply 幂等；错误状态下 open/triage 被拒并给出 next。

## 9. 接入看板与主链图

- **局面名**：`derive_next` 输出的 `state` 使用状态表局面名；main 的组状态名移到 `groupState` 字段保留。局面名称、条件和出边由生成区维护。
- **看板**：每张票的卡片状态和抽屉“下一步”直接取该票 ledger 的 `derive_next`。局面到看板状态的对应值由状态表行上的 `board_status` 生成；无 ledger 时沿用现有开发状态推导。抽屉第一层显示 `next`、`alternatives` 的人话摘要，局面名与原始命令放在细节里。
- **主链图**：状态图的 mermaid 从状态表生成，挂在主链 tickets 与 final-review 节点下作为子流程；`dev-loop diagram --check` 能发现图与表不一致。看板页加一个“审阅流程”入口展示该图，当前局面高亮。

## 10. 维护流程

审阅局面、谓词名、命令模板、边标签、看板状态、节点列、round-open 阶段节点和边通道都只在 `review_rules.py` 的 `STATE_TABLE` 中维护；谓词实现与组状态在 `review_state.py`，下一步求值及 `SITUATIONS` / `SITUATION_EDGES` 投影在 `review_next.py`，Markdown 表由 `review_spec.py` 生成，CLI 入口是 `review_rounds.py`。节点坐标、拓扑顺序、阶段拆边和 SVG 路径由表元数据与布局代码确定；看板 HTML/CSS/JS 位于 `skills/dev-loop/scripts/view_assets/board.html`。新增边通道时仍需在该文件的 `workflowPath()` 实现其几何路径，并由看板测试验证节点、边集合和无重叠。

仍需人工维护的是状态表之外的解释性文字，尤其本规格 §1–2、§4–8 对对象、组状态、轨道缺省、导出语义和验收场景的说明；改这些规则时要核对对应实现与测试。状态行的中文说明、边标签和条件摘要本身也需要在 `review_rules.py` 的 `STATE_TABLE` 内人工撰写，但文档表由生成器读取它们，不再另行编辑。

完整步骤：改状态表时只改 `review_rules.py` 的 `STATE_TABLE`；谓词改动核对 `review_state.py`，命令求值和投影核对 `review_next.py`，导出核对 `review_export.py`，CLI 操作核对 `review_commands.py` 与 `review_rounds.py`；然后运行对应的 do-review、dev-loop 和根目录测试。运行 `python plugin-marketplace/plugins/impl-package/skills/do-review/scripts/review_rounds.py spec --sync-md plugin-marketplace/plugins/impl-package/skills/impl-package/references/review-workflow-state-table.md` 更新本表；运行 `python skills/dev-loop/scripts/dev_loop.py diagram --sync-md skills/dev-loop/references/pipeline.md` 更新看板主链中的子图。最后分别用两条生成命令加 `--check` 确认标记区已同步。
