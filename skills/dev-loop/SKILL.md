---
name: dev-loop
description: 开发任务的统一闭环：普通任务走“写方案 → 单人审 → 实施 → 同人复审 → 收尾”的轻量循环；实施包（Impl-Package）走由本 Skill 目录下 `scripts/dev_loop.py` 驱动的开发 Pipeline（包级主线、Ticket 概览、审阅轮次、agent 池与在途提醒）。开工时、任何“改完要审一下”的场景，或用户输入 /dev-loop、说“按 loop 来”时使用。
---

# Dev Loop

同一份 Skill 覆盖两种开发场景，先判断在哪一种，再走对应模式：

- **模式一：普通任务**（不在实施包里）：线上 bug、小改动、单个 PR、汇报材料等，走下面的轻量 5 步闭环。
- **模式二：实施包**（Impl-Package）：已批准 Plan 与 Ticket 的交付，走 `scripts/dev_loop.py` 的流程视图，配合 `dev-with-track`、`do-review` 与 package engine 使用。

判断依据只有一条：任务是否已进入一个带 `tickets/` 与 `.impl-package/state.json` 的实施包目录。不确定时按模式一，先用 3–5 行向 Owner 复述理解。

两种模式共享同一条底线：审阅独立于实施、修复者与审阅者全程续用、结论以证据为准。模式二只是把这条底线接进实施包已有的权威记录，不另立一套。

## 模式一：普通任务

核心习惯：任何有改动的任务都走审阅闭环，同一批人从头跟到尾，不等 Owner 提醒。

### 0. 判断与复述

- 先确认任务不在实施包内；若其实在包里，切到模式二，不要用本模式绕开 Ticket、Evidence 与 Gate。
- 不在包里：用 3–5 行告诉 Owner 要改什么、方案要点、谁实现、谁审。Owner 已批准方向的，复述一句即开工。

### 1. 方案

根因、改法、影响面（先 grep 调用方）、验证方式。小改动三五行即可。

### 2. 方案审

审阅者用 `magpie-terra-high` 或 `magpie-sol-high` 二选一（UI 用 terra high；终审 / 安全边界用 sol high），记下 agentId 供后续复用。有问题改方案再审，直到通过。

### 3. 实施

写方案的人实施（有上下文）；机械活交 DeepSeek，复杂逻辑 Sonnet high；主控自己写的就自己改。记下修复者 agentId，后续修复用 SendMessage 续派同一人，不新开代理。

### 4. 复审 loop

- 提交后立即交同一审阅者，每轮只看上次审过之后的新 diff：核实关闭 + 是否引入新问题；简报附已接受的取舍。
- 不等测试：测试与复审并行，失败并入下一轮；修复者后台跑测试时挂 Monitor 盯分支新提交。集成测试要和改代码同时进行时，在固定于被测提交的快照 worktree 里跑，原 worktree 照常改。
- 分诊：只修用户可见行为和数据安全问题；过度设计的意见拒掉并说明理由。
- 同一处第二次出问题 → 停下重定这条规则，从根上收窄，不逐点打补丁。放行 / 拦截 / 确认类判定写成白名单：只列确定可信、可放行的情况，其余一律拦截或确认。
- 实现者或修复者在已授权范围内自行做了扩大、收窄的取舍时，主控判断接受还是否决；超出授权的扩项按升级规则找 Owner。
- 循环到审阅者确认关闭。

### 5. 收尾

只跑方案点名的测试 + build/lint/contracts，不跑全量。改动了用户流程的，推送前用真实样本在页面上走一遍，静态审阅通过不代替这一步。汇报改了什么、审了几轮、拒了哪些意见及理由、实现中自行做的范围取舍及主控的判断（让 Owner 能推翻）、没验证的部分。push / PR / 线上操作前再问 Owner。

### 派发前自检

