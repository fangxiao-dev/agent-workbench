# pstack 借鉴与现有 Skill 设计对齐

日期：2026-12-13  
状态：原对齐方案及主控使用理由。当前实现入口见文末；本机宿主是否已更新以安装态为准。

## 目标与边界

结合 pstack 的方法，补强需求设计、架构判断、验证与经验反思，同时保留现有 skill 的职责和用户已经依赖的行为。优先吸收可复用的方法，避免把每条原则变成独立的 skill 或固定门槛。

上游参考为 [Cursor pstack 固定版本](https://github.com/cursor/plugins/tree/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack)。正式引入前仍需完成第三方来源、许可、依赖与宿主适配审查；本文件不表示已经安装。实现需要单独对齐并获得批准。

## 已确认的选择

### 需要的独立入口

| 入口 | 意图与方向 |
| --- | --- |
| `in-your-own-words` | 按请求复述目标与待解决的问题，保留极简入口。 |
| `sharpen` | 深化并重写任务，辨明原始材料、方法与独立判断结果的证据；不隐含执行重写后的任务。 |
| `reframe` | 从原始材料辨认问题、介绍专业概念和相邻领域视角，再重述问题。上游固定数量和研究开销是否调整，留待设计。 |
| `how` | 从代码和运行路径解释系统怎么运作。保留现有宿主中可行的只读调查与结果综合方式。 |
| `typescript-best-practices` | 提供 TypeScript 类型、边界和状态设计指导。先修订上游存在的绝对化规则与错误示例，并处理其原则依赖，不直接把所有建议变成硬约束。 |
| `write-technical-for-human` | 以 pstack `technical-writing` 为基础，给人写技术内容；与面向 agent 指令的 `writing-for-agents` 各司其职。名称由 Owner 指定。 |
| `reflect` | 保留独立入口，用于反思对话中的纠正、遗漏和工作方式，并研究如何改进 skill 或协作。吸收 `automate-me` 中从多次工作识别稳定偏好的能力。 |
| `attack-the-premise` | 保留独立入口，也作为 `principal-engineer` 可按需使用的工具；关注共同前提、实际证据以及更靠近根部的替代方案。 |

**主控使用理由**。同一条规则的修复反复卡在同一个审阅判断时，优先调用 `attack-the-premise`。把历次改法共同依赖的前提写成一句话，再找一组能推翻它的对照场景。银行对账里，取消草稿时「只恢复原部分付款组」和「恢复原组并释放新增成员」曾分别出现误提示和漏提示。并列检查两条路径，就能把注意力提前放到操作完成后有没有新增可匹配来源。已有业务决定仍是判断提示是否正确的依据。 [上游 `attack-the-premise`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/principle-attack-the-premise/SKILL.md)

`sharpen` 适合在问题还只描述界面现象时按需调用。比如讨论「纯退款组汇总取绝对值」，先用原型、代表性金额和差额结果说明需要解决的阅读问题，再写清可验证的展示行为与需要 Owner 选择的部分。 [上游 `sharpen`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/sharpen/SKILL.md)

现有 `plain-language` 和 `wait-what` 继续承担通俗表达；不为 `bro` 另设入口。`unslop` 的自然表达方法可作为写作参考，不机械搬运英语禁词和标点规则。

### 两种教学分别命名

- 现有 `teach` 改名为 `lets-study`，继续承担跨会话的学习目标、课程、练习和学习记录。
- pstack `teach` 另设入口并命名为 `why-this`，面向解释一次代码改动或子系统，按需讲清“是什么、怎么运作、为什么”。它组合运行机制与设计原因的调查，区分事实和推测；解释运行机制时按需复用独立的 `how`。
- 新旧教学能力用途不同，不用上游内容覆盖原有学习工作区。实现时处理注册、元数据、链接、调用和上游 `why`、`unslop` 等依赖；具体复用方式待定。

**主控使用理由**。交接匹配队列时，可以用 `how` 顺着代码讲清「确认流水单、排队、读取快照、更新提示」，需要解释为什么账单入池只提示时，再用 `why-this` 带上当时的决策依据。接手的人据此区分运行机制和产品取舍。 [上游 `how`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/how/SKILL.md) · [上游 `teach`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/teach/SKILL.md)

### 一个架构 Skill，两种用途

Owner 确认：将 pstack `architect` 的设计用途和现有 `impl-package:architecture-review` 的审阅用途做成名为 `architecture` 的 skill 的不同 mode，共享适用的架构原则。

- **设计 mode**：基于需求和现状提出对象、职责、状态、接口与可行方案，比较每份状态由谁拥有、调用方需要理解什么，以及是否存在重复路径。按问题复杂度决定方案数量，不把“两个方案”变成每次必做的形式。
- **审阅 mode**：核实已有系统、设计或变更的架构是否兑现承诺；保留现有的证据状态、适用范围、风险判断和审查职责。
- **共享原则**：状态和规则的归属、单一事实来源、用户体验、接口与模块边界、阅读负担和可恢复性等，按问题选择使用。
- **两种结论不混用**：设计候选是待选择的方向；审阅结论需要匹配对象的证据。共享原则不意味着设计阶段要套用生产就绪审查的完整流程。

Owner 确认 `architecture` 留在 `impl-package` 插件内。现有架构审阅已登记在 `do-review` 的 reviewer registry 中，并由 `review-track-architecture` 调用 Package checkpoint；设计 mode 的加入不能改变该审阅轨的职责或独立性。重命名时需同步 registry、agent、插件配置、调用方和测试等实际引用，兼容路径按真实需求决定。

### 改进 `validation-harness`

Owner 已确认：让 agent 搭建验收环境时**优先发现、复用和维护已有 harness**，避免为每次任务新建一套。顺序是先找已有入口，能用就用，不够就在原处补，确实不适合才新建。可重放、隔离、前置检查、新鲜对象、清理和证据仍是既有保障；双跑频率不是本次讨论的重点。

- 开工先寻找项目已有的 QA 入口、启动和种子脚本、fixture、验证说明，以及由这些入口指向的项目专属 harness；沿现有项目文档和调用路径核对它们是否适用于本次场景。
- 能直接用就复用；入口过期或缺少一条路径时，优先更新原有入口及其相关脚本、数据和说明，让后续工作也能复用。
- 确实无法复用时说明具体缺口，在现有约定和 owner 下补最小入口；只有已有承载方式确实不适合时才另建，并说清新旧职责。
- 新增或修改后走一条真实代表路径，核对准备、操作、结果和清理，避免只补文档；需要更多验证时沿用现有验证要求。
- 项目变化后按受影响功能维护原入口，区分说明过期、验证工具问题和产品缺陷。必要时在现有 QA 入口维护简洁索引，帮助下次 agent 找到入口，不默认新建 skill 或固定目录。
- 验收路径继续交给 `run-acceptance` 等既有 owner；harness 负责让路径可准备、可重放、可观察。

具体落点应先检查现有 `validation-harness` 与项目 QA 入口，优先把发现、复用、维护做成原有流程中的步骤或可靠入口，不额外制造门槛或平行记录。

**主控使用理由**。银行对账走查曾遇到账套检查认错字段和上轮清理残留，两次都要重新准备验收环境。借鉴 pstack 的 `Doctor`，优先在已有预检入口确认受验版本、端口归属和本次场景前置条件。环境发生异常后，先复查异常涉及的条件，再判断是说明过期、验证工具缺口还是产品缺陷。改动这个入口时，选一条代表旅程验证准备、操作和清理，并确认清理后仍能找到证据。 [上游验收入口设计](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/create-verification-skill/SKILL.md) · [上游维护方法](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/maintain-verification-skill/SKILL.md)

### `reflect` 吸收 `automate-me`

反思本次工作与识别长期习惯共用一个入口，但对象和写入位置分开：

- **本次反思**：找用户纠正、遗漏、误判、重复询问、skill 未触发等具体证据，提出可执行的改进。
- **长期偏好**：对多次出现的协作模式做归纳；一次性的任务要求不自动升级为长期规则。对话材料的访问范围、用户确认与落点遵循当前宿主和仓库规则。
- **改进落点**：实践经验交现有经验维护 owner；skill 改动交 skill 维护流程；可机械验证的要求优先考虑落到已有工具或验收入口。避免由 reflect 新建一份与现有记忆、skill 或项目文档竞争的权威副本。

**主控使用理由**。先回读当时已用的 skill，区分指导缺失和执行遗漏。银行对账走查已经有「走完立即登记」的要求，证据晚登仍让影响分析一度无法判断哪些旅程可以沿用。复盘应定位遗漏发生在哪个动作，并把能自动检查的部分交给既有工具。当次的协作纠正当次就执行，归纳成长期默认时再核对多次工作的证据。 [上游 `reflect`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/reflect/SKILL.md) · [上游 `automate-me`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/automate-me/SKILL.md)

### `deterministic-it`：轻量化指令治理

Owner 确认以 `deterministic-it` 命名，作为可独立调用的入口，借鉴 pstack `no-prose` 的轻量审查思路。这是对 agent 指令和工作机制的精简与治理，不是文字润色或技术写作：检查 AGENTS.md、skill 等指令中的重复事实、可机械检查的要求与必须保留的判断指导。优先复用现有检查；若增加机械检查，先证明它能识别违例，再决定是否删除重复说明。

不默认要求多轮消融、跨模型盲测、全仓扫描或按文本长度裁决。安全、运行和用户偏好等仍需人或 agent 判断的指导应保留；删减以实际可靠性与上下文成本为依据。其他指令维护流程也可以按需调用这一入口。

**主控使用理由**。包收口后新增的 `evidence from-walkthrough` 降低逐步登记的成本，冻结记录和 Gate preflight 分别让版本漂移与证据缺口可见。以后遇到同类遗漏，先找已有工具能否接住。新增检查至少拿一个实际违例验证拒绝结果，再决定哪些重复提醒可以删。影响范围和沿用理由仍由主控判断。 [上游 `no-prose`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/no-prose/SKILL.md) · [收口工具改动](https://github.com/fangxiao-dev/agent-workbench/pull/52)

## Decision 与 Spec 拆分

Owner 提出将现有 `req-align` 拆成独立的 Decision 和 Spec，把需求对齐作为 Decision 写作的参考，并确认保留薄入口负责阶段路由与衔接。两个独立入口命名为 `/impl-package:decision` 和 `/impl-package:spec`；原 `req-align` 继续承接 `kickoff`。

| 节点 | 主要职责 | 交付与边界 |
| --- | --- | --- |
| Decision | 理解客户要解决的问题，对齐业务目标、范围、关键未知与选项，选择方向并说明取舍。需求对齐方法按需作为 Decision 工作参考。 | 产出方向与业务承诺，按现有轻量或正式路径记录；不替 Spec 定义所有行为细节。 |
| Spec | 基于适用的方向决策，设计对象、行为、状态、权限、错误、恢复及验收合同。 | 产出可供实施的行为合同及必要的精确接口与数据合同；遇到影响方向的未知时回到 Decision 或 Owner。 |
| 薄入口 | 判断是否有合同影响、是否需要 Decision、Spec 或两者，识别已有 package 和可复用的合同，处理 follow-up 并交给 planning。 | 保留薄入口承接阶段衔接和生命周期，不拥有第二份业务决策或合同；与现有入口的命名和迁移方式待定。 |

需求对齐不是只发生在写 Decision 文档时：Decision 中梳理目标与方向，Spec 中仍需澄清状态、操作和验收语义。架构设计与领域建模按需为两者提供方法，不代替它们拥有产品承诺。发现会改变方向的问题应回到相应决策，而不是在 Spec 或计划中自行补出业务选择。

例如“发票要能撤回”：Decision 讨论客户为何需要、谁有权撤回以及业务范围；Spec 关闭哪些状态能撤回、撤回后的结果与恢复、重复操作和验收。两阶段可独立调用，但 Spec 需要适用的已确认方向，不强制每次都新建正式 Decision 文档。

现有 `req-align` 还负责 no-contract fast path、initial/follow-up 路由、package 生命周期、产物归属及下游交接。拆分实施前需要盘点这些职责、脚本和调用方，明确薄入口与阶段节点各自的新 owner，以及原入口和历史路径如何处理；不要仅移动两个 sub-skill 后遗失既有行为。`kickoff` 仍可编排完整流程，不取代单独可用的薄入口。

## 需求设计：从客户与对象出发

### 客户体验与第一性原理

在需求阶段先理解客户要完成什么、成功时会看到什么、当前痛点和约束，再判断系统要承担的责任及可行范围。已有系统能力是重要事实，但不应自动成为唯一的产品选项；保护用户今天已经依赖的有效行为。

Decision 节点拥有方向和业务承诺，Spec 节点拥有可观察行为和合同；拆分前这两项职责仍由 `req-align` 管理。架构设计与领域建模提供按需视角，不另造平行的产品合同或固定 Gate。`principal-engineer` 继续提供独立取舍意见。

### 发现隐藏的状态机

用户希望从方案或当前设计对象里发现隐藏状态机，而不是只沿着某一条实现路径向上、向下打补丁。方法方向：

1. 找到真实业务对象及其身份，例如一张发票、一次审批、一份建议；识别不同页面、动作或系统是否都在谈同一个对象。
2. 比较同一对象在不同场景中“用户能做什么、系统允许什么、看到什么结果”是否变化；区分真正的业务状态、外部条件和仅用于展示的标签。
3. 对有意义的变化梳理触发动作、状态前后、规则归属、失败和恢复；检查不同入口是否各自维护了互相冲突的判定。
4. 只在确实有状态行为或重要取舍时深化成状态图、动作表或不变量；简单对象保留简短说明，不要求为每个名词建状态机。
5. 设计时用于选择更整体的模型；审阅时用来查遗漏、矛盾和证据。正式行为、状态和验收继续写入既有 Spec owner，不产生第二份合同。

Owner 确认将这一方法放进架构原则工具箱，作为可按需读取和专项调用的 sub-skill；Decision、Spec 和架构设计／审阅按适用性复用。Decision 着眼于发现影响方向的对象和状态；Spec 在需要时细化行为合同；架构审阅结合设计或实现证据查遗漏和矛盾。

现有 `req-align` 的 Spec Design Preflight 已对共享写入、终态重入、重试、恢复等情况要求动作模型。新方法补在此前的**业务对象发现和建模判断**，不重复发明状态机检查或新增全局 Gate。

**主控使用理由**。银行对账的「每门店每归属月一个草稿」适合在 Spec 阶段把组的状态、成员的去向、匹配提示分开写清。用一张动作表推演取消草稿、恢复原组和成员重新可匹配的结果，再核对哪个模块掌握每份事实。这样在实现前就能发现只凭组状态或动作名称推断提示会漏掉的分支。 [上游 `architect`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/architect/SKILL.md) · [上游 `model-the-domain`](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills/principle-model-the-domain/SKILL.md)

### `minimize-reader-load` 的业务视角（lite）

从用户和业务人员能否理解系统出发，检查同一件事是否分散在多个入口、多个名字、多套状态或隐含规则中；还要考虑调用方和未来维护者理解所需的跳转与记忆负担。能通过统一职责、复用规则或消除重复状态解决时，优先评估更简单的形状。

这是启发式，不是“层越少越好”：权限、安全、可恢复性和清晰职责需要的边界应保留。设计和审阅按适用性使用，不新增逐条打分或独立 Gate。

## 架构原则工具箱

工具箱 [`architecture-disciplines`](../../plugin-marketplace/plugins/impl-package/skills/architecture/sub-skills/architecture-disciplines/SUB-SKILL.md) 放在 `architecture` 内部。原则按需读取，也可通过 `architecture` 点名做专项检查。

初始候选涵盖：

- **边界**：外部数据进入时解析、验证并明确失败结果；内部是否还需校验取决于信任边界与不变量。
- **隐藏状态机与业务对象**：识别同一对象在不同场景下的状态、动作和规则，由设计、审阅及专项检查按需复用。
- **类型与状态**：让业务上不同的东西、不同状态和允许的动作有清楚表达，减少非法组合。
- **幂等与恢复**：同一动作重复、失败中断和重试时，业务结果与遗留物如何处理。
- **接口迁移**：识别调用方和兼容承诺，协调内部迁移与旧实现清理；外部承诺存在时不能默认直接删除。
- **共享状态与并行**：先判断是否真的需要共同写同一对象；必要时再采用隔离、协调或原子写入。
- **阅读负担**：职责、规则、状态与调用路径能否被理解；与上面的业务视角共享原则。
- **面向目标迁移**：目标架构、阶段边界与用户已有行为一起考虑，不为无用中间态留下永久兼容层。

工具箱为设计和审阅按需提供方法，也允许用户明确指定某一项进行专项检查。每项应有适用信号、关键问题、典型风险及例外；不把整套工具箱强制加载到所有任务。`attack-the-premise` 因 Owner 明确要求独立使用，保留独立入口，不因工具箱而收回。

## 实现落点

- 独立能力位于 [`skills/`](../../skills/)；两个教学入口分别为 [`lets-study`](../../skills/lets-study/SKILL.md) 和 [`why-this`](../../skills/why-this/SKILL.md)，`validation-harness` 在原处维护。上游固定版本、改编和许可见[第三方清单](../../registry/third-party-skills.md)。
- [插件入口地图](../../plugin-marketplace/plugins/impl-package/skills/impl-package/SKILL.md) 列出 `decision`、`spec`、`req-align` 与 `architecture`。架构原则随 `architecture` 按需读取，Track B 仍由原独立审阅轨执行。
- 本次交付仓库源码。已有宿主中的 `teach` 链接及缓存中的 `architecture-review` 属于原安装态，按[安装规范](../workbench-design/04-install-spec.md)管理。
