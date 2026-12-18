# Skill 优化清单 · 2026-12-17

先拿 dev-loop 做样板。入口讲清目的、完整流程、职责和判断依据，程序从已有事实推导当前可选动作与所需材料。主控决定优先级、并行、采信与例外。排序依据是流程复用和已有实现，尚无按次净收益排名。

## 样板的边界

- 普通任务保留轻量闭环。实施包入口解释为何区分实现依赖和验收依赖、何时并行、独立审阅与原人修复，以及何时升级。正文优先保留这些因果关系，删空话。
- [适配器](../../skills/dev-loop/scripts/engine.py) 已委托 [next_engine](../../plugin-marketplace/plugins/impl-package/scripts/impl_package_runtime/next_engine/engine.py#L637)。先对照 `next`、`alternatives`、`actions`、`inFlight`、`pending_returns`、`next_step` 与 [渲染层](../../skills/dev-loop/scripts/render.py)，只补能从当前动作推导且现有输出缺少的路径或参数。建议命令仍由主控判断，尤其有占位符、授权或多候选时。状态机读不到的新指令仍需主控核对。
- [kickoff](../../skills/kickoff/scripts/kickoff.py#L109) 已要求关轮摘要，[引擎](../../skills/kickoff/scripts/engine.py#L350) 保存内容。复用已有登记，脚本能判字段有无，主控判断内容。不逐票强填「无决定」，不从摘要推断授权。
- 先只给新主控看入口，要求它解释完整流程、分支、角色和关键取舍理由。若必须翻脚本才懂整体机制，样板失败。再对照普通任务、单票、多票并行、在途和未消费回执、撤权恢复、审阅修复与收口。记录主控、Worker、状态输出、补读、失败重试总量，检查关键材料实际到达。上一轮[组合试验](../research/2026-12-17-combined.md)增加 9.9%，只缩行数不能算通过。样板通过后才考虑扩展。

## 逐项建议

按当前工作树的两个活动目录递归统计，89 个 SKILL.md。登记表外及本地整合入口按候选处理，来源列表见末尾。排除 YAML 和空行，保留标题、示例和代码。50 行理想，51–60 行合理，超过 60 行仅提示。篇幅不代表调用频率或收益。50 个候选中 27 个在理想范围，7 个在弹性范围，16 个仅提示。下表均为建议。

### 样板与关联入口，先核现有脚本

|入口|正文行数|建议|
|---|---:|---|
|[dev-loop](../../skills/dev-loop/SKILL.md)|118 · 提示|保留两种闭环和调度原则。复用包状态，仅补当前动作缺失信息|
|[dev-with-track](../../plugin-marketplace/plugins/impl-package/skills/dev-with-track/SKILL.md)|36|保留证据裁决和恢复原则。核对状态字段归属，避免重复维护流程|
|[dispatcher](../../skills/dispatcher/SKILL.md)|29|保留派发权衡和独立性。复用已有在途事实，普通任务不依赖包引擎|
|[kickoff](../../skills/kickoff/SKILL.md)|70 · 提示|保留阶段目的和 Owner 决策点。复用 next_command、门禁及关轮摘要|
|[do-review](../../plugin-marketplace/plugins/impl-package/skills/do-review/SKILL.md)|30|保留审阅策略判断。复用 review_rounds.py status 与 next，核查重复的步骤说明|
|[run-acceptance](../../skills/run-acceptance/SKILL.md)|75 · 提示|保留角色、取证与通过判断。按已有旅程编号和变体定位，先核项目分工差异|
|[write-skill-smartly](../../skills/write-skill-smartly/SKILL.md)|64 · 提示|说明原则与推导分工。复用扫描报告，长度不影响原校验结果|

### 按场景核查重复和遗漏，确认后再精简

|入口|正文行数|建议|
|---|---:|---|
|[backend-worker](../../skills/backend-worker/SKILL.md)|80 · 提示|保留各自写集和契约变更升级规则。去重共通交接，不增加双端必读|
|[frontend-worker](../../skills/frontend-worker/SKILL.md)|71 · 提示|保留各自写集和契约变更升级规则。去重共通交接，不增加双端必读|
|[call-claude](../../skills/call-claude/SKILL.md)|62 · 提示|保留启动、续接、停止边界。参数以各调用器为准，排障例子按需读|
|[call-codex](../../skills/call-codex/SKILL.md)|124 · 提示|保留启动、续接、停止边界。参数以各调用器为准，排障例子按需读|
|[git-commit](../../skills/git-commit/SKILL.md)|99 · 提示|保留变更归属和提交判断。复用 Git 的工作区与暂存区事实，精简示例|
|[i18n-advisor](../../skills/i18n-advisor/SKILL.md)|141 · 提示|保留语言问题分类和误判边界，按症状定位检查项|
|[i18n-bootstrap](../../skills/i18n-bootstrap/SKILL.md)|135 · 提示|保留七步全貌与放量标准，项目特例按命中加载|
|datev-tax-accounting（盘点后迁至 KaiSpan 项目）|70 · 提示|保留资料权威顺序与证据缺失处理，分离项目专属路径|
|[ui-commonsense](../../skills/ui-commonsense/SKILL.md)|67 · 提示|保留组件复用与可用性判断，按界面问题读取清单|
|[improve-skill](../../skills/improve-skill/SKILL.md)|82 · 提示|保留偏好确认与更新规则，按写入动作提供样例|
|[debug-knowledge-maintainer](../../skills/debug-knowledge-maintainer/SKILL.md)|8|8 行却指向四份资料。核查必需输入与流程是否藏在按需项中，避免漏读|
|[knowledge-manager](../../skills/knowledge-manager/SKILL.md)|27|与 learn-lessons 对照两处仓库指令和治理阅读要求，先测同次调用有无重复加载|

### 保持现状，列出保留理由

|入口|正文行数|建议|
|---|---:|---|
|[business-alignment](../../skills/business-alignment/SKILL.md)|36|受众、表达和材料选择由模型判断|
|[focused-alignment](../../skills/focused-alignment/SKILL.md)|60|受众、表达和材料选择由模型判断|
|[diagnosis-report](../../skills/diagnosis-report/SKILL.md)|21|受众、表达和材料选择由模型判断|
|[journey-walkthrough](../../skills/journey-walkthrough/SKILL.md)|23|受众、表达和材料选择由模型判断|
|[plain-language](../../skills/plain-language/SKILL.md)|31|受众、表达和材料选择由模型判断|
|[call-ds-by-codexcli](../../skills/call-ds-by-codexcli/SKILL.md)|16|已有调用或安装路径，保留选择条件及副作用边界|
|[call-ds-in-claude](../../skills/call-ds-in-claude/SKILL.md)|36|已有调用或安装路径，保留选择条件及副作用边界|
|[discuss-ledger](../../skills/discuss-ledger/SKILL.md)|30|已有调用或安装路径，保留选择条件及副作用边界|
|[session-board](../../skills/session-board/SKILL.md)|49|已有调用或安装路径，保留选择条件及副作用边界|
|[setup-workbench](../../skills/setup-workbench/SKILL.md)|48|已有调用或安装路径，保留选择条件及副作用边界|
|[import-third-party-skill](../../skills/import-third-party-skill/SKILL.md)|52|已有调用或安装路径，保留选择条件及副作用边界|
|[impl-knowledge-maintainer](../../skills/impl-knowledge-maintainer/SKILL.md)|10|保留知识归属、复用价值和提炼判断|
|[learn-lessons](../../skills/learn-lessons/SKILL.md)|58|保留知识归属、复用价值和提炼判断|
|[engineering-probe](../../skills/engineering-probe/SKILL.md)|35|保留取舍依据、探索方法和停止条件|
|[principal-engineer](../../skills/principal-engineer/SKILL.md)|53|保留取舍依据、探索方法和停止条件|
|[req-discover](../../skills/req-discover/SKILL.md)|27|保留取舍依据、探索方法和停止条件|
|[issue-reporter](../../skills/issue-workflow/issue-reporter/SKILL.md)|23|保留事实、分诊和发布授权区分|
|[issue-triage](../../skills/issue-workflow/issue-triage/SKILL.md)|18|保留事实、分诊和发布授权区分|
|[write-issue](../../skills/write-issue/SKILL.md)|13|保留事实、分诊和发布授权区分|
|[preview-design](../../skills/preview-design/SKILL.md)|54|保留预览模式选择和真实界面约束|
|[reviewer](../../skills/reviewer/SKILL.md)|18|保留独立审阅、适用性判断和证据要求|
|[safety-review](../../plugin-marketplace/plugins/impl-package/skills/safety-review/SKILL.md)|24|保留独立审阅、适用性判断和证据要求|
|[plan-review](../../plugin-marketplace/plugins/impl-package/skills/plan-review/SKILL.md)|53|保留独立审阅、适用性判断和证据要求|
|[backfill-stable-docs](../../plugin-marketplace/plugins/impl-package/skills/backfill-stable-docs/SKILL.md)|41|已有来源收集与预检，保留知识吸收判断|
|[decision](../../plugin-marketplace/plugins/impl-package/skills/decision/SKILL.md)|14|保留阶段职责、合同边界与拆票依据|
|[spec](../../plugin-marketplace/plugins/impl-package/skills/spec/SKILL.md)|52|保留阶段职责、合同边界与拆票依据|
|[impl-planning](../../plugin-marketplace/plugins/impl-package/skills/impl-planning/SKILL.md)|41|保留阶段职责、合同边界与拆票依据|
|[req-align](../../plugin-marketplace/plugins/impl-package/skills/req-align/SKILL.md)|12|保留阶段职责、合同边界与拆票依据|
|[impl-package](../../plugin-marketplace/plugins/impl-package/skills/impl-package/SKILL.md)|20|保留阶段职责、合同边界与拆票依据|
|[using-azure](../../skills/azure-skills/using-azure/SKILL.md)|69 · 提示|69 行保留。路由表用于选择具体子技能，已按命中项读取，拆表会增加定位|
|[using-lark](../../skills/lark-skills/using-lark/SKILL.md)|90 · 提示|90 行保留。先选 CLI、SDK 或文档，再按需读命令指南，保留选路依据|

## 来源与复算

从工作台根运行 `python scripts/decision_replay/skill_inventory.py`。本次只加独立只读盘点脚本，未接入验证或修改任何 Skill。来源按[第三方登记](../../registry/third-party-skills.md)、重命名和引入历史筛选，未登记不证明原创。排除归档、已废弃目录与 SUB-SKILL.md。

混合或引入（仅列出） · brainstorming、executing-plans、ui-ux-pro-max、validation-harness、architecture、review-code、review-code-by-spec。

登记外源（仅列出） · attack-the-premise、codebase-design、deterministic-it、diagnosing-bugs、domain-modeling、find-skills、frontend-design、git-workflow、grill-with-docs、grilling、handoff、how、impeccable、improve-codebase-architecture、in-your-own-words、lets-study、playwright-interactive、powershell-windows、prototype、reflect、reframe、research、resolving-merge-conflicts、security-audit、sharpen、tdd、typescript-best-practices、vercel-react-best-practices、wait-what、why-this、write-technical-for-human、writing-for-agents。
