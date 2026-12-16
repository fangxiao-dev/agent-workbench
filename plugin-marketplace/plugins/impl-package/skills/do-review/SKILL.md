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

`do-review` 是唯一 orchestrator：固定 immutable ReviewRun，解析 topology/capacity，派发独立 leaf，拥有 canonical ledger，验证并分类候选，控制收敛并 fail-closed 报告；main session 不是另一名 reviewer。`dev-with-track` 判断 Impl-Package 的 formal review requirement；本 Skill 负责后续 topology、coverage 与 closure，普通代码 return 的 delta review 由 Dispatcher 安排。

每个本轮需要运行的 track 恰好派发一次匹配的独立 leaf（映射见 [reviewer-registry.json](references/reviewer-registry.json)）；leaf 定义拥有 skill 和 brief，parent 按 [subagent-briefs.md](references/subagent-briefs.md) 传 common ReviewRun 与 phase addendum，派发经 native subagents。leaf 不得调用 `do-review`、再派 agent/subagent、重算 topology/capacity、查看同轮其它 track 输出、分类跨 track 结果或决定总 verdict；证据充分的跨域候选回 parent 归因分类。

带到达路径的 claim，reviewer 必须检查证据是否真的走过该路径：连上真实依赖并经过 composition root；只审单层文件不能替代路径证据。

## Gate 0（硬边界）

- **ReviewRun 不可变**：用已有 commit 固定比较 SHA；审阅未提交改动时钉住 review unit 文件清单与内容哈希，其余 dirty 文件记为 out of scope，终审采信前复核未漂移；合同源始终从固定 `HEAD` 读取。`review_ledger.py create` 原子创建 ledger 与 fixed scope（ledger 与报告落包外审阅目录，引用 `review-home:<相对路径>`），返回的 ledger path、resolved SHAs、`diff_range` 与 `contract_sources` 即 canonical ReviewRun；失败停在 reviewer selection 前。
- **每轨恰好一个 leaf**：不得把两条轨合并给同一个 leaf；terminal-final 中满足复用条件的 B/C/Safety 消费旧 PASS，不重复派发。
- **不得自行降级**：leaf 或其 worker 不可用/未授权时，在创建 ReviewRun 前停止并说明缺口；确需继续时由主控在对应 `review_rounds.py` 命令（`open`、`export` 等）用 `--override "<理由>"` 放行并记入 ledger 的 `decisions`，不存在口头降级授权；不得创建、请求或推断 owner approval。
- **调用方指定模型/subagent**：用 `review_rounds.py open --track "Track A=<subagent_type>"` 映射落地，只替换该 track 的 leaf；topology、brief、ledger、轮次状态、等待与 canonical 流程原样执行，不另起流程，非 topology 改变，无需 override。
- **scope/phase/topology 先固定**：固定前不预留 capacity；capacity 不能反过来决定应审哪些 track。
- **执行入口**：每一步照 `review_rounds.py status` / 上一条命令的 `next` 执行（`alternatives` 给判断时可选的其他合法命令），不另拼序列；偏离用 `--reason <原因>`，流程顺序拒绝用 `--override "<理由>"`，均自动记入 ledger 的 `decisions`。`record` 从报告四行头读 verdict/track/head，最后一轨返回自动关轮，`close` 仅保留为幂等别名；报告头的 `review-run` 必须等于 ledger 的 ReviewRun ID，`reviewed-head` 必须等于本轮固定的比较点，不一致时拒绝，可用 `--override "<理由>"` 放行并记入 `decisions`；轮次关闭前不得派修复、不得报告本轮结论；显式 closure selection 必须解析成恰好一个 leaf，其他 phase 按声明顺序运行。

## 判断启发式

