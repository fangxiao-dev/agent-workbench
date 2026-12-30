# 摘要与「需关注」黄字的调校

只在调卡片摘要 / 黄字（attention）判据时读。

## 这条链路的四个位置

| 环节 | 位置 |
|---|---|
| 判据本体（system prompt） | `scripts/session_board_deepseek.py` 的 `SYSTEM` 常量 |
| 喂给模型的材料 | `scripts/session_board_summary.py` `update_summaries`：按 `(generation, position)` 倒序取**最近 12 条** events，正序塞进 payload；每条正文在 adapter 里截到 1200 字 |
| 结果校验与落库 | `session_board_summary.py` `summarize`（只校验 summary / attention 是 str）→ `summaries` 表 |
| 要不要亮黄字 | `session_board.py` `list_items` 算 `item['pending']`（attention 非空 且 摘要版本 > `attention_generation/position`）；`session_board.html` 的 `card()` 只在 `pending` 时渲染 `.att`，分组头和「需关注」筛选都按 `pending` 计数 |

两层是分开的：模型决定**写不写** attention，代码决定**亮不亮**。误报可以在任一层治，代码层的门比 prompt 可靠，优先用。

## 改判据前先离线核对，别凭 prompt 文本猜

看板库里存着每条摘要和它的触发事件，能直接量出误报率和误报类型。只读打开（服务在跑，带 WAL，别用可写连接）：

```python
import sqlite3
db = sqlite3.connect("file:D:/vibe-code-life/SessionBoard/board.sqlite3?mode=ro", uri=True, timeout=20)
db.row_factory = sqlite3.Row
rows = db.execute("""SELECT s.item_id,s.attention,s.summary,s.generation,s.position,
  i.title,i.ai_title,i.state,i.source_time,i.attention_generation ag,i.attention_position ap
  FROM summaries s JOIN items i ON i.id=s.item_id WHERE i.hidden=0 AND s.attention!=''
  ORDER BY i.source_time DESC""").fetchall()
# 触发那条消息（摘要生成时的最后一条）
trig = db.execute("SELECT kind,text FROM events WHERE item_id=? AND generation=? AND position=?",
                  (r['item_id'], r['generation'], r['position'])).fetchone()
```

**判断一条黄字准不准，要看触发事件的原文末尾，不能只看 attention 和 summary。** 模型会把一段完工报告归纳成一个并不存在的提问，光看 attention 文本读起来都很合理。

顺手要统计的三个量：带 attention 的占全部摘要的比例（偏高就是判据太松）；触发事件 `kind` 是 `user` 的条数（这类一定是误报）；摘要生成后会话又动过（`events` 最新 `(generation, position)` 大于摘要的）的条数（陈年黄字）。

## 正确判据：会不会停，而不是有没有待办

写 prompt 时唯一的是非题是：**用户完全不回复，这个 agent 还能不能继续推进？** 能 → attention 为空。

按「文本里有没有留给用户的事项」来判，必然泛滥——编程 agent 的收尾消息几乎都带遗留项、建议和下一步。实测的四类误报：

1. **完工报告里的遗留项 / 建议**。agent 交付一段工作，列了没测的项、发现的小问题、推荐的发布方式，全程没提问；模型替它造出一句「是否…」。这些内容本就属于 summary。
2. **例行流程当成决策**。「PR 已开、无冲突、等你合」是规矩使然，不是卡点。单个长会话能靠这一类刷出五六条。
3. **现实世界待办**。部署、去某处点一下、处理账单——除非 agent 已经因此停住，否则不是阻塞。
4. **陈年不退场**。摘要只在有新消息时重算，会话结束后 attention 永远冻在最后一版，`pending` 又只在打开抽屉时清，于是几天前的卡一直占着「需关注」。

真正该亮的只有三类：agent 明确停下并提了一个必须用户回答才能继续的问题；撞到自己绕不过的外部障碍（权限、凭据、账单、只有人能做的操作）；已经发生的破坏性后果或迫近的硬期限。

prompt 里还要钉死取材范围：**只许从最后一条 assistant 消息取 attention，更早的消息只作背景。** 12 条窗口里往往混着好几轮已经被回答过的提问，不限定范围模型会从中间捞一个出来。

## 代码侧该有的门

- 触发事件 `kind` 是 `user` → attention 强制为空：用户刚说完话，轮次还没走完。
- 摘要之后出现过 `user` 事件 → `pending` 置 false：他已经回应过了。只有 agent 自己接着说才保留黄字。看板刷新有延迟（`min_gap` 30 秒 + 每轮最多 8 条），用户秒回的提问会挂着一阵，这道门正好兜住。
- 新鲜度：活动超过阈值的卡不计入「需关注」、不亮黄字，抽屉里仍可见。

## 验证

改了 `SYSTEM` 之后，拿库里现有的带黄字记录离线重跑一遍新 prompt，逐条对着上面的分类看留下几条，再 commit → push → 运行目录 `-Action update`。`.py` 改动必须重启才生效。
