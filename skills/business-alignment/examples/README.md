# 范式

| 文件 | 范式 | 默认用于 |
|---|---|---|
| `deck.html` | 翻页讲解：左侧目录，每页左图右解说，底部本页意见，可插确认项 | 探索、汇报；讲解中夹少量拍板 |
| `questionnaire.html` | 单页问卷：按章列题，每题推荐 + 四个固定选项，筛选未答，改版迁移 | 拍板（题多、对方独自填） |
| （无范式文件） | 模拟：单文件交互页，按场景切换，fixture 写在脚本里，沿用 `blocks.md` 的公共约定 | 模拟 |
| （外部 skill）`../../annotatable-html/` | 长文档自由批注：用户自己选在哪提意见（选中文字 / 逐块评论），批注存回 HTML；不预设每页或每题的意见框 | 调研报告、架构讲解等非幻灯片、非问卷的长文档 |
| `tech-brief.md` | Markdown 对齐文：已定 / 待你确认 / 请你查 | 技术对齐 |
| `blocks.md` | 公共约定与积木目录 | 所有 HTML |

用法：复制范式文件到项目的对齐目录（例如 `output/business-alignment/对齐-<主题>_<yymmdd>.html`），只改内容区和 `CONFIG`，脚本引擎不改。`questionnaire.html` 只改标「只改这一段」的 `CONFIG` 与 `DATA`。发出前在浏览器里点一遍：意见、选择、翻页、导出、清空。要放到 kaispan-align 对齐站的，用对齐站的 `scripts/build-doc.mjs` 从源稿生成，不手工改写（见 SKILL.md）。

## 来源

- 原型差异意图、每题自定选项、双流程 / 差异表 / 核心变化积木、`<style data-shell>`：2026-12-28 KaiSpan 财务助手新流程对齐（连续多轮返工后收敛的口径见 `../references/prototype-diff.md`）。
- `questionnaire.html`：原 to-questionnaire 决策问卷（2026-11 前）。
- 模拟意图、总表 + 抽屉、上一轮选择 + 当前结论：2026-12-04 KaiSpan 财务包二对齐（业务意见逐项拍板三轮、实现前静态原型改六轮）。
- 部署到对齐站：2026-12-05 起不再由 session 手工把独立 HTML 改写成 kaispan-align 格式（结构不稳：漏评论入口、导出视角不对），改为对齐站 `scripts/build-doc.mjs` 机械转换；SKILL.md 加「部署到 kaispan-align 对齐站」，`blocks.md` 写明生成器依赖的结构。范式文件本身未改。
- `deck.html`：2026-11-22 合并两份对齐——「税务所邀请企业」（探索两轮：确认项、上次已确认、情况切换、重置、按页 id 存意见、题号重编换键）与「账号重置密码」（汇报：总览放首页、左侧目录、每页意见、全局导出）。
