# Impl-Package Skill 瘦身方案

目标：skill 只写节点内的判断标准、硬边界（一句话）和项目特有事实；流程顺序交给 CLI 的 `next`，机械检查交给脚本，通用工程素养交给模型。行号以 2026-12-16 磁盘内容为准，`--override` 口子视为已存在。

## 1. 总览

| 文档 | 当前 | 目标 | 主要手段 |
| --- | --- | --- | --- |
| `do-review/SKILL.md` | 22.1KB | 8KB | 删步骤复述（§1–§5）、删理由句，只留判断启发式与硬边界 |
| `dev-with-track/SKILL.md` | 17.8KB | 7KB | 删机械前置清单与命令细节、收口顺序归 dev-loop、claim 审计压成两行 |
| `impl-planning/SKILL.md` | 15.9KB | 7KB | 删字段清单（schema 已有）、删机械自检步骤、Ticket 拆分保留判据 |
| `dev-loop/SKILL.md` | 15.3KB | 6KB | 移走 mermaid 图、模式二压到"读 status → 选动作 → 执行" |
| `spec/SKILL.md` | 13.3KB | 7KB | 删模板/字段复述、Spec Gate 与 Preflight 去重 |
| `run-acceptance/SKILL.md` | 12.6KB | 8KB | 证据段去掉 CLI 已强制的规则，保留走查分工与判定 |
| `dispatcher/SKILL.md` | 9.6KB | 6KB | 删泛泛协作原则，保留四条执行原则与 receipt/return 边界 |
| `plan-review/SKILL.md` | 9.5KB | 5KB | 九维审查去掉"否则……"理由句，速查与触发表合一 |
| `backfill-stable-docs/SKILL.md` | 9.1KB | 未动 | 本轮不在主链，只修过期引用 |
| `principal-engineer/SKILL.md` | 7.8KB | 未动 | Owner 刚定 kickoff 不再用 PE，skill 自身独立保留 |
| `kickoff/SKILL.md` | 6.7KB | 4KB | 门禁说明改为指向 CLI 输出；吸收 req-align 路由 |
| `decision/SKILL.md` | 4.8KB | 4KB | 触发表保留，流程步骤压缩 |
| `req-align/SKILL.md` + references | 13.2KB | 0（合并） | 见第 7 节 |
| `impl-package/SKILL.md` | 3.4KB | 1.5KB | 只留入口表与"恢复先跑 status" |
| `references/impl-package-current-state.md` | 24.9KB | 12KB | 命令参数表改为指向 `--help`，删与 composition-contract 重复段 |
| `references/impl-package-composition-contract.md` | 13.3KB | 9KB | 只留权威边界与验收语义，命令归 current-state |
| `agents/review-track-*.md` ×4 | 15.4KB | 9KB | 四份共有的 leaf 合同抽到一处 |

合计主链文档约 210KB → 约 110KB（约 −48%）。

## 2. 模型能力已覆盖（删）

| 位置 | 内容 | 预计删减 |
| --- | --- | --- |
| `dev-with-track/SKILL.md` "Verify and Gate" 第 83–91 行 | claim 不能宽于 evidence 的 7 条清单（lint≠build、mock 不是真实 E2E、复用前对照 diff 等）。保留一句："完成声明只覆盖有 evidence 的范围；合入但未 Gate 报 `Integrated, gate open`。" | 1.8KB |
| `do-review/SKILL.md` §1–§4 每条末尾 | "这样……才能……""否则……"类理由句约 15 处 | 3KB |
| `plan-review/SKILL.md` "审查维度" 1–9 | 每维"否则……会在实施时才暴露"理由句；维度名本身足够 | 1.5KB |
| `dispatcher/SKILL.md` "并行、复用与恢复" | 续用前核对上下文、等待不等于换人等通用协作常识 | 1.5KB |
| `reviewer/SKILL.md` "执行" | 保持独立、不改业务文件、按严重度排序（leaf 定义与 brief 已说） | 0.6KB |
| `spec/SKILL.md` Spec Gate 第 7 条 | 简约性核对的泛泛要求（"排除多余 surface"），保留"独立审阅附减法清单"一句 | 0.5KB |
| `run-acceptance/SKILL.md` "证据" | 分层对应、证据配对、条件先成立等通用证据素养 | 1.5KB |
| `decision/SKILL.md` 流程第 2 步 | "说清客户要完成什么、今天卡在哪里"类通用需求分析 | 0.4KB |

