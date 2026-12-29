# agent-workbench

把 agent 的开发过程从“每次临场发挥”变成可复现的流程：需求有入口，实施有骨架，结果有证据，会话断了能接上。

仓库里的东西按用途分成三组，互不依赖，可以只取其中一组：

| 组 | 解决什么 | 入口 |
|----|----------|------|
| **开发主链** | 设计骨架 + 执行骨架，串起 impl-package 的 skill | [kickoff](skills/kickoff/SKILL.md) · [dev-loop](skills/dev-loop/SKILL.md) · [impl-package](plugin-marketplace/plugins/impl-package/skills/impl-package/SKILL.md) |
| **Session 看板** | 同时看多个本机会话，知道谁在跑、谁卡住 | [运行说明](docs/workbench-design/session-sidecar-board-usage.md) |
| **独立能力 Skills** | 单点问题：调研、设计、审查、验证、专项域 | [能力介绍](docs/capabilities.md) |

安装不是重点：把仓库路径交给 agent，让它按 [安装规范](docs/workbench-design/04-install-spec.md) 执行即可。

---

## 开发主链

[kickoff](skills/kickoff/SKILL.md) 和 [dev-loop](skills/dev-loop/SKILL.md) 是两个确定性骨架：一个管设计阶段，一个管执行阶段。它们自己不实现业务能力，而是把 impl-package 里的 skill 按阶段串起来，并规定什么时候停、什么时候审、什么时候能进入下一阶段。

| 骨架 | 阶段 | 串联的能力 | 产出 |
|------|------|------------|------|
| [kickoff](skills/kickoff/SKILL.md) | 设计 | `req-discover` → `req-align` → `impl-planning` + `plan-review` | 可开工的实施包（Decision / Spec / Plan / Ticket） |
| [dev-loop](skills/dev-loop/SKILL.md) | 执行 | `dev-with-track` → `do-review` → 最终验证 / Gate → `backfill-stable-docs` | 已验证、已审查、已回刷的交付 |

dev-loop 对普通任务还提供一条轻量闭环：写方案 → 审 → 实施 → 复审 → 收尾；只有实施包才进入上面的 Pipeline。

[impl-package](plugin-marketplace/plugins/impl-package/skills/impl-package/SKILL.md) 是底层能力与状态层：每个 skill 只管单阶段方法，Ticket、Evidence、Gate、Decision/Spec 这些跨阶段事实由它保存。骨架负责推进流程，impl-package 负责让过程留成可核对的事实——对话中断、换会话、换执行者，工作不会退回重来。

常用入口：

- `/impl-package:dev-with-track`：跟踪一个实施包从计划到收口
- `/impl-package:do-review`：对固定版本做独立审查
- `/impl-package:req-align`：需求变化时更新 Decision / Spec
- `/impl-package:backfill-stable-docs`：把完成的工作回刷成长期文档

安装方式见 [安装规范](docs/workbench-design/04-install-spec.md)（Codex / Claude 原生 plugin）。

## Session 看板

Session 看板把本机的 Claude / Desktop 会话收进一个四栏看板（进行中 / 最近 / 已完成 / 暂不关注），支持标签、分组、AI 摘要和 token 用量，方便快速判断哪些会话还在跑、哪些需要处理。数据只留在本机。

启动、重启、远程访问和摘要配置见 [运行说明](docs/workbench-design/session-sidecar-board-usage.md)。

## 独立能力 Skills

按用途分组，按需链接到宿主；每组只列代表入口，完整说明见 [仓库能力介绍](docs/capabilities.md)。

