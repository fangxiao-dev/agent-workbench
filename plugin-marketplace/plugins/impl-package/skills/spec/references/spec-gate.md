# Spec Gate: Contract Completeness and Conditional Scrutiny

只在 initial Decision PASSED 后读取。Spec 阶段先完成 Spec Design Preflight 与 contract design，Gate 最后验证已经声明的范围；同一 package 的 follow-up 更新直接使用 initial approval。Gate 聚焦已声明范围的完整性；DTO、persistence boundary 与 CAS 由 Spec Design Preflight 形成。

## Gate inputs

Gate 读取当前 `package.yaml`（`assessment.surfaces`、`assessment.riskSignals`、`assessment.decision`、`assessment.contractDesign`、`specGate`）、`spec.md`（行为合同正文）、`acceptance.yaml`、`contract-design.yaml`（`disposition = detailed` 时）、Decision outcomes 与 repository facts。`contract-design.yaml` 与 `spec.md` 共用审批和 Gate，不形成第二套 behavior contract；`not-required` 必须在 `package.yaml` 写明 `reason` 与承担精确语义的 `specSections`，其内容在 `spec.md` 完整承担。

## 触发条件与判据

| 产物 | 触发事实 / 条件 | 机械检查（validate / check-spec 拒绝） | 审阅判断（reviewer） |
| --- | --- | --- | --- |
| `contract-design.yaml` | `assessment.surfaces` 任一数组非空；或全部为空 | `detailed` 缺文件、文件多余/缺失 surface ID、重复 ID、`not-required` 缺 reason/specSections、无效章节引用、全空 surfaces 仍 detailed、`not-required` 仍存在 contract-design.yaml 均拒绝 | `not-required` 是否真的全部精确语义已在 `spec.md` 完整承担；`detailed` 是否达到 implementation-ready 下限、是否把精确 shape 藏进行为散文 |
| Package Safety 套件 | `assessment.riskSignals` 命中 `permission-tenant-privacy` 或 `idempotency-data-integrity` | 命中触发但无 `kind: safety, scope: package` 套件拒绝；无包级 safety 套件且 `safetyRationale` 缺失/空拒绝；suite `kind`/`scope` 非法、规则引用未知 suite 拒绝 | 套件入口与环境是否真正覆盖该边界；`safetyRationale` 是否成立；是否漏报 tenant/RBAC/privacy/幂等/数据完整性信号 |
| surface 与 riskSignals 申报准确性 | `assessment.surfaces`、`assessment.riskSignals` | validate 只校验枚举与形状 | 对照当前设计范围、合同与仓库事实核对是否漏报/多报、summary 是否准确 |

## Pass criteria

Spec 只有同时满足以下条件才可 PASSED（`package.yaml` 的 `specGate.status: passed` 且填写 `approvedBy`、`approvedAt`）：

- `assessment.surfaces` 列出当前全部具体 API operations、persistence models、cross-module seams 与 public read models，并为每项指向唯一规范 owner；有副作用的 operation（含非 API 写入者）写明写入的状态与允许执行的状态；
- 每个 declared surface 满足 [Contract Surface Design](contract-surface-design.md) 的适用下限；
- contract coherence 已闭合：required input 可取得；有副作用、并发或重试风险的 operation 已逐项定义 identity、重复/stale 结果与恢复；每个可观察字段，以及行为/状态机/工作流表与错误边界表中每一个用户可见结果，都有唯一 authority，并能指到承载它的 read-model 字段与实际 producer；触发动作模型的部分，安全不变量在交错执行后成立，且不存在走不出的可达状态；
- 行为合同章节 substantive，behavior、state/workflow、permission/boundary、error/recovery 与 canonical model 内部一致；
- 每个 promise/constraint 映射到 observable evidence，需要 Owner 本人验的项指定 owner；
- `acceptance.yaml` 完整：Journey、变体、规则与套件符合 [验收合同](acceptance-contract.md)；`package check-spec` 无遗漏章节；`evidence.mode = playwright` 的理由点名 step 与测量量；涉及权限或数据范围的步骤有变体或 `notApplicableReason`；触及 tenant/RBAC/隐私/幂等/数据完整性时有包级 safety 套件，否则 `safetyRationale` 成立；`spec.md` 不含 Ticket ID；
- 展示、编辑或拒绝结果可以不产生新记录，发生权威状态转换时明确唯一记录、producer 与下游消费；
- blocking owner decision、contract ambiguity 与 artifact authority conflict 为零；
- 简约性与复用核对已通过：未无硬理由为单权限或单角色新造平行列表接口、平行 DTO 或独立平行页面（默认在原入口做服务端字段投影与能力位裁剪）；同一业务操作出现在 2 个以上入口时已明确单一查询源与共享组件归属；已对照业务承诺列出新增 API、独立 DTO 与新表清单并排除仅为绕开旧代码或方便写测试而新增的多余 surface；依赖多处写入口自觉遵守的并发锁、幂等或权限校验约定已评估能否收口到统一写通道或显式守卫；
- 两个独立实施者可以选择不同内部实现，但不会产生不同 API、data identity、permission、concurrency、recovery 或 public shape；
- initial artifact 已记录当前合同，所需 owner approval 已记录，`specGate` 与 handoff readiness 一致；正式阶段迁移以该 bundle 记录为依据。

