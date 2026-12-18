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

`do-review` 统一编排独立审阅。主控固定 ReviewRun、选轨、核实候选、维护唯一 ledger 并裁定覆盖与收敛，不兼任 reviewer。
实施包的 formal review requirement 由 `dev-with-track` 判断，普通代码返回的 delta review 由 `$dispatcher` 安排。
包内所有 Ticket 都写了 `requiredReview.tracks` 时走[报告模式](references/report-mode.md)：简报、报告、分诊与修复按该页执行，不用本页的 ledger、`review_rounds.py` 与 `terminal_summary`。以下各节只适用于其他包。

## Gate 0（硬边界）

1. 先核对授权与执行能力。leaf 或其 worker 不可用或未授权时，在创建 ReviewRun 前停止并说明缺口。不得自行降级、创建、请求或推断 owner approval。
   恢复时核对最新决定、更正、授权原文、在途与失效项。即使 ledger 和 HEAD 未变，撤权或改向也要叫停旧动作并确认在途会话收到，证据不足只暂停受影响动作。
2. 用已有 commit 固定比较 SHA。审未提交改动时固定隔离快照的文件清单与内容哈希，其他 dirty 文件标为范围外，终审采信前复核漂移。合同始终取固定 HEAD。
3. 按 tracker 引用 → 用户路径 → 匹配的 `docs/`、`specs/`、`.scratch/` → 包内 Decision/Spec/Plan/DAG 找合同，记录搜索和空结果。tracker 独有内容只留发现记录。
   无可用证据时酌情询问，继续则记缺口并保留默认 Track C。
4. 用 `review_ledger.py create --package P --ticket T01 --base B --head H` 原子创建 ledger 与固定范围，每份仓库合同用 `--source` 指定。ledger 和报告落包外审阅目录。
   终审加 `--terminal`。所有票级审阅后、包级终审前可为跨票接缝或共同主题加 `--topic "<主题>" --ticket T02`，每主题至少两票，不增 Gate。
   以返回的 `ledgerPath`、resolved SHAs、`diff_range` 和 `contract_sources` 为准。失败停在选人前。

## 选轨与独立派发

恢复时用 `review_rounds.py status --ledger L` 核对当前组（可显式传 `--group G`）。每步按上一条命令返回的 `state`、`next` 与 `alternatives` 选合法动作，主控判断适用性，不另拼命令序列。
偏离建议用 `--reason`，确需越过允许的流程拒绝时主控在对应命令用 `--override "<理由>"`，记入 ledger `decisions`。口头降级无效，流程例外不授予权限。

- 先定 scope、phase 和 topology，再预留 capacity。按 [reviewer-registry.json](references/reviewer-registry.json) 映射 leaf。只有 reviewer skill 定义变化才调整 reviewer 职责或拓扑定义。
- 未指定 reviewer 时，`initial` 从 `default_tracks`、`terminal-final` 独立从 `terminal_tracks` 起步（均为 Track A/C）。`topic` 默认 Track A，可选 Track C 和 Safety。
- **Safety admission** 与 **Track B admission** 依 [review-topology.md](references/review-topology.md) 按完整 diff 与合同判断，默认追加适用轨。脚本对 `package.yaml` 的 surfaces、riskSignals 只给提示。
  显式全审按声明顺序原样执行，记下遗漏。终审在 ledger 与 `terminal_summary` 记录两轨适用性和依据，漏掉适用轨则 coverage `INCOMPLETE`，不能 PASS。
- Ticket 级 `initial` 涉权限、并发、公开接口或跨前后端用 Track A，照既有结构或小改用一名独立 `reviewer`。Ticket Coverage 的 Required review 或 Safety admission 命中加 Safety，核对合同、文案或 Journey 控件加 Track C。选择理由记入 ReviewRun。
- **Closure ≠ terminal**。`finding-closure` 含显式选择都只派一名独立 `reviewer` 核对 named findings 及其 Safety 影响，不拆轨或扩大范围。复用遵循 `$dispatcher` 的 reviewer lifecycle。
  已知会改变实现或合同的事项闭合后启动 `terminal-final`。同一 ReviewRun 的 B/C/Safety 旧 PASS 到本轮 HEAD 的 delta 未触发该轨准入时沿用，记下 PASS HEAD 与依据并跳过该轨。
  沿用已 PASS 的轨不等于用 closure 顶替终审：closure 只核对点名 findings；沿用 PASS 的依据是该轨输入未变、结论继续成立。两者依据不同，不可互相替代。