- **Safety admission** / **Track B admission**：规则、边界与选轨唯一所有者见 [review-topology.md](references/review-topology.md)。终审须在 ledger 与 `terminal_summary` 记录两者适用性及依据；适用却未列入显式 `terminal-final` → coverage `INCOMPLETE`，不能支持 PASS。
- **Agent 选择**：无显式 reviewer 时，`initial` 从 registry `default_tracks`（Track A/C）起步，`terminal-final` 从 `terminal_tracks`（Track A/C，不受 earlier phase 实际选中子集影响）起步，条件轨按 admission 追加；脚本会根据 `package.yaml` 的 surfaces 和 riskSignals 提示加 Track B 或 Safety，只是警告，不会阻断。Ticket 级 `initial` 按复杂度二选一：触及权限、并发、公开接口或跨前后端用 Track A；照既有结构实现或改动小用一个 independent `reviewer`；Ticket Coverage 的 Required review 或 Safety admission 命中时加 Safety，需要核对合同、文案或 Journey 控件时加 Track C，并在 ReviewRun 记录选择理由。`finding-closure` 只用一个 independent `reviewer` leaf 检查 named findings（含其 Safety 影响），不按 registry 拆 track；复用遵循 `$dispatcher` 的 reviewer lifecycle。
- **Aggregate fail-closed**：无 required track → `INCOMPLETE`；任一 required `FAIL` → Overall `FAIL`；否则任一 required `UNCERTAIN` → Overall `UNCERTAIN`；否则任一 required track 不是 `PASS`（含缺 verdict）→ `INCOMPLETE`；每个 required track 都 PASS 才 PASS。
- **Finding acceptance/dedup/classification**：leaf 输出先是 candidate evidence，parent 写入唯一 canonical ledger 后才采信；按 broken invariant/observable failure 去重，不按 path/reviewer。blocker 是业务数据、money、inventory、order、customer state、安全或 runtime-visible product data 风险；follow-up 真实但不阻断；backlog 是非紧急清理；证据不足只能 disputed/downgraded/out-of-scope/`UNCERTAIN`，不能变成 verified blocker。
- **Track C 合同缺口**：coverage 的“合同缺口（待裁决）”非空时转 Owner 或走 Spec 修订，不进入 finding closure。
- **Track C source recheck**：accepted 且归类为 Spec fidelity 的 finding，移交 implementation 前做一次 fresh independent reviewer source recheck，范围限 accepted finding、fixed-head 的 `decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、`contract-design.yaml`（`disposition = detailed` 时）与直接引用的 Ticket/cross-module authority；结果只记录一次，不能再派第二次（sources uniquely decide / require contract revision / leave an owner decision）；source recheck 不可用或 incomplete 阻断 handoff；`disposition = not-required` 时没有 `contract-design.yaml` 本身不是 gap。
- **Loop convergence**：口径唯一，见 [review-topology.md](references/review-topology.md) 的 Review group continuation；组状态、问题状态与命令由 `review_rounds.py status --group` 给出。收敛 = 全新审阅组完成且自身未提出设计类问题，否则新组接手；同组代码轮最多 5 轮兜底，不设跨组总轮数上限。只有用户可见行为与数据安全算阻断；parent 用资深工程负责人视角过滤，同类问题第二次先源头裁剪，design/control 分类后 control 直接修不开轮。
- **Closure ≠ terminal**：`finding-closure` 只核对命名 findings，不能替代 `terminal-final`；`terminal-final` 在已知会改变实现或合同的事项闭合后启动，其后的收口节奏、delta review 与是否重启整包终审按 dev-with-track 的 Verify and Gate 收口原则。沿用已 PASS 的轨不等于用 closure 顶替终审：closure 只核对点名 findings；沿用 PASS 的依据是该轨输入未变、结论继续成立。两者依据不同，不可互相替代。
- **跨票专题审阅**：所有票级审阅后、包级 `terminal-final` 前，票间接缝或共同主题需要审阅时由主控可选开启（不增 Gate）；用 `review_ledger.py create --topic "<主题>" --ticket T01 --ticket T02` 建 ledger，全范围轮用 `topic`，缺省 Track A，可选 Track C 和 Safety；专题组 complete 即 converged。

## 执行要点

- **Spec 来源发现**：按 tracker references → user paths → matching `docs/`、`specs/`、`.scratch/` → Impl-Package Decision/Spec/Plan/DAG 的顺序发现 Spec evidence，记录搜索及空结果；无可用 evidence 时合理则询问，继续时记录 gap 且保留默认 Track C。
- **合同源读取**：reviewer 只能用 `git show <resolved-head>:<path>` 从 immutable revision 读合同源，不从 working tree 读，也不做第二次 hash/capture；tracker-only 内容留在 discovery record，不伪造 repository path。
- **轮次上下文**：Round 1 不传 prior findings；之后只传 parent 已验证的 canonical context，不传 raw reviewer output。第 2 轮起续用同组 leaf 会话，每轮写明“重新分析”或“只核实关闭”；组内问题全部关闭后换全新一组全量审阅（规则见 review-topology 的 Review group continuation），普通审阅与终审都适用。timeout、cancellation、`PARTIAL` 或缺 evidence 都是 incomplete，不是 PASS；缺失或 incomplete 阻断，除非 `--override "<理由>"` 显式放行并记入 `decisions`。
- **报告落盘**：leaf 只返回文本而未写报告文件时，parent 用 `review_rounds.py record --ledger L --report <路径> --stdin` 落盘完整报告原文；四行头由 `record --report` 当场校验，Gate 对 `review-home:` 只做语法校验（相对、无 `..`），不要求文件存在。
- **终审并行入口**：`codex_round.py` 的并行终审用法与参数见 [review-topology.md](references/review-topology.md)，输出可直接 `trail append` 为 `review.terminal_summary` fact。
- **输出**：读 [output-templates.md](references/output-templates.md) 选最小匹配模板；先给 phase、各轨适用性/coverage、每个 selected track verdict（终审复用旧 PASS 时写明复用的 PASS `HEAD` 与复用依据）、material findings、stop reason 与 next action。任何 required `FAIL` 都 fail，随后 required `UNCERTAIN` 为 uncertain，其余只有全部 required track PASS 才 pass；无 required track、缺 verdict 或适用 Safety/Track B 未列入显式 terminal-final 都不能报告 PASS。

## Guardrails

leaf 写入指定报告 artifact；业务 code、issue、源仓库 Git state、data 与 external system 保持原样。不得把 Closure 扩成无关问题搜寻，也不得隐藏 unavailable/incomplete topology。GO attempt 将 findings 返回 `/impl-package:dev-with-track`，直接调用停在 review checkpoint；只有 reviewer skill 定义变化时才调整 reviewer responsibility/topology。