Gate 可以发现设计范围与正文之间的明显漏项；发现后返回 Preflight 修正范围与设计。若 Plan 仍需决定可观察语义或 canonical contract，记录 exact missing contract 并 `blocked`，不交给 planning。

完整交互中存在无法取得的 required input、未裁决的重复 authority、未闭合的 retry/concurrency/recovery 语义、动作模型中交错执行后被破坏的不变量或走不出的可达状态、没有 authoritative producer 的承诺输出，或因权限/角色拆分新造平行视图或平行发现接口却无法给出“为何无法在原入口做字段投影与能力位裁剪”的硬理由时，Gate 必须 `blocked`。先报告最小断点；不要求为无相关风险的 operation 发明幂等、恢复或额外持久化机制。

`spec.md`/`contract-design.yaml` 不得包含 stable-doc backfill maps、durable-delta queues、Composition、worker steps、verification command logs 或 tracker publication metadata。

## 覆盖与简约性核对（新 package）

Gate 的固定动作：

1. 运行 `python <plugin>/scripts/impl_package_state.py --package <package> package check-spec --spec <repo-relative spec.md>`（无需 state），逐条处理列出的章节引用与覆盖错误。
2. 独立双向核对：reviewer 对照 `spec.md` 各章规则与 `acceptance.yaml` 的 `rules[]`，从作者声明的 `unacceptedSections[]` 开始读，遗漏通常藏在那里；逐步骤核对 `journeys[].steps[]`，指出漏写变体的权限/数据范围步骤并挑战 `notApplicableReason`；核对 `assessment.surfaces` 是否漏报/多报、`not-required` 是否成立、包级 safety 套件是否真正覆盖边界；同时执行四项简约性与复用反查（平行视图拦截、多入口归属拦截、新增面比例审查、分散约定拦截），在审阅输出中附简短的**减法清单**（可合并或可取消的新增 surface；无则写“无”）。发现含验收相关规则的章节，回到 1。

## Blocked persistence

能在当前对话中关闭的 Preflight blocker 只留在 working output，关闭后再写 formal Spec。只有阻断使本轮必须暂停、跨 session 或等待 owner/外部条件时，才在 `package.yaml` 的 `specGate` 持久化 `status: blocked` 与简短 `blockers` 及恢复入口；不为当场可回答的问题制造额外状态。

## Conditional evidence-integrity contract

仅当 acceptance 依赖可能造成 false PASS 的 evidence authority、comparison、publication、compatibility 或 consumption 时评估，例如 external-provider proof、durable current pointer、atomic publish/archive、external mutation、projected schema 或 state-varying public payload。

信号出现时，在现有 contract owner 中定义 authoritative sources、comparison units/normalization、trusted inputs 与 commit-point revalidation、post-side-effect failure 与 compensation/invalidation、完整 compatibility admission、safe observable failure surface 与 stable public shape。false-PASS counterexamples 必须可测试；不要增加第九个 behavior section，也不要把该流程施加到普通变化。

## Risk-driven Grill

只有用户明确要求，或存在 unresolved material ambiguity、cross-module/external interface、migration/compatibility、security/data authority、destructive external mutation、evidence-integrity false-PASS risk 等高风险信号时，运行 `$grilling`。它不能静默应用 clarification。

Grill 过程材料位于 OS temp，不进入 package。向用户汇总 Grill Review 中的已解决决策与 `needs_user` 项；initial bundle 的 owner decision 是规划入口的必要输入。initial bundle 完成 owner approval；Spec PASSED 后的同一 package clarification 可直接更新 current Spec。需要追加审问时仍进入 `$grilling`。