| 用途 | 代表能力 | 什么时候用 |
|------|----------|------------|
| 调研与需求 | [cited-research](skills/cited-research/SKILL.md)、[req-discover](skills/req-discover/SKILL.md)、[grilling](skills/grilling/SKILL.md)、[business-alignment](skills/business-alignment/SKILL.md) | 先把问题、事实和分歧弄清楚，再谈方案 |
| 设计与架构 | [codebase-design](skills/codebase-design/SKILL.md)、[review-architecture](plugin-marketplace/plugins/impl-package/skills/review-architecture/SKILL.md)（impl-package 插件，设计／审阅）、[prototype](skills/prototype/SKILL.md)、[preview-design](skills/preview-design/SKILL.md) | 定模块边界、验证设计取舍、先看形状 |
| 实施与委派 | [dispatcher](skills/dispatcher/SKILL.md)、[backend-worker](skills/backend-worker/SKILL.md)、[frontend-worker](skills/frontend-worker/SKILL.md)、[tdd](skills/tdd/SKILL.md) | 把工作拆给多个执行者并回收结果 |
| 验证与排障 | [diagnosing-bugs](skills/diagnosing-bugs/SKILL.md)、[run-acceptance](skills/run-acceptance/SKILL.md)、[validation-harness](skills/validation-harness/SKILL.md)、[security-audit](skills/security-audit/SKILL.md) | 证明结果真的可用，或定位说不清的问题 |
| 界面与国际化 | [frontend-design](skills/frontend-design/SKILL.md)、[ui-commonsense](skills/ui-commonsense/SKILL.md)、[i18n-advisor](skills/i18n-advisor/SKILL.md) | 界面可用性、视觉质量和多语言 |
| 知识与协作 | [knowledge-manager](skills/knowledge-manager/SKILL.md)、[handoff-chat](skills/handoff-chat/SKILL.md)、[plain-language](skills/plain-language/SKILL.md)、[git-commit](skills/git-commit/SKILL.md) | 把过程沉淀成别人能用的材料 |
| 专项域 | [Azure](skills/azure-skills/using-azure/SKILL.md)、[Lark](skills/lark-skills/using-lark/SKILL.md) | 特定平台的集成与领域知识 |

## 维护这个仓库

- **添加 Skill**：独立能力放 `skills/<name>/`，多 skill 套件放 `plugin-marketplace/plugins/<plugin>/`；格式见 [Skills 规范](docs/workbench-design/02-skills-spec.md)。
- **暴露给宿主**：`python scripts/link_skill.py <skill> --host claude codex hermes`，只建链接，冲突时跳过并报告。Hermes 的链接落在 `$HERMES_HOME/skills/workbench/`（未设置时 `~/.hermes/skills/workbench/`）。
- **插件**：`plugin-marketplace/` 是独立发布根，用宿主原生 marketplace / plugin 命令安装；刷新、重装和审计按 [安装规范](docs/workbench-design/04-install-spec.md#plugin-生命周期agent-直接执行) 由 agent 直接执行原生 CLI。想把某个 plugin 里的单个 skill 当普通 skill 用，可以走逃生口：`python scripts/link_skill.py <skill> --from plugin-marketplace/plugins/<plugin>/skills --host claude`，只建 junction，不管 hooks、agents 和同级依赖。
- **检查安装态**：`python scripts/codex_setup.py pull-diff` 查看仓库增量，`audit` 生成报告，`apply --expect-report <sha>` 在状态未变时同步。
- **第三方资产**：[skills 清单](registry/third-party-skills.md) 与 [plugins / MCP 清单](registry/plugins.md) 只记录来源和重装方式，不记录本机状态。
- **归档**：`skills-deprecated/` 保存已退休的 skill，`archive/` 保存更早的脚本与测试；它们不是规范源，也不参与默认安装。
- **已退休**：Grok 宿主、ZCode 宿主、DSH 适配和 codex_harness 系列脚本不再维护，相关内容已删除或归档。

链接器或插件改动后，先跑对应测试：`python -m pytest tests/test_link_skill.py -q`、`python -m pytest tests/test_impl_package_plugin.py -q`。

## 文档地图

- [仓库能力介绍](docs/capabilities.md)：能做什么、各类能力如何配合
- [安装规范](docs/workbench-design/04-install-spec.md)：宿主差异、插件生命周期、安装态审计
- [Skills 规范](docs/workbench-design/02-skills-spec.md)：目录、frontmatter 与组织方式
- [AGENTS.md](AGENTS.md)：在这个仓库里工作的 agent 需要遵守的规则