## 3. 应做成确定性

| 位置 | 文档在要求什么 | 现状 | 处置 |
| --- | --- | --- | --- |
| `dev-with-track` 第 97–102 行 | `gate pass` 前的机械前置清单（comparisonHead、Track A reviewedHead、retired.json、export `--package`、satisfy `--expect`） | `gate preflight` 已全部列出并给修复命令 | 删，留"先跑 `gate preflight`"一句 |
| `dev-with-track` 第 99 行 | "登记证据会推进 HEAD，按顺序一气做完" | 未覆盖 | `gate pass --commit` 已能提交包目录；新增：`gate pass` 在 terminal_summary 的 comparisonHead 与 HEAD 只差包目录提交时自动接受（现已是非运行时漂移规则覆盖）→ 核实后删文档 |
| `dev-with-track` 第 101 行 | 仓库必须存在 `docs/implementations/retired.json` | 缺文件时 Gate 报错 | 改代码：缺文件视为 `{"packages": []}`，删文档 |
| `dev-with-track` 第 100 行 | ledger 在别的 worktree 时 export 要带 `--package` | 未覆盖 | 改代码：`export --apply` 缺省用当前工作目录所在包与 ledger 头 Package 比较，不一致时以当前 worktree 为准并提示；删文档 |
| `dev-with-track` 第 104 行 | 有 `journeyVariants` 时 gate pass 前确认变体核对已完成（runtime 不检查） | 未覆盖 | 新增 `journey-variant` evidence kind 或在 preflight 列为提醒项（非拒绝，可 override） |
| `impl-planning` 流程第 6 步 | 冻结前在临时目录试跑 `check-spec`/`init`/`validate` | 部分覆盖 | 新增 `package init --dry-run`，替代"临时仓试跑"；文档改一句 |
| `impl-planning` 输出与规则第 14 行 | riskSignals 非空必须 full-review | schema/loader 已拒绝 | 删文档复述，触发表保留一行 |
| `spec/SKILL.md` 设计与写入 1–2、9 | 模板与字段复述、跑 check-spec | schema + check-spec 已覆盖 | 删字段复述，保留"写完跑 `package check-spec`" |
| `do-review` §3 第 0 段 | `open` 各参数缺省值 | `review_rounds.py` 已按状态缺省并在 `next` 给出完整命令 | 删 |
| `do-review` §2 第 4 条 | 派发前跑 `verify-reviewer-skills.py` | 手动 | 改代码：`review_rounds.py open` 内调用校验；删文档 |
| `kickoff/SKILL.md` "门禁与熔断" | 门禁、收敛警告、轮次提醒的逐条说明 | CLI `advance`/`status` 已打印原因 | 删，留"按 `status` 输出推进" |
| `run-acceptance` "证据" 只追加、output/qa 位置 | 产物路径与收集规则 | `evidence collect-qa` 与 `evidence add` 已自动收集 | 删细节，留路径约定一句 |

## 4. 重复整合

