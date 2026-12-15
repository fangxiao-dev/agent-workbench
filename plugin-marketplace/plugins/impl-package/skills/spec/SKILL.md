---
name: spec
description: 需要根据已确认方向起草、审查或修订 implementation package 的 Spec 时使用；定义业务对象、行为与验收，并冻结可供实施的精确合同。
---

# Specification Design

本 Skill 拥有 `spec.md`、从属 `contract-design.md` 与初始 Spec Gate。可独立调用，或由 [req-align](../req-align/SKILL.md) 进入。沿用调用方提供的 package 和 route；缺少绑定或需判断写入授权时，读 [Package Lifecycle](../req-align/references/package-lifecycle.md#定位-package)。

## 前置输入

读取当前需求 delta、repository authority、相关 code/tests 与安全边界。确认方向覆盖本次 scope：initial 可使用当前已通过的 `decision.md`、现有 `spec.md` 的 Passed Decision Gate Record，或同 session 已确认且满足 [轻量 Decision Gate](../decision/references/decision-gate.md) 的完整方向；不强制新建 Decision 文件。已有 package 的 follow-up 沿用 initial bundle approval，不重跑初始 Gate，但仍须核对方向适用。缺少有效方向、或设计中发现会改变客户目标、范围或业务承诺的选择时，暂停受影响合同，明确缺口，交 [Decision](../decision/SKILL.md) 或 Owner；不代做方向取舍。

## Spec Design Preflight

先按客户目标列出相关业务对象、身份及其可见操作和结果，再做 Preflight。若同一对象随场景改变允许的动作或结果，读 [隐藏状态](../architecture/sub-skills/architecture-disciplines/SUB-SKILL.md#hidden-state) 区分状态、外部条件和展示标签；同一件事散在多入口或多套规则时读 [阅读负担](../architecture/sub-skills/architecture-disciplines/SUB-SKILL.md#reader-load) 检查可否收口。把适用结论写进既有行为合同，不另设状态设计产物或 Gate。

在创建或更新 formal artifact 前完成以下判断：

1. 读取 current `spec.md`、存在时的 `contract-design.md` 与 repository facts；初始 bundle 读取 [Spec Gate](references/spec-gate.md)。未触及的既有 Spec 可暂缺从属文件；本次创建或修订 Spec 时补齐从属文件。
   - 常见误判：只读本轮 delta 或漏读从属文件，会把旧的 current truth 当成完整 Spec。
2. 重建当前完整的 Spec 设计范围，逐项列出 API operations、persistence models、cross-module seams 与 public read models，有副作用的 operation（含后台任务、seam consumer、回调等非 API 写入者）写明写入的状态/字段与允许执行的状态；结果是 current truth，不是本轮 delta 日志。修改 schema、引用、lineage 或公开接口时，沿受影响的既有消费者追踪到可观察终态，并在现有 Spec/contract-design 中分别写清修改范围与兼容性验收范围；下游实现不在修改范围，不等于免除兼容性验收。仅跟进实际受影响路径，不穷举下游。
   - 常见误判：把 delta 日志当设计范围，会让未变化但仍被实现消费的 surface 从 Gate 覆盖中消失。
3. 对非空 contract surfaces 执行 contract coherence check：调用方能取得每个 required input；有副作用、并发或重试语义的 operation 已逐项关闭 identity、重复/stale 结果与恢复；每个可观察字段，以及行为/状态机/工作流表与错误边界表中每一个用户可见结果，都有唯一 authority，并能指到承载它的 read-model 字段与实际 producer。使用现有 `spec.md` 或 disposition 为 `detailed` 的 `contract-design.md` 表达。
   - 动作模型触发：查设计范围的写入列，同一状态/字段被两个以上 operation 写入，或某 operation 在终态下仍允许执行，相关部分必须用动作模型；表里不易看出的常见形态同样触发：幂等键 / CAS / 版本号、替换 / 撤回 / 恢复语义、terminal/finalized 状态被再次进入、materialize 或 replay、跨存储提交（两个 store 各自提交）、final authority 与 editable projection 共用同一 identity、声明值 vs 检测值。均不命中时维持散文。
   - 动作模型不新增 artifact：§3 行为表每行是一个动作（`条件 / 状态` 是前提，`结果 / 下一状态` 是效果，写清改了哪些状态），§2 写不变量。
   - 安全不变量：任何动作顺序之后都不能出现的状态，逐个失败点列出禁止残留的 source、draft、lineage、audit 或 pending object。一个动作读取（含前提）或写入、另一个动作写入同一状态时，即使两者写入的字段不同，也对这对动作检查交错执行（A 读取后 B 写入，A 再写入；迟到、重复或作废后的执行）之后不变量仍成立。
   - 可恢复性：从任一可达状态（含失败、作废、上游合同改写之后）都有一串前提成立的动作走到完成，或走到 §3/§5 已定义结果的恢复终点；执行清理或恢复的动作不能被它要清理的状态阻断。
   - 改一个前提时，重查所有不变量与可恢复性，不只查本次要修的那一条。
   - 常见误判：coherence 只覆盖字段或 happy-path 规则，会遗漏行为/状态机/工作流表与错误边界表中的用户可见结果，以及 identity、stale/retry 或残留对象，两个实施者就能得到不同的恢复结果。
   - 常见误判：只逐个 operation 检查结果，会漏掉多个 operation 交错之后的状态；只防“不该通过的通过”，会放过卡死在某个状态出不来的设计，反之亦然。
4. 关闭会影响 authority、identity、permission、delivery、nullability、CAS、recovery 或 public shape 的选择；能在当前对话解决的 blocker 只保留在 working output，必须暂停、跨 session 或等待外部条件时才持久化简短的 `Spec Gate Blocked`。
   - 常见误判：把可在当前对话解决的 blocker 持久化，或把必须等待外部条件的 blocker 留在 working output，会分别污染 durable artifact 或让下一个 session 看不到真实阻塞。
5. 选择 `contract-design.md` disposition：默认 `detailed`；只有所有精确语义都已由 `spec.md` 完整承担时才使用 `not-required` 并写明理由；结构会遮蔽行为/验收主线，或同一 canonical model 被多个 operation/module 消费时保持 `detailed`。
   - 常见误判：为了少一个文件而选择 `not-required`，会把多个 operation 共享的精确 shape 藏进行为散文，实施者仍需猜测。

6. 项目声明了业务规则层时，读 [业务规则层](../../references/business-rule-layer.md)，为本次每个业务值确定规则层落点：规则编号、产出模块、读取它的交付层，涉及时再定时钟入口与可见性判定。说不出规则来源的逻辑先补规则或挪进规则层，不为通过检查编造编号。
   - 常见误判：只把“加 `@rule` 标注”当要求，会让标注合规而逻辑仍散落在交付层；标注只是追溯手段，目标是收束。

完成标准：正式写入前，每个 current contract surface、所需规范设计与唯一承载位置都已确定，交互输入、operation 语义与字段 authority/producer 已闭合。

## 设计与写入

主 thread 直接写入 canonical Spec contract ensemble 并运行 focused validation；只读审查返回缺口与依据，不改 artifact。运行状态仍按 req-align 的生命周期通过语义 CLI 更新。

1. 使用 [Spec Template](assets/templates/spec.md)，首先写回完整的“Spec 设计范围”，再更新其他章节。
   - 常见误判：先改行为章节再补范围，会漏记新 surface，后面的 contract coherence 检查也失去全集。
2. 任一 contract surface 非空时读取 [Contract Surface Design](references/contract-surface-design.md)，把适用的 implementation-ready 下限冻结在唯一 owner 中。
   - 常见误判：跳过 surface design reference，会把 implementation-ready 下限分散到多个 owner 或留给 Plan 临时决定。
3. 使用 [Contract Design Template](assets/templates/contract-design.md)：`detailed` 时，`spec.md` 拥有行为、状态、权限、不变量、恢复与 Acceptance Semantics，`contract-design.md` 只拥有精确 API/DTO、canonical persistence、seam payload 与 read-model shape；`not-required` 时只保留从属关系、disposition 与理由，不制造空合同章节。
   - 常见误判：让两个 artifact 同时拥有同一 DTO/状态语义，或为 `not-required` 制造空章节，会形成平行 authority 和伪合同。
4. 设计中发现新 surface 时立即返回 Preflight，先更新设计范围与承载判断，再继续，不等最终 Gate 才补分类。
   - 常见误判：把新 surface 留到最终 Gate 才分类，后续步骤会在错误的 owner 或遗漏的 coherence 检查上继续。
5. detailed contract 不再需要时，把仍有效的精确合同吸收回 `spec.md`，更新引用并把 disposition 改为 `not-required`；保留从属文件，Git 保存历史。
   - 常见误判：只改 disposition、不吸收有效精确合同，会留下引用看似完整但实际无 owner 的 shape。
6. 仅当信号适用时评估 evidence-integrity contract 与 risk-driven Grill；它们不成为普通变化的固定流程。风险审问时拿 [场景风险清单](../../references/scenario-risk-patterns.md) 逐条提问。
   - 常见误判：把高成本检查固定到所有普通变化，会稀释真正 risk signal；完全跳过适用信号，又会让高风险 surface 没有额外审问。
7. 新 package 的 §7 按模板写 Journeys、Journey 变体、Rule Matrix 与 Required Suites，细则读 [验收合同](references/acceptance-contract.md)。
   - 常见误判：起草验收合同时发现行为缺口只改 Journey，不回到行为合同同步，Gate 会对着自相矛盾的合同通过。

Formal artifact 的内容、Status 与 Gate result 反映当前已记录事实；initial bundle 完成 owner approval，follow-up 由主 thread 写入 current truth 并沿用该 approval。

## Spec Gate（仅初始 bundle）

Gate 只在 initial bundle 验证前置承诺是否完整兑现：

1. 设计范围中的每个对象都有规范合同。
   - 常见误判：范围中漏掉一个 object，后面的 coherence 和 evidence 检查都会对着不完整的集合通过。
2. contract coherence 已闭合。
   - 常见误判：只确认章节存在而不确认 required input、identity、stale/retry 与恢复语义，Spec 仍可产生多种实现。
3. 两个 artifact authority 无重复/冲突。
   - 常见误判：两个文件都能改同一字段或状态，后续修订会产生不可判定的 canonical meaning。
4. 八个行为合同章节内部一致。
   - 常见误判：单章节看似完整但章节之间冲突，实施者会选择自己更容易实现的一条解释。
5. 每个 promise/constraint 映射到 observable evidence：新 package 的每个 Journey step 是用户亲手做或亲自收到的事，有角色、入口类型、页面步的具名控件、表面、预期与承接，每条 Journey 有 `取证：` 行（Playwright 必须写测量类理由），涉及权限或数据范围的步骤有变体信息或“不适用”理由，每条规则有 Source、oracle 并指向已登记套件，safety 套件按风险声明或写明理由。
   - 常见误判：只写“已覆盖”而没有可观察证据，Gate 会把信心或邻近测试误当兑现证明。
   - 运行 `package check-spec --spec <repo-relative spec.md>` 并处理列出的每个章节：补带 Source 的规则，或列入“无需验收的章节”；再由 reviewer 对照 Spec 规则与 Rule Matrix 做一次独立覆盖核对，从“无需验收的章节”读起（遗漏藏在那里）。
6. blocking owner decision 与 ambiguity 为零。
   - 常见误判：把未决 owner decision 留到 Plan，Plan 就会被迫替 Spec 发明行为或数据合同。
7. 简约性与复用核对已通过：未无硬理由为单权限或单角色新造平行视图或平行发现接口；多入口操作已明确单一查询源与共享组件归属；新增 API/DTO/表已对照业务承诺排除多余 surface；分散式并发/幂等/权限约定已评估收口；独立审阅输出已附减法清单（无则写“无”）。
   - 常见误判：只查“漏了什么”而不反查“多造了什么”，会把本可在原入口按能力裁剪的需求固化成双轨页面与重复接口。

follow-up 更新直接沿用 initial approval。

若两个独立实施者仍可能因 Spec 留白而产生不同 API、data identity、permission、concurrency、recovery 或 public shape，Gate 必须 `BLOCKED`；Gate 可以发现明显漏分类，但不在此首次设计 DTO、CAS 或 persistence boundary。
   - 常见误判：把明显留白当成“实现时再决定”，会让两个 worker 各自选择不同的 API、identity 或 recovery 语义。

## 输出

返回初始 Spec Gate 结果（阻塞时给出准确缺口与恢复动作），或 follow-up 更新后的 `spec.md`、`contract-design.md` disposition、Acceptance evidence 与 planning readiness。汇报读 [Handoff](../req-align/references/handoff.md)。独立调用停在 Spec 结果；经 req-align 调用则返回原入口，由它检查生命周期和 planning 交接。
