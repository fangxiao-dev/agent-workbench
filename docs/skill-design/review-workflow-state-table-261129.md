# 正式审阅工作流：状态表（实现规格 v3）

本文规定 `review_rounds.py` 的 `next`、导出门槛和看板颜色。**原则：沿用 main 的组状态与收敛语义（review-topology.md），本规格只做三件事——把既有语义映射成唯一的下一步命令、堵住已发现的漏洞、删掉兼容负担。** 不新增 Gate 规则、不新增必填参数。

小工具，可大胆重构：只保留包外审阅目录这一种 ledger，删除 Temp ledger、旧包内 ledger 兼容分支与 `record --verdict/--track` 特例。

## 1. 对象（与 main 相同，仅列差异）

- ledger 头固定 `Package`、`Tickets`、base、head。`--ticket` 单票时可由调用上下文给出，必填（证据归属需要）。
- 组名在审阅目录内唯一，缺省自动 `g1, g2…`；新组 `succeeds` 链尾组。
- 轮：`plan / initial / finding-closure / terminal-final`，轨道每轮由 `open` 决定（见 §4），不在 ledger 固定。
- finding 状态、reopen root-cut、5 轮上限、control 自验、downgrade：全部 main 语义。

## 2. 组状态（main 的状态 + 一处漏洞修补）

沿用 main `group_status`：`plan-open / plan-pass / code-open / code-closed / converged`，以及 `complete`、`capReached`。

**不改 complete/converged 语义。** 唯一新增的是**导出门槛**（直接导出正式证据是本分支新加的能力）：main 的 `converged`，且 `succeeds` 链上所有组的每个已关闭非 PASS 代码全范围轮都留有主控的分诊记录——登记过 finding，或用 `triage done --reason` 写明候选不成立，或同组之后同 phase 的全范围轮 PASS（证据不足已靠重跑补上）。主控判断候选都不成立时不必编造 finding，也不必重跑，写一条原因即可。目的只是不让“FAIL 而无人处理”被静默导出。

“最新代码轮”一律指最新的 `initial / finding-closure / terminal-final` 轮，plan 轮不参与代码完成判定。

## 3. 下一步（由状态 + finding 状态唯一推出）

输出：`{"state", "group", "next", "alternatives"}`。`next` 是唯一主命令；`alternatives` 列出主控按报告判断时可选的其他合法命令（不需要时为空）。占位只有调用者独有值：`<报告>`、`<summary>`、`<P0|P1|P2>`、`<修复提交>`、`<id>`。

表中为简写：实际输出的每条命令都带解释器、脚本绝对路径和 `--ledger L`，id、组名、轨道等可推出的值全部填实。

按顺序第一条成立即取：

| # | 局面 | next | alternatives |
|---|---|---|---|
| 1 | 无组 | `open --ledger L --track "Track A" --track "Track C"` | 加 `--track Safety`；`--phase plan --track "Track C"` |
| 2 | 有未关闭轮 | `record --ledger L --report <报告>`（`missing` 列出未回的轨） | — |
| 3 | 链尾组有已关闭、非 PASS 的全范围轮（plan 或代码）尚无分诊记录（未登记 finding 也未 `triage done`）。剩余候选只在输出里提示，不作门槛 | 有候选：`triage add --ledger L --candidate <下一条> --severity <P0|P1|P2>`（summary/track 从候选取；severity 由主控判断，候选评级只作参考显示；plan 轮缺省 `--source plan-gap`）；报告无候选索引：`triage add --ledger L --summary <summary> --severity <P?>` | `triage done --ledger L --reason <原因>`（仅用于“候选不成立”）；证据不足：同 phase 重跑，重跑 PASS 即视为该 FAIL 轮已处理；无候选且证据不足时同 phase 重跑 |
| 4 | 有 fixed 的 impl-drift finding，且存在晚于其修复的已关闭轮（main 的 verify 条件；plan-gap 不走此行，由第 6 行 plan PASS 核销） | 该轮报告有该 finding 的逐条结论：PASS → `triage verify --id <它>`；FAIL/UNCERTAIN → `triage reopen --id <它>`（第二次需 `--root-cut <一句话>`）。没有逐条结论：`next` 为空，`reason` 说明缺该条结论，alternatives 给出 verify / reopen / 重开 closure | — |
| 5 | 有 open 的 plan-gap | `triage fixed --id <它> --commit <修复提交>` | `triage downgrade --ledger L --id <它> --reason <原因>` |
| 6 | 有 fixed 的 plan-gap，或 plan-open 且无代码轮（plan 未通过、无未决 plan-gap） | `open --phase plan` | — |
| 7 | main 的 `capReached`（code-closed、已达 5 个代码轮且未 complete） | `open --ledger L --succeeds G`（未决 finding 迁入） | — |
| 8 | 有 open finding | `triage fixed --id <第一条> --commit <修复提交>` | `triage fixed --self-verified`（control）、`triage downgrade --ledger L --id <它> --reason <原因>`、`triage add`（补登） |
| 9 | 有 fixed finding，且没有晚于其修复的已关闭轮 | `open --phase finding-closure` | — |
| 10 | plan-pass 且无代码轮 | `open` | — |
| 11 | complete 但未 converged | `open --ledger L --succeeds G` | — |
| 12 | converged、满足导出门槛且未导出 | `export --ledger L --apply` | `export --ledger L`（只预览） |
| 13 | converged 且已导出 | `null` | — |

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
- `finding-closure`：`--track Closure`（单个 reviewer）。
- `plan`：建议 `--track "Track C"`。
- `terminal-final`：建议 A/C；Safety 一律放在 alternatives，由主控按本次 diff 判断；复用沿用 main 的报告头与 trail 方式，不新增参数。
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

- **局面名**：`derive_next` 输出的 `state` 改为局面名（与 `review-workflow-state-diagram-261129.md` 一致）：`no-group / round-open / needs-triage / needs-verify / plan-fixing / plan-recheck / capped / fixing / needs-closure / plan-pass / complete / converged / exported`。main 的组状态名移到 `groupState` 字段保留。
- **看板**：每张票的卡片状态和抽屉“下一步”直接取该票 ledger 的 `derive_next`，不再自行推导。映射：round-open → 审阅中；needs-triage / needs-verify / fixing / needs-closure / plan-fixing / plan-recheck / capped → 修复中；plan-pass → 方案已通过；complete → 待新组确认；converged / exported → 已通过；无 ledger 时沿用现有开发状态推导。抽屉显示局面名、`next`、`alternatives`。
- **主链图**：状态图的 mermaid 从状态表单一来源生成（表或常量放在 review_rounds 旁，`dev-loop diagram` 读取），挂在主链 tickets 与 final-review 节点下作为子流程；`--check` 能发现图与表不一致。看板页加一个“审阅流程”入口展示该图，当前局面高亮。