| 规则 | 现出现位置 | 唯一所有者 | 其余处置 |
| --- | --- | --- | --- |
| 收口顺序（终审与走查可并行，落同一 HEAD） | dev-with-track 第 79 行、dev-loop "调度与验证节奏"、do-review §4、run-acceptance 收口 | `dev-with-track` "Verify and Gate" | 其余改一句链接 |
| Track B / Safety admission | do-review "判断启发式"、`references/review-topology.md`、dev-with-track 第 79/75 行、`agents/review-track-architecture.md` | `do-review/references/review-topology.md` | SKILL 与 agent 只留一句链接 |
| 触发条件表（surfaces/riskSignals → 产物） | decision、spec、plan-review 各一段，另在 `docs/workbench-design` 规格 §5 | 各 skill 只保留自己那一行（已是），删 spec 第 22 行"申报准确性"重复说明 | — |
| "只走脚本的动作"、派发前先读 status | dev-loop 模式二、dev-with-track 第 12 行、dispatcher | `dev-loop` | dev-with-track 第 12 行压成一句 |
| 派发声明 `impl-dispatch:` 格式 | dev-with-track 第 19 行、runtime-protocol、dispatcher | `runtime-protocol.md` | 其余一句链接 |
| formal review 触发的 material risk 七条 | dev-with-track 第 59–67 行、do-review Safety admission、plan-review 速查、safety-review | `do-review/references/review-topology.md`（与 Safety admission 合并成一张表） | dev-with-track 改链接 |
| 包生命周期、approval 复用 | req-align `package-lifecycle.md`、composition-contract §4、impl-planning 完成条件末段、plan-review 首段 | `composition-contract` §4 | 其余删 |
| Handoff 汇报格式 | req-align `handoff.md`、decision/spec 输出段、kickoff ready 原则、`$handoff` skill | `kickoff` ready 原则 | handoff.md 删，decision/spec 输出段一句 |
| 命令参数说明 | current-state "命令" 节、各 SKILL 内联参数 | CLI `--help` | current-state 只留命令名与一行用途 |
| review leaf 合同（只读、写指定报告、不调 do-review） | `agents/review-track-*.md` ×4、do-review 第 15 行、`references/subagent-briefs.md` | `subagent-briefs.md` 的 common block | 四个 agent 只留各自 track 的 skill 路径与关注点 |

预计合计删减约 15KB。

## 5. 流程步骤写进了 skill（删，只留判断）

| 位置 | 内容 | 保留 |
| --- | --- | --- |
| `do-review/SKILL.md` §1–§5 | ReviewRun 建立、拓扑解析、派发、归并、汇报的逐步序列，与 `review_rounds.py status` 的 `next` 重复 | Gate 0 的"不可自行降级、每轨恰好一个 leaf"；判断启发式（去重、分级、收敛口径、Track C 合同缺口） |
| `dev-loop/SKILL.md` "主链" mermaid（约 70 行）与"执行循环" | 主线图与审阅子流程图 | 图移到 `references/` 或只留在看板；执行循环压成三句 |
| `impl-planning/SKILL.md` 流程 1–8 | 读文件 → backstop → 写 → 试跑 → review → init → 交接 | 只留 admission backstop 判据、walking skeleton 与依赖类型判据 |
| `kickoff/SKILL.md` "命令" 节 | 8 步命令示例 | 留 `status` 一行，其余由 CLI 输出 |
| `req-align/SKILL.md` 第 10–20 行 | 判断影响 → 定位包 → 执行阶段 → 交接 | 见第 7 节合并 |
| `dev-with-track` "Journey 验收" 第 47–53 行 | 登记步骤、carry-forward 命令写法、amendment add/supersede/withdraw 操作序列 | 留"每次合入后走到最远一步并立即登记；合同修订改变用户可见结果时先 amendment add"两句 |

预计合计删减约 25KB。

## 6. 过期内容

| 位置 | 问题 | 处置 |
| --- | --- | --- |
| `dev-with-track/SKILL.md` 第 102 行 | "`ticket satisfy` 需带 `--expect`"，现已可省略 | 删 |
| `dev-with-track/SKILL.md` 第 36 行 | "偏离建议使用 `escape` 记录理由"，现应统一用 `--override` | 改 |
| `do-review/SKILL.md` Gate 0 第 3 条 | "授权精确命名的 degraded 单 session 列表"口头流程 | override 线已改则核对，未改则改为 `--override` |
| `dev-with-track` 第 12 行 | 引用"dev-loop 模式二的只走脚本的动作与调度与验证节奏"，dev-loop 已删 agent/batch/config | 改链接 |
| `impl-package/SKILL.md` 第 33 行 | "对应 impl-package 0.4.4" 版本标注 | 删（版本号由插件清单维护） |
| `plan-review/SKILL.md` 第 34 行 | Ticket `batchEstimate` 速查条目已由 schema 必填 | 删 |
| `run-acceptance` 中 `取证：` 行、`### Journey 变体` 等 3.6 措辞（如残留） | 3.7 已改为 `evidence.mode` 与 `journeyVariants[]` | grep 修正 |