- 审阅者、修复者是不是还是同一个？
- 修复是不是已经交给审阅者了，还是我在空等？
- 要发给在忙代理的重要要求，是否写进了它能读到的笔记文件，或记下在它下次回报时核对做没做？排队消息可能丢失或被截断。
- 有没有在问 Owner 本可以自己判断的事？

## 模式二：实施包（Impl-Package）

`DEV_LOOP` 指本 Skill 目录下的 `scripts/dev_loop.py`（流程定义在 `pipeline.json`，无后台常驻），例如 `python <skill-dir>/scripts/dev_loop.py status --package <pkg>`。它只读现有权威事实，不写包文件、不替主控做业务判断、不自行派发或推进 Gate；Ticket、Evidence、Gate 与审阅轮次仍读原处。

```bash
DEV_LOOP status  --package <pkg> [--json]
DEV_LOOP diagram [--sync-md <file> [--check]]
DEV_LOOP view    --package <pkg> | --json <status.json> [--out <file.html>]
```

- `status`：包级主线、Ticket 概览、审阅 ledger 与未派审 return、agent 池与下一步推荐；`【重要】` 标出当前事实下容易走错的一步。
- `view`：离线单文件 HTML 看板（Ticket 依赖图 + 终审 / Journey 走查同时开始、哪边先出结果先修哪边 → Gate），只读不实时刷新。

### 主链

<!-- BEGIN:PIPELINE_DIAGRAM -->
```mermaid
flowchart TD
    intake["接入"]
    tickets["Ticket 并行推进"]
    final-review["包级终审"]
    final-verify["最终验证"]
    gate["Gate"]
    closeout(["收尾"])

    intake -->|"state.json 与 Ticket 可读"| tickets
    tickets -->|"派发 → 返回 → 组合审阅 → 修复复验"| tickets
    tickets -->|"首轮终审可提前开始；完成需全部 Ticket 收口"| final-review
    final-review -->|"分诊 → 合批修 → 复验 / 新组确认"| final-review
    final-review -->|"terminal-final 收敛"| final-verify
    final-verify -->|"无 acceptance / evidence 缺口"| gate
    gate -->|"Gate pass 且无缺口冲突"| closeout

    subgraph review["正式审阅子流程"]
        direction TB
        rv-no_group["无组 (1)"]
        rv-round_open["轮次进行中 (2)"]
        rv-needs_triage["待分诊 (3)"]
        rv-needs_verify["待核实 (4)"]
        rv-plan_fixing["方案修订中 (5)"]
        rv-plan_recheck["待方案复审 (6)"]
        rv-capped["封顶 (7)"]
        rv-fixing["修复中 (8)"]
        rv-needs_closure["待复审 (9)"]
        rv-plan_pass["方案通过 (10)"]
        rv-complete["组完成 (11)"]
        rv-converged["已收敛 (12)"]
        rv-exported["已导出 (13)"]
        rv-no_group -->|"open（普通或终审 A/C；专题 A；或 plan）"| rv-round_open
        rv-round_open -->|"record（还有轨未回）"| rv-round_open
        rv-round_open -->|"最后一轨 record，非 PASS"| rv-needs_triage
        rv-round_open -->|"closure 轮关闭"| rv-needs_verify
        rv-round_open -->|"普通或终审全范围轮 PASS，无未决 finding"| rv-complete
        rv-round_open -->|"record（接替组仍有未决 finding）"| rv-fixing
        rv-round_open -->|"最后一轨 record（专题完成，或接替完成组且未提出 design finding）"| rv-converged
        rv-round_open -->|"plan 轮 PASS"| rv-plan_pass
        rv-needs_triage -->|"triage add（impl-drift）"| rv-fixing
        rv-needs_triage -->|"triage add（plan-gap）"| rv-plan_fixing
        rv-needs_triage -->|"triage done（候选不成立，普通审阅）"| rv-complete
        rv-needs_triage -->|"triage done（候选不成立，专题审阅）"| rv-converged
        rv-needs_triage -->|"证据不足，同 phase 重跑"| rv-round_open
        rv-needs_verify -->|"verify（该条 PASS，且无其他未决）"| rv-complete
        rv-needs_verify -->|"verify（专题或接替组最后一条，且无其他未决）"| rv-converged
        rv-needs_verify -->|"reopen（该条 FAIL/UNCERTAIN）"| rv-fixing
        rv-needs_verify -->|"reopen / verify 后已达 5 个代码轮"| rv-capped
        rv-plan_fixing -->|"triage fixed --commit"| rv-plan_recheck
        rv-plan_fixing -->|"triage downgrade（plan-gap 全部降级）"| rv-plan_pass
        rv-plan_recheck -->|"open --phase plan"| rv-round_open
        rv-capped -->|"open --succeeds（新组，未决 finding 迁入）"| rv-round_open
        rv-fixing -->|"triage fixed --commit"| rv-needs_closure
        rv-fixing -->|"fixed --self-verified / downgrade（普通审阅最后一条）"| rv-complete
        rv-fixing -->|"fixed --self-verified / downgrade（专题审阅最后一条）"| rv-converged
        rv-needs_closure -->|"open --phase finding-closure"| rv-round_open
        rv-plan_pass -->|"open（initial）"| rv-round_open
        rv-complete -->|"open --succeeds（新组全范围确认）"| rv-round_open
        rv-converged -->|"export --apply（链上 FAIL 轮都有分诊记录）"| rv-exported
    end
    tickets -.-> review
    final-review -.-> review
```
<!-- END:PIPELINE_DIAGRAM -->

