# Package Lifecycle

1. **Aligning**：Decision/Spec 尚在收敛；创建不可变、带日期前缀的 package ID，但不创建运行状态；implementation attempt 获批前也不初始化 runtime state。
2. **Planned**：当前 attempt 的 plan 与 Composition 已批准。
3. **Active**：`.impl-package/state.json` 已初始化并有下一动作。
4. **Gate open**：实施/验证仍未形成 terminal verdict。
5. **Terminal**：当前 Attempt 的 state `attemptHistory[].gate.verdict` 为 `pass | fail | defer`（`lifecycle` 由该记录推导，不单独持久化）。
6. **Backfilled/retired**：durable delta 已处理，且 package 不再提供未消费的稳定知识。

生命周期从当前 artifact 和状态派生，不保存独立 Status/version registry。`blocked` 是可恢复状态，不是 terminal。terminal 后继续实现必须创建 patch attempt。

D/S/P 只是可选的可读别名；initial Decision/Spec/Plan bundle 只保留一次最终 owner approval，普通编辑和后续 package 更新均直接沿用该 approval。Git commit 是跨 session 比较和历史审计的唯一版本锚点。

`package.yaml`、`acceptance.yaml` 与（`disposition = detailed` 时的）`contract-design.yaml` 是当前 `spec.md` 的从属合同文件：共用审批与 Spec Gate，没有独立 alias、revision、状态或生命周期。disposition 与理由写在 `package.yaml` 的 `assessment.contractDesign`；`not-required` 时不得存在 `contract-design.yaml`，并须写非空 `reason` 与可解析到 `spec.md` 标题的 `specSections[]`。旧格式包冻结、不迁移。

## 定位 package

需要正式写入时先在 configured implementations root（默认 `docs/implementations/`）查找相关 package。没有相关 package 或不适合 patch 时按 initial；已有绑定但尚未完成初始 bundle 审批时继续 initial。已获 Owner 明确授权 patch 指定 package 时沿用该 package ID 和 current artifact 原路径。目标或 initial/patch 路由未定时询问 Owner；已有可靠路由则直接执行。

独立调用 Decision 或 Spec 时，沿用调用方提供的有效绑定，缺少绑定才按上段解析；直接调用限定阶段，不是新建包或扩大写入范围的授权。只读评审使用提供的草稿或现有 artifact，返回 findings，不写入。下游只消费 canonical 路径和该 bundle 的记录。

## 影响路由

- implementation-only：沿用当前文档，进入当前 plan 或 terminal 后的新 patch plan。
- behavior-contract：更新当前 Spec，记录受影响范围并沿用 initial bundle approval。
- decision-direction：更新当前 Decision 与当前 Spec，记录受影响范围并沿用 initial bundle approval。
- editorial/projection-only：验证实际 diff 未改变行为、authority 或 acceptance。
- 误把 behavior-contract 或 decision-direction 改动标成 implementation-only，会让下游继续消费已失效的 D/S；先核对 promise、acceptance boundary 与 authority 是否变化再分类。
- 改动外观看起来像删除或普通实现变化，不足以跳过合同判断；只要 promise 或 acceptance boundary 变化，就不能走 no-contract fast path。
- 找到相关 package 不等于获得 patch 授权；只有明确指向目标 package 的授权才能进入 follow-up，否则按 initial 路由或询问 Owner。

只有实际受影响的 Plan/Ticket/Task/验证结果失效。未受影响范围保留；不得以“版本变化”为由机械清空全部执行状态。

## Module knowledge baseline

对齐时记录实际读取的稳定知识路径和 Git commit；不保存文件内容身份。发现当前 code/tests 与稳定知识冲突时，先判断权威来源与 durable delta，不把陈旧说明当作现役合同。
