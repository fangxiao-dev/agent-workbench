---
name: spec
description: 需要根据已确认方向起草、审查或修订 implementation package 的 Spec 时使用；定义业务对象、行为与验收，并冻结可供实施的精确合同。
---

# Specification Design

本 Skill 拥有行为合同正文 `spec.md`、任务触发事实 `package.yaml`（`assessment` 与 `specGate`）、验收合同 `acceptance.yaml`、从属 `contract-design.yaml` 与初始 Spec Gate。可独立调用，或由 [req-align](../req-align/SKILL.md) 进入。沿用调用方提供的 package 和 route；缺少绑定或需判断写入授权时，读 [Package Lifecycle](../req-align/references/package-lifecycle.md#定位-package)。

## 前置输入

读取当前需求 delta、repository authority、相关 code/tests 与安全边界。确认方向覆盖本次 scope：读取 package 的 `package.yaml` `assessment.decision` 事实与存在的 `decision.md`；initial 使用已通过的 `decision.md` 完整 Focused PRD，或轻量路径中 `currentProductDefinition` 指向的现有产品定义。已有 package 的 follow-up 沿用 initial bundle approval，不重跑初始 Gate，但仍须核对方向适用。缺少有效方向、或设计中发现会改变客户目标、范围或业务承诺的选择时，暂停受影响合同，更新 `package.yaml` 的对应事实，明确缺口，交 [Decision](../decision/SKILL.md) 或 Owner；不代做方向取舍。

## 触发条件（本 Skill 负责的行）

触发事实只在 `package.yaml` 申报；validate 机械拒绝组合矛盾，审阅复核申报是否属实。

| 产物 | 触发事实 / 条件 | 要求 |
| --- | --- | --- |
| `contract-design.yaml` | `assessment.surfaces` 任一数组非空；或全部为空 | `detailed` 时提交 `contract-design.yaml`，四类对象 ID 与 surfaces 同类别逐一相等；`not-required` 时不提交该文件，且在 `package.yaml` 写非空 `reason` 与可解析到 `spec.md` 标题的非空 `specSections[]`；全部 surfaces 为空时只能 `not-required` |
| Package Safety 套件 | `assessment.riskSignals` 命中 `permission-tenant-privacy` 或 `idempotency-data-integrity` | 命中时 `acceptance.yaml` 的 `suites[]` 至少有一个 `kind: safety, scope: package`；未命中且无包级 safety 套件时 `safetyRationale` 必须写明理由 |
| surface 与 riskSignals 申报准确性 | `assessment.surfaces` 与 `assessment.riskSignals` | validate 只校验枚举与形状；Spec Gate 对照当前设计范围、合同与仓库事实复核是否漏报/多报，reviewer 判断 `not-required` 是否成立、safety 套件是否真正覆盖边界、`safetyRationale` 是否成立 |

## Spec Design Preflight

先按客户目标列出相关业务对象、身份及其可见操作和结果，再做 Preflight。若同一对象随场景改变允许的动作或结果，读 [隐藏状态](../architecture/sub-skills/architecture-disciplines/SUB-SKILL.md#hidden-state) 区分状态、外部条件和展示标签；同一件事散在多入口或多套规则时读 [阅读负担](../architecture/sub-skills/architecture-disciplines/SUB-SKILL.md#reader-load) 检查可否收口。把适用结论写进既有行为合同，不另设状态设计产物或 Gate。

在创建或更新 formal artifact 前完成以下判断：

1. 读取 current `spec.md`、`package.yaml`、`acceptance.yaml`、存在时的 `contract-design.yaml` 与 repository facts；初始 bundle 读取 [Spec Gate](references/spec-gate.md)。
2. 重建当前完整的 Spec 设计范围，把 API operations、persistence models、cross-module seams 与 public read models 逐项写入 `package.yaml` 的 `assessment.surfaces`（`id` 与 `summary`）；有副作用的 operation（含后台任务、seam consumer、回调等非 API 写入者）写明写入的状态/字段与允许执行的状态；结果是 current truth，不是本轮 delta 日志。修改 schema、引用、lineage 或公开接口时，沿受影响的既有消费者追踪到可观察终态，并在现有 Spec/contract-design 中分别写清修改范围与兼容性验收范围；下游实现不在修改范围，不等于免除兼容性验收。仅跟进实际受影响路径，不穷举下游。
3. 对非空 contract surfaces 执行 contract coherence check：调用方能取得每个 required input；有副作用、并发或重试语义的 operation 已逐项关闭 identity、重复/stale 结果与恢复；每个可观察字段，以及行为/状态机/工作流表与错误边界表中每一个用户可见结果，都有唯一 authority，并能指到承载它的 read-model 字段与实际 producer。行为语义写在 `spec.md`，精确 shape 在 `detailed` 时写入 `contract-design.yaml` 的 typed 字段。
   - 动作模型触发：查设计范围的写入列，同一状态/字段被两个以上 operation 写入，或某 operation 在终态下仍允许执行，相关部分必须用动作模型；表里不易看出的常见形态同样触发：幂等键 / CAS / 版本号、替换 / 撤回 / 恢复语义、terminal/finalized 状态被再次进入、materialize 或 replay、跨存储提交（两个 store 各自提交）、final authority 与 editable projection 共用同一 identity、声明值 vs 检测值。均不命中时维持散文。
   - 动作模型不新增 artifact：§3 行为表每行是一个动作（`条件 / 状态` 是前提，`结果 / 下一状态` 是效果，写清改了哪些状态），§2 写不变量。
   - 安全不变量：任何动作顺序之后都不能出现的状态，逐个失败点列出禁止残留的 source、draft、lineage、audit 或 pending object。一个动作读取（含前提）或写入、另一个动作写入同一状态时，即使两者写入的字段不同，也对这对动作检查交错执行（A 读取后 B 写入，A 再写入；迟到、重复或作废后的执行）之后不变量仍成立。
   - 可恢复性：从任一可达状态（含失败、作废、上游合同改写之后）都有一串前提成立的动作走到完成，或走到 §3/§5 已定义结果的恢复终点；执行清理或恢复的动作不能被它要清理的状态阻断。
   - 改一个前提时，重查所有不变量与可恢复性，不只查本次要修的那一条。
4. 关闭会影响 authority、identity、permission、delivery、nullability、CAS、recovery 或 public shape 的选择；能在当前对话解决的 blocker 只保留在 working output，必须暂停、跨 session 或等待外部条件时才在 `package.yaml` 的 `specGate` 写入 `status: blocked` 与简短 `blockers`。
5. 声明 `assessment.riskSignals`：逐项对照枚举，只登记包自身事实（`permission-tenant-privacy`、`idempotency-data-integrity`、`concurrency-timing-retry-recovery`、`external-side-effect`、`migration-compatibility`、`cross-scope-or-module-write`、`cross-package-shared-file`）；这些不是风险等级，也不替代审阅判断。
6. 选择 `assessment.contractDesign.disposition`：按上表触发条件填写 disposition 与对应文件；结构会遮蔽行为/验收主线，或同一 canonical model 被多个 operation/module 消费时保持 `detailed`。
7. 项目声明了业务规则层时，读 [业务规则层](../../references/business-rule-layer.md)，为本次每个业务值确定规则层落点：规则编号、产出模块、读取它的交付层，涉及时再定时钟入口与可见性判定。说不出规则来源的逻辑先补规则或挪进规则层，不为通过检查编造编号。

完成标准：正式写入前，每个 current contract surface、所需规范设计与唯一承载位置都已确定，交互输入、operation 语义与字段 authority/producer 已闭合。

## 设计与写入

主 thread 直接写入合同文件并运行确定性校验；只读审查返回缺口与依据，不改 artifact。运行状态仍按 req-align 的生命周期通过语义 CLI 更新。

1. 使用 [Spec Template](assets/templates/spec.md) 写 `spec.md`：只保留行为合同正文 §1–§6、§8 与 §7 的单行引用，不写 Status、Spec 设计范围、Spec Gate 记录或验收表。
2. 使用 [Package Template](assets/templates/package.yaml) 写 `package.yaml`：`assessment.surfaces`、`assessment.riskSignals`、`assessment.decision`、`assessment.contractDesign` 与 `specGate`。`assessment.decision` 与 `decision.md` 保持一致，不在本 Skill 改方向。
3. 任一 contract surface 非空时读取 [Contract Surface Design](references/contract-surface-design.md)，把适用的 implementation-ready 下限冻结在唯一 owner 中。
4. 使用 [Contract Design Template](assets/templates/contract-design.yaml)：`detailed` 时提交该文件，`spec.md` 拥有行为、状态、权限、不变量、恢复与错误语义，`contract-design.yaml` 只拥有精确 API/DTO、canonical persistence、seam payload 与 read-model shape；`not-required` 时不提交该文件，不制造空合同章节，在 `package.yaml` 写明 `reason` 与承担精确语义的 `specSections`。
5. 设计中发现新 surface 时立即返回 Preflight，先更新 `package.yaml` 的 surfaces 与承载判断，再同步 `acceptance.yaml` 与 `contract-design.yaml`，不等最终 Gate 才补分类。
6. detailed contract 不再需要时，把仍有效的精确合同吸收回 `spec.md`，更新引用、删除 `contract-design.yaml`，并把 disposition 改为 `not-required`、填写 `reason` 与 `specSections`；Git 保存历史。
7. 仅当信号适用时评估 evidence-integrity contract 与 risk-driven Grill；它们不成为普通变化的固定流程。风险审问时拿 [场景风险清单](../../references/scenario-risk-patterns.md) 逐条提问。
8. 新 package 使用 [Acceptance Template](assets/templates/acceptance.yaml) 写验收合同 `acceptance.yaml`：Journeys、Journey 变体、Rule Matrix、Required Suites、`unacceptedSections`、`safetyRationale` 与 `ruleChanges`，细则读 [验收合同](references/acceptance-contract.md)。`spec.md` §7 只写一行指向 `acceptance.yaml` 的引用，标题保留供章节引用与覆盖检查。
9. 写完运行 `python <plugin>/scripts/impl_package_state.py --package <package> package check-spec --spec <repo-relative spec.md>`（默认取同目录 `acceptance.yaml`），按输出修复 `package.yaml`、`acceptance.yaml` 与 `spec.md` 的章节引用/覆盖、surface 与 contract-design 对应、ID 交叉引用，直到通过。

Formal artifact 的事实以当前文件为准；initial bundle 完成 owner approval，follow-up 由主 thread 写入 current truth 并沿用该 approval。

## Spec Gate（仅初始 bundle）

Gate 只在 initial bundle 验证前置承诺是否完整兑现；`package check-spec` 机械检查之外的判断由 reviewer 完成，通过后在 `package.yaml` 写 `specGate: {status: passed, approvedBy, approvedAt}`。

1. `package.yaml` 的 `assessment.surfaces` 是当前完整设计范围，每个对象都有规范合同与唯一 owner；`contract-design.yaml` 与 surfaces 逐一对应，或 `not-required` 的 `reason` 与 `specSections` 成立且 `spec.md` 完整承担精确语义。
2. contract coherence 已闭合：required input、identity、stale/retry 与恢复语义都已裁决，两个独立实施者不会得到不同的 API、data identity、permission、concurrency、recovery 或 public shape。
3. `spec.md` 与 `contract-design.yaml` authority 无重复/冲突。
4. 行为合同章节内部一致。
5. `acceptance.yaml` 完整：Journey 目标、步骤（角色、入口类型、控件、操作入口、观察表面、预期、承接）与 `evidence.mode`；Playwright 理由点名 step 与测量量；涉及权限或数据范围的步骤有变体信息或 `notApplicableReason`；每条规则有 `source`、`oracle` 并指向已登记套件；`check-spec` 无遗漏章节；`riskSignals` 命中 `permission-tenant-privacy` 或 `idempotency-data-integrity` 时有包级 safety 套件，否则 `safetyRationale` 成立；不点名 Ticket。
6. blocking owner decision 与 ambiguity 为零；`specGate` 为 `passed` 时填写 `approvedBy` 与 `approvedAt`。
7. 简约性与复用核对已通过：未无硬理由为单权限或单角色新造平行视图或平行发现接口；多入口操作已明确单一查询源与共享组件归属；新增 API/DTO/表已对照业务承诺排除多余 surface；分散式并发/幂等/权限约定已评估收口；独立审阅输出已附减法清单（无则写“无”）。

follow-up 更新直接沿用 initial approval。

若两个独立实施者仍可能因 Spec 留白而产生不同 API、data identity、permission、concurrency、recovery 或 public shape，Gate 必须 `blocked`；Gate 可以发现明显漏分类，但不在此首次设计 DTO、CAS 或 persistence boundary。

## 输出

返回初始 Spec Gate 结果（阻塞时给出准确缺口与恢复动作），或 follow-up 更新后的文件变更清单、`package.yaml` 的 `contractDesign` 与 `specGate` 事实、acceptance 摘要与 planning readiness。汇报读 [Handoff](../req-align/references/handoff.md)。独立调用停在 Spec 结果；经 req-align 调用则返回原入口，由它检查生命周期和 planning 交接。
