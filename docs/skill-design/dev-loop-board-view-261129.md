# dev-loop 看板视图

## 目标

`dev-loop view` 把实施包的**当前状态**生成一个静态 HTML：以 Ticket 依赖图为主体，一眼看清每张票在哪、卡在什么依赖上；过程（审阅组与轮次、finding、终审打回、走查 run）点卡片在抽屉里看，画面上不铺历史。

视觉基准：`skills/dev-loop/prototype-board-viz.html`（Owner 已确认的原型，含真实包一数据）。

## 页面

1. **头部**：包名；右侧各状态票数（已通过 / 审阅中 / 修复中 / 开发中 / 未开始）；下方一行“当前”摘要（取 `next_step` 与主要在途事项）；图例。
2. **依赖图**（主体）：
   - Ticket 按全部依赖做最长路径分层，从左到右；层内按父节点平均纵坐标排序以减少交叉。
   - 实现依赖实线常显；验收依赖虚线，平时隐藏，悬停时显示。悬停一张票高亮它的全部上游与下游，其余淡化。
   - 卡片：票号、标题、状态胶囊、当前审阅组各轨道小标签（颜色 = 该轨在本组最新结论）、`第N组 · R<n>`、待修 finding 数；无审阅时一行说明。状态色：已通过绿、审阅中琥珀、修复中红、开发中蓝、未开始灰。
3. **主链站点放在依赖图下方**：包级终审 → Journey 走查 → Gate 一行横排、居中，不再接在最后一层右侧；没有下游的票向下汇入“包级终审”（或只画一条总汇线，避免多条长线）。终审站显示当前轮各轨标签与状态。
4. **抽屉**（点卡片/站点右侧滑出）：
   - Ticket：按“当前进展 → 历史 → 细节”分层。头部是一个状态徽章；当前进展用一句话说明在等什么、各轨状态点、下一步（命令只通过“复制命令”给出）；历史按审阅组从新到旧折叠（当前组展开），组内按时间倒序一行一条，连续的同类照建议合并，偏离与备选高亮并显示理由，原始命令展开单条才出现，被终审打回时附记录；细节默认折叠：依赖、内部状态名、各组轮次与 finding、原始命令。
   - 终审：各轮各轨结论、打回的票（可点跳到该票）。
   - 走查：每条 Journey 的 run 网格（走通/失败/沿用/未走）与 run 类型。
   - 空数据显示一行说明。

## 数据

- 主体来自 `engine.status_view(package)`；缺的部分 `view.py` 只读补齐，不新增写入：
  - **依赖边**：从 package state / plan DAG 读取 implementation 与 acceptance 边（优先 state 中已解析的结构，没有再解析 plan 的依赖表）。若合适，把依赖边加进 `status_view` 的 `tickets.items`，供 status 与 view 共用。
  - **审阅组/轮次/finding**：读包内 `execution/<attempt>/reviews/*.rounds.json`；另支持 `--reviews <dir>` 追加读取旧的 Temp ledger 目录（包一现有记录在 `%TEMP%\do-review`，按 ledger 文件名中的票号 `-t02-` 归属，归属不到的忽略）。
  - **Ticket 状态**：沿用已提交的推导函数，增加“组内有 open finding 或最新轮 FAIL = 修复中”“有未关闭轮 = 审阅中”。
- `--json` 渲染已保存数据的能力保留。

## 验收

- 用包一真实数据生成：`D:\CodeSpace\kaispan-dev\.worktrees\261128-finance-prelaunch-risk` 中的 `docs/domains/finance-assistant/implementations/2026-11-28-finance-prelaunch-risk`，加 `--reviews %TEMP%\do-review`；结果应与原型一致（T02 第 3 组审阅中、T08/T10 修复中及待修数）。KaiSpan 只读。
- 合成 fixture 覆盖终审打回与走查，渲染无报错。
- 单测：分层/依赖边读取、状态推导、Temp ledger 按票号归属；`python -m pytest skills/dev-loop/tests -q` 全绿。
- 截图：包一全图、悬停高亮、T08 抽屉、fixture 终审抽屉，放用户 temp。

## 不做

时间线回放、实时刷新、服务器。
