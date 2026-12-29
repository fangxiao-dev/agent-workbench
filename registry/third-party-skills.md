# Third-party Skills

| Skill | 来源 | 获取方式 | 备注 |
|-------|------|----------|------|
| security-audit | `cloudflare/security-audit-skill` | `npx skills add cloudflare/security-audit-skill@security-audit -g -y` | 已放入 `skills/security-audit/` |
| research | `mattpocock/skills` | `npx skills add mattpocock/skills@research -g -y` | 已放入 `skills/cited-research/`（本仓库改名，上游名仍是 research） |
| cso (retired) | `garrytan/gstack` | `npx skills add garrytan/gstack --skill cso --full-depth -y --copy` | 2026-12-14 从仓库删除 |
| office-hours (retired) | `garrytan/gstack` | `npx skills add garrytan/gstack --skill office-hours --full-depth -y --copy` | 2026-12-14 从仓库删除 |
| plan-ceo-review (retired) | `garrytan/gstack` | `npx skills add garrytan/gstack --skill plan-ceo-review --full-depth -y --copy` | 2026-12-14 从仓库删除 |
| plan-design-review (retired) | `garrytan/gstack` | `npx skills add garrytan/gstack --skill plan-design-review --full-depth -y --copy` | 2026-12-14 从仓库删除 |
| qa (retired) | `garrytan/gstack` | `npx skills add garrytan/gstack --skill qa --full-depth -y --copy` | 2026-12-14 从仓库删除 |
| qa-only (retired) | `garrytan/gstack` | `npx skills add garrytan/gstack --skill qa-only --full-depth -y --copy` | 2026-12-14 从仓库删除 |
| review (retired) | `garrytan/gstack` | `npx skills add garrytan/gstack --skill review --full-depth -y --copy` | 2026-12-14 从仓库删除 |
| frontend-design | `anthropics/skills` | `npx skills add anthropics/skills@frontend-design -g -y` | 已放入 `skills/frontend-design/` |
| skill-creator | `anthropics/skills` | 人工迁移 | 本地副本作为 `write-skill-smartly` 的内部方法论保留在 `skills/write-skill-smartly/sub-skills/skill-creator/`，不单独暴露给宿主；Codex `.system` 版本不受影响 |
| diagnosing-bugs | `mattpocock/skills` | `npx skills add mattpocock/skills@diagnosing-bugs -g -y` | 本地维护副本位于 `skills/diagnosing-bugs/`；已 cherry-pick 上游 Redact + Phase 1 脱敏展示 |
| bug-fix-tdd | `obra/superpowers` | 人工迁移并打薄 | 上游 skill 名为 `test-driven-development`；本地作为 `diagnosing-bugs` 的修复执行器，位于 `skills/diagnosing-bugs/sub-skills/bug-fix-tdd/SUB-SKILL.md`；原版保存在 deprecated Superpowers 归档 |
| grill-me (retired) | `mattpocock/skills` | 历史登记 | 上游仅一行 `Run a /grilling session`；主仓不保留副本，由 `grilling` 覆盖（`grill-me-smartly` 已于 2026-12-14 删除） |
| grill-with-docs | `mattpocock/skills` | `npx skills add mattpocock/skills@grill-with-docs -g -y` | 已放入 `skills/grill-with-docs/`；`agents/openai.yaml` 禁止隐式调用 |
| triage (retired) | `mattpocock/skills` | 历史登记 | 主仓不装 Matt `triage`；issue 路由由本地 `issue-workflow` 等承接 |
| prototype | `mattpocock/skills` | `npx skills add mattpocock/skills@prototype -g -y` | 已放入 `skills/prototype/`；已同步上游（HTML 单文件 demo / primary source） |
| setup-matt-pocock-skills (retired) | `mattpocock/skills` | `npx skills add mattpocock/skills@setup-matt-pocock-skills -g -y` | 2026-12-14 从仓库删除；删除前已同步上游 |
| tdd | `mattpocock/skills` | `npx skills add mattpocock/skills@tdd -g -y` | 已放入 `skills/tdd/`；已同步上游（reference-only red→green / seam） |
| to-spec (retired) | `mattpocock/skills` | 人工迁移上游 `skills/engineering/to-spec` | 已退休（上游 `391a270`）；repo facts、testing seam 与 user-semantics synthesis 方法已完全吸收进 `req-align`，本地副本已删除 |
| to-tickets (retired) | `mattpocock/skills` | 历史本地分叉 | 本地 fork 已删除；Ticket splitting 已并入 `plugin-marketplace/plugins/impl-package/skills/impl-planning/`（上游基线 `391a270`），不再保留独立 skill |
| domain-modeling | `mattpocock/skills` | `npx skills add mattpocock/skills@domain-modeling -g -y` | 已放入 `skills/domain-modeling/` |
| codebase-design | `mattpocock/skills` | `npx skills add mattpocock/skills@codebase-design -g -y` | 已放入 `skills/codebase-design/` |
| standards-review (merged) | `mattpocock/skills` | 人工迁移上游 `skills/engineering/code-review` | 已并入 `plugin-marketplace/plugins/impl-package/skills/review-code/`（Track A 含 standards 轴），不再保留独立 skill（基线 `391a270`） |
| spec-review (renamed) | `mattpocock/skills` | 人工迁移上游 `skills/engineering/code-review` | 现为 `plugin-marketplace/plugins/impl-package/skills/review-code-by-spec/`（Track C，基线 `391a270`） |
| module-review (deprecated) | `mattpocock/skills` | 历史本地归档 | 原双轴 reviewer 已移至 `skills-deprecated/module-review/`，不在 active registry、preflight 或默认 topology 中 |
| improve-codebase-architecture | `mattpocock/skills` | `npx skills add mattpocock/skills@improve-codebase-architecture -g -y` | 已放入 `skills/improve-codebase-architecture/`；已同步上游（YAGNI 范围 + harness-neutral subagent） |
| grilling | `mattpocock/skills` | `npx skills add mattpocock/skills@grilling -g -y` | 已放入 `skills/grilling/`；上游 frontier-rounds 基线 + 本地成熟度自适应聚焦、穷尽式分批、Decision 内容深度与延后 writeback；曾作为普通 Skill 被 `grill-me-smartly` 复用（该 skill 已于 2026-12-14 删除），历史 `grilling-waves` 已完全吸收，不保留 active entry |
| handoff | `mattpocock/skills` | `npx skills add mattpocock/skills@handoff -g -y` | 已放入 `skills/handoff-chat/`（本仓库改名，避开 Hermes 自带 handoff；上游名仍是 handoff） |
| lets-study | `mattpocock/skills` 的 `teach` | 迁移已有本地副本 | 已重命名为 `skills/lets-study/`；沿用课程和学习记录，保留显式调用 |
| in-your-own-words、sharpen | [Cursor pstack](https://github.com/cursor/plugins/tree/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack) | 固定版本源码引入 | `skills/in-your-own-words/`、`skills/sharpen/` 保留 MIT LICENSE，补充 Codex 显式调用元数据；`sharpen` 改写提示时保留原任务授权 |
| reframe、how、why-this | Cursor pstack 的 `reframe`、`how`、`teach` / `why` | 本地改编 | 位于 `skills/` 下的同名目录；使用工作台已有的只读调查能力 |
| typescript-best-practices、write-technical-for-human | Cursor pstack 的 `typescript-best-practices`、`technical-writing` | 本地改编 | 位于 `skills/` 下的同名目录；分别调整类型示例与技术写作规则 |
| reflect、attack-the-premise、deterministic-it | Cursor pstack 的 `reflect` / `automate-me`、`principle-attack-the-premise`、`no-prose` | 本地改编 | 位于 `skills/` 下的同名目录；`attack-the-premise` 也供 `principal-engineer` 按需读取 |
| architecture、validation-harness | Cursor pstack 的 `architect`、架构原则、`create-verification-skill` / `maintain-verification-skill` | 方法吸收 | 并入现有 `impl-package` 架构入口和 `skills/validation-harness/` |
| writing-for-agents | `mattpocock/skills` | `npx skills add mattpocock/skills@writing-for-agents -g -y` | 上游自 `writing-great-skills` 重命名；已放入 `skills/writing-for-agents/`；`write-skill-smartly` 已改引用 |
| resolving-merge-conflicts | `mattpocock/skills` | `npx skills add mattpocock/skills@resolving-merge-conflicts -g -y` | 已放入 `skills/resolving-merge-conflicts/` |
| wait-what | `mattpocock/skills` | `npx skills add mattpocock/skills@wait-what -g -y` | 已放入 `skills/wait-what/` |
| to-questionnaire | `mattpocock/skills` | 人工迁移上游 `skills/productivity/to-questionnaire` | 已放入 `skills/to-questionnaire/`；`agents/openai.yaml` 禁止隐式调用 |
| vercel-react-best-practices | `vercel-labs/agent-skills` | `npx skills add vercel-labs/agent-skills@vercel-react-best-practices -g -y` | 已放入 `skills/vercel-react-best-practices/` |
| find-skills | `vercel-labs/skills` | `npx skills add vercel-labs/skills@find-skills -g -y` | 已放入 `skills/find-skills/` |
| powershell-windows | `davila7/claude-code-templates` | `npx skills add davila7/claude-code-templates@powershell-windows -g -y` | 已放入 `skills/powershell-windows/` |
| continuous-learning | `affaan-m/everything-claude-code` | 人工迁移 | 已退役，保留在 `skills-deprecated/continuous-learning/` |
| api-integration-builder (retired) | `daffy0208/ai-dev-standards` | `npx skills add daffy0208/ai-dev-standards@api-integration-builder -g -y` | 2026-12-14 从仓库删除 |
| code-review (retired) | `supercent-io/skills-template` | `npx skills add supercent-io/skills-template@code-review -g -y` | 2026-12-14 从仓库删除 |
| git-workflow | `supercent-io/skills-template`（历史来源） | 历史命令：`npx skills add supercent-io/skills-template@git-workflow -g -y` | 本地维护分叉位于 `skills/git-workflow/`；上游在 2026-07-22 不可解析，后续不直接覆盖本地版本。 |
| documentation-generator (retired) | `jorgealves/agent_skills` | `npx skills add jorgealves/agent_skills@documentation-generator -g -y` | 2026-12-14 从仓库删除 |
| test-generator (retired) | `oimiragieo/agent-studio` | `npx skills add oimiragieo/agent-studio@test-generator -g -y` | 2026-12-14 从仓库删除 |
| impeccable | `pbakaus/impeccable` | 人工迁移 `.agents/skills/impeccable` | 已放入 `skills/impeccable/`；保留上游 4.2.2、Apache-2.0 LICENSE/NOTICE，并设置 `disable-model-invocation: true` |
| playwright-interactive | `openai/skills` | 人工迁移 `skills/.curated/playwright-interactive` | 已放入 `skills/playwright-interactive/`；保留 Apache-2.0 LICENSE/NOTICE |

## 说明

- pstack 条目基于固定提交 `67f6abcbeaa4b549c30f7fd7074424b3f747dcab`，上游许可见 [MIT LICENSE](licenses/pstack-MIT.txt)。
- 只登记第三方 skills 及其本地改编，不登记完全由本仓库自建的 skills。
- 独立第三方 skill 放在 `skills/<name>/`；plugin-owned skill 放在 `plugin-marketplace/plugins/<plugin>/skills/<name>/`。
- 如需修改第三方 skill，直接修改正式副本；更新上游时先拉到临时位置，再人工对比合并。