## 7. 整个合并或删除

| 对象 | 建议 | 理由 |
| --- | --- | --- |
| `req-align` | 合并：路由表并入 kickoff `align` 阶段原则；no-contract fast path 与影响分类一句并入 decision；`package-lifecycle.md` 并入 composition-contract §4；`handoff.md` 删 | 它只做路由与交接，kickoff 已编排阶段，三份 reference 都与他处重复 |
| `review-code-by-spec` | 保留但瘦身：它是 Track C 的 skill 本体，`agents/review-track-spec.md` 只指向它 | 是独立审查能力，非重复；重复的是 agent 包装 |
| `impl-package` 入口页 | 保留 1.5KB | 插件需要一个可发现的入口；删掉阶段表"按需工具"列 |
| `dev-loop` 模式一（普通任务 5 步闭环） | 拆出为独立小节或独立 skill，与实施包解耦 | 两种场景混在一个 description 里，触发不清；模式一是个人协作习惯，不属于 impl-package |
| `principal-engineer` 的 resident-mode reference | 删 | kickoff 已不登记常驻 PE |

## 8. 需新增的确定性检查

| 命令 | 检查内容 | 拒绝 / 提醒 |
| --- | --- | --- |
| `gate pass` / `gate preflight` | 缺 `retired.json` 视为空列表 | 去掉一个拒绝 |
| `review_rounds.py export --apply` | ledger 头 Package 与当前 worktree 包不一致时以当前为准 | 提醒 |
| `review_rounds.py open` | 内置 reviewer skill 路径校验 | 拒绝（格式类） |
| `package init --dry-run` | 不写文件跑完 init 全部校验 | 只读 |
| `gate preflight` | `journeyVariants[]` 存在且无变体走查记录 | 提醒（可 override） |

## 9. 执行分工（写集不重叠，可并行）

| 线 | 写集 | 完成标准 |
| --- | --- | --- |
| W1 审阅 | `do-review/**`（SKILL、references）、`agents/*.md`、`review-code-by-spec`、`safety-review`、`reviewer` | do-review ≤8KB；Track B/Safety admission 只在 review-topology；leaf 合同只在 subagent-briefs |
| W2 实施 | `dev-with-track/**`、`dev-loop/SKILL.md`、`dispatcher/SKILL.md`、`run-acceptance/SKILL.md` | 收口顺序只在 dev-with-track；无机械前置清单；dev-loop 无 mermaid |
| W3 设计与计划 | `decision`、`spec`、`impl-planning`、`plan-review`、`req-align`（删）、`kickoff`、`impl-package` 入口 | req-align 删除且全仓无死链；各 skill 只留自己的触发表行 |
| W4 参考与代码 | `references/impl-package-current-state.md`、`composition-contract.md`、第 8 节 4 项代码检查及测试 | 参考文档无重复；新检查各有一条测试 |

统一验收：skill validator 全过；`python -m pytest tests skills/kickoff/tests skills/dev-loop/tests plugin-marketplace/plugins/impl-package/skills/do-review/tests -q` 全绿；断言旧措辞的文档合同测试直接删除；全仓 grep 无指向已删文件或已删章节的链接。

## 10. 风险与先观察

- **do-review 删步骤序列**：模型可能漏掉"每轨恰好一个 leaf""closure 不能替代 terminal-final"。这两条留在 Gate 0 和判断启发式里，不删。
- **dev-with-track 删 claim 审计清单**：最可能退化的是把"已合入"报成"完成"。保留一句 `Integrated, gate open`。
- **req-align 合并**：follow-up 改方向和 spec-only 两条路由要在 kickoff 和 decision 里各有一句，否则 follow-up 会被当成 initial 重跑 Decision Gate。
- **spec 的动作模型、不变量、可恢复性检查**（Preflight 第 3 条）不属于常识，保留全文；这是本轮唯一不压缩的大段。
- 建议用第一个真实 3.7 包观察：审阅轮次是否按 `next` 走、收口时是否先跑 preflight、follow-up 路由是否正确。
