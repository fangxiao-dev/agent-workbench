---
name: impl-planning
description: 当已有批准的 Decision/Spec，需要创建 initial/patch plan、执行策略或验证计划时使用；当已批准 plan 判定需要至少两个独立跟踪 acceptance 结论的交付切片时也使用（合并原 to-tickets）；只创建 Plan/Ticket 合同，不维护长期行为合同、Task 或运行状态。
---

# Impl Planning（含 Ticket 拆分）

为一个 implementation attempt 创建简洁、可执行的 plan，并把验收拆成可独立验收的 Ticket 合同；先读 `../../references/impl-package-composition-contract.md`，需要为 material seam 选择验证层级时再读 `../../references/progressive-system-evidence.md`。Plan 的语义、Coverage、执行策略、Planned Verification 与 Ticket 语义由本 Skill 与主 thread 拥有，主 thread 直接写入并验证 Plan/Ticket 合同文件；runtime state 通过语义 CLI 更新。D/S gate 已通过才继续。

## 输出与规则

- initial 写 `plan.yaml`，patch 写 `<attempt-id>.patch-plan.yaml`，结构按 `../../references/schemas/3.7/plan.schema.json` 与 [Plan Template](assets/templates/plan.yaml)：`attemptId`、`releaseOrder`、`predecessors[]`、`summary`、`schedule[]`、`harness`（`setup/precheck/cleanup/isolation/firstVisibleStep`）、`globalExecutionBoundary`、`plannedVerification[]`、`additionalGateCriteria[]` 与 `bundleReview`。
- Ticket 写在 `tickets/<slug>.yaml`，结构按 `../../references/schemas/3.7/ticket.schema.json` 与 [Ticket Template](assets/templates/tickets/slug.yaml)；`id` 是稳定主键，`attemptId` 匹配所属 Attempt，`publicationStatus` 由本 Skill 写成 `draft`，只由 `package init` 翻转。
- plan candidate 冻结后必须调用 `/impl-package:plan-review`：`package.yaml` 的 `assessment.riskSignals` 非空时 `bundleReview.mode` 必须为 `full-review`，为空时才可 `bundle-admission`；主 thread 不自拟评审简报、不自派通用评审代替；未调用不得请求 owner approval，也不得 `package init`。审阅 verdict 与 owner approval 写入 `plan.yaml.bundleReview`（`result`、`ownerApproval.status/statement/commit`）。
- Plan 直接引用当前 `decision.md` / `spec.md` 路径；D/S/P 仅为可选旧别名，不要求因普通编辑升级；所有文件/evidence 引用使用仓库相对路径。Plan 不复制 Decision/Spec contract ensemble、Ticket 状态或通用 checklist，新 plan 不建立 Task 状态轴；只有 Ticket 能减少验收歧义时才 earned；Plan 不复制 Decision/Spec 约束到 Ticket 的映射、Ticket 的建设内容或逐项验证细节——这些属于 Ticket；Plan 只保留跨 Ticket 才存在的调度、共享资源、全局边界与 Final Gate 判据。
- Plan/Ticket 是供 LLM 编辑、由 schema 与 `package_model` 校验的合同文件，不提供逐字段 CLI 写入器；写完运行 `package check-spec` 与 `package validate`（有 state 时）。

## 流程

