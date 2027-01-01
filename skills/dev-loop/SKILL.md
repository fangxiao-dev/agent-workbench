---
name: dev-loop
description: "开发开工、改完要审、/dev-loop 或“按 loop 来”时使用。普通任务走轻量方案与复审闭环，实施包走脚本驱动的开发流程。"
---

# Dev Loop

主控把方案、实施、独立审阅、修复和验证串成闭环，直到证据支持交付。先判断任务归属。

- 任务已进入有 `tickets/` 和 `.impl-package/state.json` 的实施包，走实施包流程。已知属于包但材料缺失时先查缺口，不能降为普通任务绕过 Gate。
- 其余走普通任务。归属不明先用 3–5 行复述理解，查明后再动手。

## 主控的判断

- 续用原实现者修复、原独立审阅者复核，保留 agentId 和已接受的取舍，避免反复推翻已定方向。给忙碌代理的重要要求写入可读的已授权记录，或在回报时逐项核实。
- 只把业务取舍、超出授权的扩项和未获准的外部写入交给 Owner。范围内的扩大或收窄由主控裁决并在收尾说明。push、PR、线上操作须有对应授权。
- 恢复时核对最新决定、后续更正、授权原文、在途和失效项。即使 HEAD 和状态没变，撤权或改向也要停止旧动作。证据不足只暂停受影响部分，笔记不能授权。

## 普通任务

1. 用 3–5 行说明目标、根因、改法、调用方影响、验证与分工。先查调用方。方向已批则一句话开工。
2. 方案先独立审，改到通过。默认 UI 用 `magpie-terra-high`，终审或安全边界用 `magpie-sol-high`，其余二选一。
   方案作者实施，机械活可交 DeepSeek，复杂逻辑用 Sonnet high。
3. 实现完成即交原审阅者，后续每次提交立即复审新增 diff，核实旧问题及新回归。
   测试并行，失败并入下一轮。后台测试时监控新提交。边改边集成测试用固定提交的独立 worktree。
4. 聚焦用户可见行为和数据安全，拒绝过度设计并说明理由。
   相同问题第二次出现就重定规则、收窄需求。放行只认可信条件，其余拦截或确认。原人修复后复审至确认关闭。
5. 验证限方案点名项及 build、lint、contracts。改动用户流程时，推送前还要用真实样本走页面。

关键决定原位记在已有且获准写入的本地方案或交接中，写明理由、否决原因、授权出处、替代关系和未决项。没有可写记录就不另建。

## 实施包

包内多票并行，靠同一份状态区分「可以开工」与「可以验收」。
主控选动作，`dev-with-track` 管业务裁决、证据与 Gate，Dispatcher 管派发及增量审阅，`/impl-package:do-review` 管正式轮次。

接到已批 Plan、恢复、派发前和执行或审阅返回后，运行 `python <skill-dir>/scripts/dev_loop.py status --package <pkg>`（可加 `--json`）。恢复另按 `dev-with-track` 的 Restore 核对包、Attempt、HEAD、checkpoint 与授权。

1. 读重要提醒、候选动作、在途与未消费回执。先核对并消费已有结果。
   `status` 只读推导。派发前核准准入并取得所需租约，宿主接单后凭真实回执登记 dispatch，登记 return 后刷新。偏离建议用对应命令的 `--reason` 或 `--override` 记理由。
2. 先稳住共享契约。仅验收依赖不挡独立实现。无冲突工作用独立 worktree 并行，同范围在途不重派。
   已绑定包的 Claude 原生派发按 Runtime Protocol 声明。记录缺失或事实不可推导时标 `unconfirmed`，只限制相关收口。
3. 方案或合同变化先用 `impl_package_state.py package amendment add` 登记，方案审过再派依赖实现。
   报告模式的包（所有 Ticket 写了 `requiredReview.tracks`）按 [report-mode](../../plugin-marketplace/plugins/impl-package/skills/do-review/references/report-mode.md) 用 `review_brief.py review` 一次派齐该票各轨，不手写简报。其他包有重大风险时走正式审阅，普通 reviewer 回复不能替代轮次记录。
4. 逐条判断审阅意见，说明业务后果、人工兜底和拒绝理由。报告模式写进报告的 `## Triage` 段，再用 `review_brief.py fix` 生成修复简报；自修的问题也先分诊。其他包的接受项用 `review_rounds.py triage add` 登记再派修复复验，全拒用 `triage done --reason`。
   同一处连续两轮审阅冒新问题，停下来列全组合、收窄规则再改。
   每波跑相关单测和类型检查；点名集成测试在该票写完时就跑，不攒到终审。看就绪信号或新提交，20 分钟无进展查日志或询问执行者。
5. 首轮终审可提前，完成须全部 Ticket 收口。收口时终审与 Journey 并行，先出结果先处理。
   业务语义复审随走查进行，每走完一条旅程就审，与走查问题合批修，只重编译一次。
   完整 Journey 在终审或 Gate 版本走一次，最终版本的集成测试只补跑受后来改动影响的；版本变化按 Verify and Gate 判断补验或重审。
   测试代跑（含交给小模型的）一律在固定于被测完整 SHA 的独立快照 worktree 里，不与写代码的 worker 共用工作区，否则他人未提交的改动会让测试门禁 BLOCKED，结果也对不上被测提交。
6. 终审首次收敛就先收口能收口的票，再跑 `gate preflight`。对外说“只差什么”只照它的缺口清单写，仍有 `unknown` 就不下这个结论。
   终审收敛后做最终验证，开始时就写收口材料。
   合入与 Gate 分开，能否合入按[合入条件](../../plugin-marketplace/plugins/impl-package/references/impl-package-composition-contract.md#合入条件)判断。
   Gate 仍要求验收和证据齐备，Gate 通过且无冲突才收尾。

同一脚本按需运行 `diagram` 查看[流程图](references/pipeline.md)，或 `view --package <pkg>`（也可用 `--json <status.json>`，可加 `--out <file.html>`）生成离线看板，实时判断用 `status`。

## 交付

汇报改动、审阅轮次、拒绝意见及理由、范围取舍及主控裁决、验证结果和未验部分。