图由 `pipeline.json` 生成，改动后执行 `DEV_LOOP diagram --sync-md <skill-dir>/SKILL.md`；实际状态由 `status` 按现有事实推导，审阅状态表见 [review-workflow-state-table.md](../../plugin-marketplace/plugins/impl-package/skills/impl-package/references/review-workflow-state-table.md)。

### 执行循环

每一步：**读 `status` → 选一个可行动作 → 到动作所属工具登记并执行 → 带返回重读 `status`**。Plan 获批交接、会话恢复、收到执行或审阅返回都是重读时点；无关 Ticket 继续并行。正式审阅（Ticket 要求或主控判定 material risk）归 `/impl-package:do-review`，普通代码增量的 delta review 归 Dispatcher；直接派出的 reviewer 回复没有正式轮次关联时不算正式审阅完成。返回后登记 return；记录缺失或事实不可推导时标 `unconfirmed`，只限制受影响的收口。

### 只走脚本的动作

- **方案或合同改动**：先 `impl_package_state.py package amendment add` 登记，方案审阅通过后再派依赖它的实现；`status` 检测到合同文件已改未登记时列为第一条 `【重要】` 动作。
- **审阅意见**：先 `review_rounds.py triage add` 逐条登记接受或拒绝（写清业务后果和有无人工兜底），再派修复。
- **派活**：每次派发前先读 `status` 的下一步；偏离时在对应命令上带 `--reason` 或 `--override` 由脚本记录，不手工绕过、不事后补登。已绑定实施包的 Claude 原生 Agent 按 dev-with-track 的 Runtime Protocol 写派发声明。

### 调度节奏

互不冲突的工作并行，各用独立 worktree；每波修复只跑改动涉及的单测和类型检查，集成套件与完整 Journey 在终审或 Gate 版本上跑一次；等待后台任务以端口/就绪信号或分支新提交为准，20 分钟没有新进展就看日志或询问执行者。收口阶段终审与 Journey 走查同时开始、哪边先出结果先修哪边，delta 补验与是否重启整包终审按 dev-with-track 的 Verify and Gate 收口原则判断。

## 升级规则

只在业务取舍、超出授权的范围扩大、外部写入（push / PR / Staging / 生产）时停下找 Owner；其余自行推进，最后按模式一的收尾格式汇报。
