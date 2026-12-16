# 走查记录 <旅程 ID> <runId>

走查人：<Owner 或执行 agent 的标识；登记为 `manualBy`>
受验 HEAD：
environment：<本次 run 使用的环境字符串>
取证方式：browser | playwright（acceptance.yaml 的 journeys[].evidence.mode）
执行者：主路径 | 变体 `J<n>-S<m>` <变体执行者>（必验 | 非必验）| 探索性抽查 <身份>

<!-- 每步一行。截图只放被 git 忽略的 `output/qa/<runId>/`，不提交；“截图路径”写 `output/qa/<runId>/…`（相对主工作区，主工作区由 git common dir 推出），同时是该步 evidence 的 artifact。截图拍到通过标准依赖的可见元素：标签、来源、数值、状态。“截图路径”列同时写截图时的页面 URL，用来核对截图属于本 run 的环境；共用浏览器时，每个 run 只用自己的独立上下文。观察结果写看到了什么，不写判断。“方法”列填 `走查` 或 `Playwright（原因）`，原因是 `playwrightReason` 点名的测量或浏览器工具做不到的具体点。`acceptance.yaml` 该步 `handoff` 不是 null 时，inputRef 等于上一步的 outputRef。非主路径记录不登记 evidence，见 SKILL.md「变体走查」。 -->

| step id | 角色 | 入口 | 操作 | 方法 | 截图路径 | 观察结果 | inputRef / outputRef | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |

## 业务复审

复审者：
复审依据的截图版本（runId / HEAD）：
复看轮次：

| # | 截图 | 角色 | 问题 | 去向（本包修 + 修复提交 / 登记后续 + 位置 / 不改 + 理由） |
| --- | --- | --- | --- | --- |

## 须 Owner 本人验

只有三类：专业税务/会计判断；主观视觉与文案；不可逆外部副作用。命中的步骤在上表写“待 Owner”，并附入口、最短路径、测试身份和读回方法；其余步骤由验收者走查，不转交 Owner。
