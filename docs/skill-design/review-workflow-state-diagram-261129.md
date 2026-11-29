# 正式审阅工作流：状态图

对应规格 `review-workflow-state-table-261129.md` 的 13 行。节点是局面（括号内为表中行号），边上是 `next` 给出的命令。

```mermaid
stateDiagram-v2
    direction TB

    [*] --> 无组
    无组 --> 轮次进行中: open（A/C，可加 Safety；或 plan）

    轮次进行中 --> 轮次进行中: record（还有轨未回）
    轮次进行中 --> 待分诊: 最后一轨 record，非 PASS
    轮次进行中 --> 待核实: closure 轮关闭
    轮次进行中 --> 组完成: 全范围轮 PASS，无未决 finding
    轮次进行中 --> 方案通过: plan 轮 PASS

    state "待分诊 (3)" as 待分诊
    待分诊 --> 修复中: triage add（impl-drift）
    待分诊 --> 方案修订中: triage add（plan-gap）
    待分诊 --> 组完成: triage done（候选不成立）
    待分诊 --> 轮次进行中: 证据不足，同 phase 重跑

    state "修复中 (8)" as 修复中
    修复中 --> 待复审: triage fixed --commit
    修复中 --> 组完成: fixed --self-verified / downgrade（最后一条）

    state "待复审 (9)" as 待复审
    待复审 --> 轮次进行中: open --phase finding-closure

    state "待核实 (4)" as 待核实
    待核实 --> 组完成: verify（该条 PASS，且无其他未决）
    待核实 --> 修复中: reopen（该条 FAIL/UNCERTAIN）

    state "方案修订中 (5)" as 方案修订中
    方案修订中 --> 待方案复审: triage fixed --commit
    state "待方案复审 (6)" as 待方案复审
    待方案复审 --> 轮次进行中: open --phase plan
    state "方案通过 (10)" as 方案通过
    方案通过 --> 轮次进行中: open（initial）

    state "封顶 (7)" as 封顶
    修复中 --> 封顶: 已用满 5 个代码轮
    待复审 --> 封顶: 已用满 5 个代码轮
    封顶 --> 轮次进行中: open --succeeds（新组，未决 finding 迁入）

    state "组完成 (11)" as 组完成
    组完成 --> 轮次进行中: open --succeeds（新组全范围确认）
    组完成 --> 已收敛: 本组接替完成组，且自己未提出 design finding

    state "已收敛 (12)" as 已收敛
    已收敛 --> 已导出: export --apply（链上 FAIL 轮都有分诊记录）
    state "已导出 (13)" as 已导出
    已导出 --> [*]
```

要点：
- “轮次进行中”(2) 是所有 `open` 的汇合点，关闭后按轮的类型和结论分流。
- 优先级：分诊 (3) → 消费复审结论 (4) → 方案问题 (5, 6) → 封顶 (7) → 代码修复 (8, 9)。所以方案问题总先于代码修复处理，复审结论总先于封顶。
- “组完成”和“已收敛”沿用 main 语义：首组完成后必须开新组确认；新组自己提出 design finding 则再开一组。
