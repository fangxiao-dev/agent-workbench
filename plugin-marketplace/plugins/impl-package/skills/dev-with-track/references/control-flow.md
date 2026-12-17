# Control Flow

执行顺序由 `$dev-loop` 驱动：`dev-loop status` 列出候选动作 → 主控选择 → 到动作所属工具执行（派发归 `$dispatcher`，正式审阅归 `/impl-package:do-review`）→ 重读状态。主链与收口顺序见 dev-loop `SKILL.md` 的「实施包」及按需查阅的 `references/pipeline.md`。

本 Skill 在其中只承担两件事：动作需要的业务裁决（readiness、语义、finding disposition、claim 审计），以及 package state write（State / Evidence / Checkpoint / Trail / Gate）。worker 的局部 outcome、review PASS 和调度 idle 都是输入，不创建第二个 completion owner。

- blocker 或 evidence 缺失：记录受影响候选和恢复入口，其他合法候选继续。
- contract/plan 变化：记录 affected scope，沿用 current package 的 initial bundle approval。
- terminal Gate 后冻结 current Attempt；新工作由 impl-planning 创建 patch Attempt。
