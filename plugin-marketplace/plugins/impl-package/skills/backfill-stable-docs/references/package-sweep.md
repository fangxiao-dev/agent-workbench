# Package Sweep

Gate Durable Deltas 和 pending 只含已经登记的增量。audit 对象是一个具体任务包时（点名回刷、包收口、删除它的任何材料之前），按下面的顺序清扫它的材料。

## 清扫项

1. **合同修订的最终口径**（先做，后面各项以它为基准）。以 `.impl-package/state.json` 的 `acceptance.amendments` 为索引，按时间线读每条的 artifact（amendment 文件、`spec.md`、`contract-design.yaml`、`acceptance.yaml`、`package.yaml`、`decision.md`），把同一口径的多轮修改合并成一条现行结论，再比对 stable docs 与当前代码。状态只是线索：只有 `PENDING` 能被 supersede / withdraw 标记，已 `CONFIRMED` 的修订被后条改了口径不留标记。
2. **没修就关掉的项**：审阅降级、已知缺口、登记后续、裁定不改。逐条对当前代码核对是否仍成立。来源：
   - 包外 review home 里本包各 Attempt 的轮次账本（`*.rounds.json`）和审阅上下文（`g*-common.md`）；根目录由 `do-review/scripts/review_ledger.py` 的 `review_home()` 决定，包目录名出现在子目录名里；
   - 包内旧审阅报告、走查记录（含界面瑕疵一类的节）、`execution/acceptance/`、`tickets/` 的 Coverage 与已知缺口、`decision.md` 的已知缺口。
3. **发布与迁移**（发布顺序表、迁移步骤、开服前签核）：发布后仍成立的步骤和事实归 runbook；一次性步骤随发布作废；尚未执行完的步骤与待签核项仍是活动材料。
4. **自标的待回刷**：包内清单（如 `durable-delta.md`）和审阅上下文里标了收尾回刷的内容，逐条核销。

清单之外的包内材料若承载仍成立的事实，同样列出。

## 结果

沿用 audit 的 disposition 与 [Constraint Routing](constraint-extraction-and-routing.md) 的 destination；仍成立的未修缺口去 pending、backlog 或稳定文档的已知缺口。item ID 为 `<package-path>::<可读 delta-id>`（如修订号）。

完成标准：每条修订口径、每个未修关闭项、每个发布步骤和待回刷条目都有 disposition。review home 在仓库外且只存在于产生它的机器；任何来源读不到时写入 `blockers` 并说明缺哪一项，该项保持未完成。
