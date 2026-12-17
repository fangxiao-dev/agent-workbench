# 实施包流程图

在仓库根执行 `python skills/dev-loop/scripts/dev_loop.py diagram --sync-md skills/dev-loop/references/pipeline.md` 刷新。追加 `--check` 检查同步。主链来自 `pipeline.json`，审阅子图来自正式审阅状态表。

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
