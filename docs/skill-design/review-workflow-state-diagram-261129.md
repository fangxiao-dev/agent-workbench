# 正式审阅工作流：状态图

对应规格 `review-workflow-state-table-261129.md` 的 13 行。节点是局面（括号内为表中行号），边上是 `next` 给出的命令。

状态图由 `review_rules.py` 的 `STATE_TABLE` 生成；局面、谓词名、命令模板、出边、看板列和 round-open 阶段节点都从表派生。谓词实现在 `review_state.py`，命令求值与投影在 `review_next.py`；坐标和边路径由看板布局算法计算：

- 文字版：`python skills/dev-loop/scripts/dev_loop.py diagram`（审阅子流程在主链图下方）
- 图形版：`dev-loop view` 看板中的“审阅流程”

兼容投影 `SITUATION_EDGES` 由端到端驱动器校验：真实发生的转移必须都在表派生边里，表里的每条边都必须被八条真实路径走过。看板测试还会核对拆分后的节点/边集合及无重叠布局。

要点：
- “轮次进行中”(2) 是所有 `open` 的汇合点，关闭后按轮的类型和结论分流。
- 优先级由 `STATE_TABLE` 的行序定义，`derive_next` 对从上到下第一条成立的条件生成命令；本图只投影表中列出的可能转移。
- “组完成”和“已收敛”沿用 main 语义：首组完成后必须开新组确认；新组自己提出 design finding 则再开一组。