1. initial 读取已批准 Decision、`decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、存在时的 `contract-design.yaml` 及当前代码/测试事实，确认 D/S gate 已通过；同一 package 的 patch/update 沿用 initial bundle approval。写 Plan 首稿前同步核实四项现实：改 Schema 非空列或约束时排查全部既有写入方并纳入前置票；核实项目门禁与 Harness 的真实 CLI 参数/隔离标志与套件路径解析（不猜命令、不写通配符套件名；`acceptance.yaml` 的 Required Suites `entry` 必须是具体路径，且符合项目门禁对各参数的限制，例如 KaiSpan 的 `test:gate --package` 只收包名、`--spec` 只收 apps/api、packages/db 的 `*.integration.spec.ts`，web spec 另行登记）；改 API/DTO 时明确 OpenAPI/客户端同步归属；用 `git merge-base` 核准干净基线分支。
2. 在创建或更新 Plan，或更新 state 前执行 admission backstop：若下一步仍需决定可观察行为、data identity、permission、concurrency、recovery 或 public shape，或 contract surface 命中 Spec 动作模型触发条件（同一状态被多个 operation 写入、终态下仍允许执行，或幂等键 / CAS / 版本号、替换 / 撤回 / 恢复、跨存储提交、声明值 vs 检测值等常见形态）但 Spec 没有动作、不变量与可恢复性，或新增独立权限/前端灰显阻断缺少“导航 → 动作 → 零越权”闭环或服务端结构化判定字段，或新 package 的 Spec 缺 `acceptance.yaml` 的 journeys、rules 或 suites（套件清单是合同，Plan 不补造），停止 planning，明确缺失合同并路由 `/impl-package:req-align` 重新确认当前 Spec；不得创建或更新 Plan/state，也不得在 Plan 中补第二套 DTO/schema。
3. 判断是 initial 还是 patch；patch 只描述相对上次 terminal gate 的实际 delta。
4. 在 Ticket 拆分子流程中，把每个 Decision/Spec 约束映射到具体 Ticket 的 `contractReferences` 与 `acceptanceCriteria`，并把 Journey step 与套件归属写进 Ticket 的 `coverage`；Ticket 自身承载建设内容、逐项 evidence 与 Coverage。Plan 只提炼跨 Ticket 的实施与接线安排、typed dependency、共享资源、全局执行边界与 Planned Verification。
   - 并行判断：先核实真实 caller、复用入口、依赖产物、接线条件和验证可行性；结合冻结合同与当前资源，只提前开展能独立实施并验证的工作。
   - walking skeleton：首张 Ticket 排成窄而完整，尽早让第一个用户可见的 Journey step 可走通（API 预演可以先行，但该 step 要在页面上走通才计入 reach）；harness 只建设第一条窄路径需要的部分，优先复用现有登录、fixture 和测试入口，不先膨胀成基础设施 Ticket。Plan 在 `harness.firstVisibleStep` 声明第一个可见 step 由哪张 Ticket 承担（`step` 必须引用 `acceptance.yaml` 中 `entryType = page | file` 的 step，`ticketId` 必须引用当前 Attempt 的 Ticket）。Journey 的取证方式由 `acceptance.yaml` 的 `journeys[].evidence.mode` 决定，Plan 不另定也不改。harness 的命令来自项目 QA 入口，性质与命令来源见 `validation-harness`。
   - 按整票真实阻塞选择 `blockingDependencies[].kind` 的 `implementation / acceptance / release`：默认 `acceptance`；只有下游没有上游产物就无法实现、也无法做 child-local 验证时才写 `implementation`，并在 `note` 写清该产物是什么；票内等待写成接线条件；只记录会改变安排的交接产物及其验证，不预列完整 baby-step 队列，派发、步骤大小、worker 方法与资源隔离交给 `$dispatcher`。
5. 执行本 Skill 的“Ticket 拆分”子流程，按模板写 `tickets/<slug>.yaml`。
6. 初始 bundle 冻结 plan candidate 前先运行 `package check-spec`，并在隔离临时目录/临时仓试跑 `package init` 与 `package validate`（不污染工作区状态），清零 schema、交叉引用、章节覆盖与机械错误（项目若有 Required Suites 门禁解析入口，如 KaiSpan 的 gate-suites `parseRequiredSuites`，此时一并跑一次，别留给 plan-review 逐条纠正）；冻结 plan candidate 后再调用 `/impl-package:plan-review` 的 `bundle-admission`（`riskSignals` 非空时直接 `full-review`）；返回 `full-review` 时继续同一 skill 的完整审查（按 `plan-review/references/subagent-prompts.md` 并行派三位独立评审），处理 material findings，并联合校验 coverage、typed dependency、ownership、证据可行性、Gate 边界与集成顺序，然后把 verdict 与一次完整 bundle approval 写入 `plan.yaml.bundleReview`。
7. 获批后，主 thread 使用当前已加载插件的 `impl_package_state.py` 语义 CLI 执行 `package init --attempt <id> --plan <repo-relative-plan>`（校验并发布当前 Attempt 的 Ticket YAML 为 `approved`、初始化 state 与 contract baseline），再执行 `package validate`。插件根目录以当前已加载 skill 所属的插件根目录为准，不假设 workbench 仓库路径或宿主缓存路径。
8. 交给 `$dev-loop`：执行从 `dev-loop status` 开始，按其列出的可行动作推进；业务裁决、Evidence 与 Gate 仍由 `/impl-package:dev-with-track` 判断。

状态写入走语义 CLI，被拒就按错误信息处理。主 thread 写 Plan/Ticket 并执行 `package init`/`package validate`；completion evidence audit 归 `dev-with-track` 的 Verify and Gate。初始 bundle approval 的复用规则以 Composition Contract 为准。

## Ticket 拆分

Ticket 放在 package 固定的 `tickets/` 目录，文件名为 `<slug>.yaml`，可排序且稳定。

本 Skill 拥有 Ticket 的纵向切片、AC、contract references 和 typed dependency 语义；主 thread 直接写入并验证 Ticket YAML，运行时 state 由主 thread 直接通过语义 CLI 更新。

1. **切分纵向交付**：按可独立验收的纵向交付切片拆分，不按文件、层或 worker 拆分。拆分判据是“这张 Ticket 启用某个 Journey step，或负责某个已登记的套件”；harness、migration、加固类 Ticket 因负责套件而合法，不因层次相近强行合票。读模型接线、后端算法、加字段、补测试并入它所服务的 step 或套件。尾票不负责生成进度或 Gate 记录（避免与 Final Gate 循环依赖）；长期规则分册修改归入对应业务票第 1 批，尾票只做一致性核对。每张 Ticket 的 `batchEstimate` 写 `batches`、`rationale` 与 `cutPoints[]`：`batches > 1` 时 `cutPoints[]` 必填非空，切点是能单独跑通测试的位置；批次的实际切法、交接文件与检查点由执行阶段按第一批的实际粒度决定。判断方式：一个执行者一次上下文能否完成实现并自证（例如新建多个组件并新建套件、大文件要先补特征测试再改行为、跨前后端或多个模块时偏大）；偏大由 plan-review 要求拆分，schema 负责必填。
2. **登记 Ticket 合同**：每个 Ticket YAML 写 `id`、`attemptId`、`title`、`publicationStatus: draft`、`scope`、`batchEstimate`、`contractReferences`、`acceptanceCriteria`、`arrivalPaths`、`coverage` 与 `blockingDependencies`；运行时验收状态只写入 `.impl-package/state.json`。建设内容要改既有代码时，先排“补特征测试固定现状 → 单独一次只搬不改提交（`git diff --color-moved` 核对纯移动）→ 在新位置改行为”，三步写进同一张 Ticket，不拆票。
3. **标记到达路径**：跨模块 AC 的到达路径写在 `arrivalPaths[]`：`entry`、`nodes[]`（每项 `kind: EXISTS | NEW` 与裸标识符 `symbol`）与 `arrival`；`EXISTS` 表示 comparison commit 上先找到的标识符，`NEW` 表示本包将新建的标识符。AC 文字里出现两个以上模块/边界的名字时为必填（缺失时 `package validate` 返回 finding `ticket-arrival-path-absent`）。Plan 的 `predecessors[]` 显式写仓库相对 package 目录，供查找与 review 使用。
4. **单独赚取 UI 形状验收**：当交付面包含实质 UI，且“形状对不对”本身构成独立验收结论时，把“UI 落进目标 app”单独 earn 一个 Ticket，排在接线 Ticket 之前，以 fixture 在真实 app shell 内验收且不依赖后端；这看似与“不按文件、层或 worker 拆分”冲突，但仍符合“只有 Ticket 能减少验收歧义时才 earned”，因为要观察真实渲染状态而非靠 mock 通过，是独立的纵向验收切片。AC 写可观察的渲染状态与组件复用事实而非“UI 已实现”：目标组件/样式系统在真实 app shell 内渲染，恰好一个 surface 组件同时被 fixture 入口与将来的真实入口引用，状态模型作为目标模块内独立模块并有 focused test，fixture 覆盖正常/缺失/冲突/失败/部分成功且逐状态可达可截图、无后端副作用，验收者按 `run-acceptance` 逐状态走查截图、主控核对截图后判定（AC 不写成 Owner 走查；确需 Owner 本人确认的状态才单列为待 Owner 项）。
5. **限定合同引用**：每个 Ticket 的 `contractReferences[]` 每项写 `file`、`note`，按文件使用对应定位字段：`spec.md` 或 `decision.md` 写 `section`（章节引用，解析到具体一级或二级标题），不写 `entryPoint`；`contract-design.yaml` 必须写 `entryPoint`（命中该文件中某个对象 ID，如 Operation / persistence model / seam / read model），不写 `section`。不得只停在文件级或使用行号。Ticket 只引用其建设内容与 AC 实际依赖的章节或对象。Ticket AC 只写执行所需的 scenario 与 oracle；算法分档、tie-break、状态规则等已有可观察语义从 Decision/Spec 对应章节或 `acceptance.yaml` 的规则引用。
6. **绑定 evidence 与覆盖检查**：`acceptanceCriteria[].evidence` 说明验证入口或 owner，不复制通用 checklist；`acceptanceCriteria[].rules[]` 引用 `acceptance.yaml` 的 rule ID。与当前 plan/spec 检查 coverage：`coverage.journeySteps[]` 与 `coverage.suites[]` 不得同时为空；每个 step 与每个 `scope=ticket` 套件至少被一张 Ticket 认领；没有既无 step 也无套件的 Ticket；Spec Rule Matrix 的每一行都落到某张 Ticket 的 AC，逐行对照，不只按套件认领推断；核对重叠、依赖、section-level contract references 和 AC feasibility。命中 DB 约束/触发器、并发原子性或破坏性迁移/停写脚本等风险信号时，直接将真库实测、双连接并发/故障回滚、中断按幂等键续跑及双形态证据写进对应 Ticket AC。Spec 章节发生变化时，扫描引用该章节的全部 Ticket 并标为受影响，覆盖检查以完整集合为准。
7. **准备 Ticket 状态**：初始 bundle 获批后由 `package init` 把当前 Attempt 的 Ticket 从 `draft` 翻为 `approved` 并以 `PENDING` 写入 state；LLM 不手改 `publicationStatus`，也不手写 state。Ticket 规则见 Composition Contract。
8. **保持安全下限与受影响范围**：tenant、RBAC、privacy、幂等和数据完整性由 `acceptance.yaml` 的包级 safety 套件承担，负责它的 Ticket 在 `coverage.suites[]` 认领，不逐票复制；早期路径可以窄，但属性不薄。`coverage.requiredReview.required` 命中 `dev-with-track` 的 material risk 时写 `true` 并填写非空 `reason`，否则 `false` 且 `reason` 写 `none` 或理由。Plan 变化时只将实际受影响 Ticket 设为 `NEEDS-REVALIDATION`。
9. **限制发布后的投影**：Ticket 不承载 Phase、Next、worker、implementation progress 或 runtime acceptance projection；语义变化使受影响 Ticket 回到重验流程。新合同使用 `RETIRED` 统一表示 waived/superseded，并要求记录对应 disposition。

## 完成条件

- plan 与 Decision/Spec 语义一致，无 `TBD` blocker；
- 全部 active 约束都能在某个 Ticket 的 `contractReferences` 与 AC 中定位（无遗漏、无重复认领），每个 Journey step 与 ticket 级套件都被某张 Ticket 的 `coverage` 认领；跨 Ticket 的 Planned Verification 可执行且有 owner，第一个用户可见 step 的到达时机已写明；
- 新 package 的 Ticket 存在并与当前 Attempt 一致，每张 Ticket 都填写了 `batchEstimate`；
- 初始 bundle 已经 `/impl-package:plan-review` 的 `bundle-admission`（`riskSignals` 非空时 `full-review`）并取得 owner approval，`plan.yaml.bundleReview` 记录 verdict 与 approval；后续 patch 直接沿用该 approval；
- `state.json` 已初始化并通过 validate；
- owner 能从汇报直接判断能否进入执行。

初始 approval 后，同一 package 的 plan、contract、state、evidence 和 execution 更新直接继续；review 结果写入现有记录并沿用该 approval。