- 调用方指定模型或 subagent 时用 `review_rounds.py open --track "Track A=<subagent_type>"` 只替换该轨 leaf，保留拓扑、简报、ledger、轮次与等待规则，不另起流程，无需 override。
- 每条本轮需跑的轨经 native subagents 恰好派一次独立 leaf，不得把两条轨合并。leaf 定义负责 skill 和 brief，主控按 [subagent-briefs.md](references/subagent-briefs.md) 传共同 ReviewRun 与 phase 附录。
  首轮不传旧 findings。后续轮续用同组会话，只传主控核实的 canonical context，逐轮写明“重新分析”或“只核实关闭”。
- leaf 只写指定报告，不改业务代码、issue、源仓库 Git 状态、数据或外部系统。不得调用 `do-review`、再派代理、重算拓扑或容量、看同轮其他轨输出、跨轨分类或决定总 verdict。跨域候选附证据交主控。
  合同只用 `git show <resolved-head>:<path>` 读取，不重新哈希或捕获。涉及到达路径的声明须核实证据经过 composition root 并连上真实依赖，单层文件不足以证明路径。

## 收齐报告与裁决

1. `record --ledger L --report <路径>` 从四行头读取 `verdict` 和 `review-track`。leaf 只返回文本时加 `--stdin` 保存完整原文。
   `review-run` 须匹配 ledger 的 ReviewRun ID，`reviewed-head` 须匹配本轮比较点，失配拒绝，例外用 `--override` 留痕。Gate 对 `review-home:<相对路径>` 仅校验相对且无 `..`，不查存在性。
   最后一轨返回自动关轮，`close` 是幂等别名。关轮前不得派修复或报告本轮结论。
2. required 轨任一 `FAIL` 则整体 `FAIL`，否则有 `UNCERTAIN` 则 `UNCERTAIN`。至少一条 required 轨且全 `PASS` 才通过，其余 `INCOMPLETE`。
   超时、取消、`PARTIAL`、缺 verdict 或证据均属未完成。缺失或未完成阻断流程，除非显式 `--override` 留痕。报告始终披露不可用和未完成的轨。
3. 主控按被破坏的不变量或可观察故障去重，核实并写入 canonical ledger 才采信。证据不足只可 disputed、downgraded、out-of-scope 或 `UNCERTAIN`。
   仅用户可见行为与数据安全阻断，包括业务数据、资金、库存、订单、客户状态、安全及运行时可见产品数据风险。真实非阻断项列 follow-up，非紧急清理列 backlog。
4. Track C coverage 的“合同缺口（待裁决）”非空时交 Owner 或修订 Spec，不进 finding closure。
   **Track C source recheck**。移交实现前，accepted 的 Spec fidelity finding 交 fresh independent reviewer 复核一次，只查该意见、固定 HEAD 的 `decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml` 及直接引用的 Ticket/跨模块权威来源。
   `disposition = detailed` 时加 `contract-design.yaml`，`not-required` 时缺该文件本身不是 gap。只登记一次结论（来源唯一裁决、需修合同或留 Owner 决定），不能再派第二次。source recheck 不可用或 incomplete 阻断 handoff。

## Loop convergence 与交付

- 关轮后用 `triage` 登记接受或拒绝及理由。主控区分 design/control，control 自修自验不开轮。设计缺口先修方案并过方案轮，再交原实现者修，原组核实或重开。
- 同类问题第二次出现先判断能否从源头收窄，按 review-topology 的 Review group continuation 处理重开、交接和降级。组内每个问题须已核实或降级，且末轮没有新设计问题才算完成。
- 普通与终审 Loop 在组完成后换全新组全量确认。新组完成且自身未提出设计问题才收敛，否则再换新组。每组最多 5 轮代码审，未完由新组接手，跨组不限总轮数。专题组完成即收敛。指定 N 轮与单独 closure 按指定轮次结束。
- 终审并行用 `codex_round.py` 时查 review-topology 的 Parallel terminal entry，输出可 `trail append` 为 `review.terminal_summary`。收口、delta review 与重启终审按 [Verify and Gate](../dev-with-track/SKILL.md#verify-and-gate)。
- 按 [output-templates.md](references/output-templates.md) 选最小模板，先报 phase、各轨适用性和 coverage、逐轨 verdict、复用的 PASS HEAD 与依据、重要 findings、停止原因和下一步。GO attempt 将 findings 交 `/impl-package:dev-with-track`，直接调用停在 review checkpoint。
