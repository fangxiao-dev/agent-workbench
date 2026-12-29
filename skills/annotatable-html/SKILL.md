---
name: annotatable-html
description: "Use when an HTML deliverable needs user comments inline."
---

# 可批注的 HTML 交付物

给任意静态 HTML 加「逐块评论 / 选中文字评论 / 问题作答」能力，用户批注后存回 HTML 本身，
下次直接读文件就能拿到他的意见。零依赖、单文件。

解决的问题：长文档交付后，用户只能在聊天里描述「第三节那个表格有问题」，
定位成本高、容易说不清。有了批注，他说一句「我批完了」，你读文件即可。

## 怎么让用户用上（先定保存方式）

**默认用本地服务，这样才是真的「写完即落盘」**：

```bash
python assets/annotate-serve.py 你的文档.html    # 自动开浏览器
```

评论、答题每次改动 0.5 秒后直接写进 HTML，**不弹任何框**。零依赖，只用标准库。

为什么要起服务：`file://` 下浏览器禁止 JS 写本地文件，
File System Access API 第一次**必须**弹文件选择框授权，这是安全模型的硬规定，绕不过去。
不要向用户承诺 `file://` 下能完全静默保存——做不到。

三级降级，脚本自动判断：

```
http://127.0.0.1 + annotate-serve.py   静默落盘，零弹窗        ← 推荐
file:// + 点一次「开启自动保存」授权    之后自动写回，句柄存 IndexedDB
都没有                                  存 localStorage，关页面前拦一下
```

## 用法

1. 正常写 HTML。
2. 把 `assets/annotate.js` 复制到产出物同目录，`</body>` 前加一行：

   ```html
   <script src="./assets/annotate.js"></script>
   ```

   要完全自包含就把整个文件内联进 `<script>…</script>`（发给别人、挪位置都不会断）。

3. 需要用户明确回答的问题，用 `data-question`：

   ```html
   <div data-question="q1">
     <div class="anno-qhead">
       <span class="anno-qnum">Q1</span>
       <span class="anno-qtitle">问题标题</span>
     </div>
     <p>背景、你的倾向、需要他判断什么</p>
   </div>
   ```

   脚本自动套样式并在末尾插入输入框，边打字边存。

## 读回用户的批注 ← 最重要

用户点「保存到文件」后，数据以 JSON 内嵌在 HTML 末尾：

```html
<script id="annotate-data" type="application/json">
{ "items": [...], "answers": {...} }
</script>
```

直接 `read_file` 那个 HTML，或者只抽数据块：

```bash
sed -n '/<script id="annotate-data"/,/<\/script>/p' doc.html
```

每条评论的结构，`section` + `excerpt` + `quote` 足够定位他在说哪里：

```json
{ "blockId": "p-1si357",
  "section": "所在章节标题",
  "excerpt": "该段落前 90 字",
  "quote": "他选中的原文（整块评论时为空）",
  "text": "他写的意见" }
```

`answers` 是 `{"q1": "他的回答", ...}`，键就是 `data-question` 的值。

用户可能说「我批完了」而没点保存——数据还在 localStorage 里。
这时让他点右下角「保存到文件」或「复制 JSON」。

## 设计决策

**块 ID 用内容哈希，不用 DOM 下标。** `标签名 + 规范化文本前 120 字的哈希`，
内容不变 ID 就不变；改了别处的段落不会让已有评论错位。同内容重复出现时追加序号。

**混合锚定。** 整块评论只记 `blockId`；选中文字评论额外记 `quote`，重开时在块内找回并高亮。
块内找不到 quote 也不丢评论，只是不高亮。

**只认叶子块。** 候选里排除「自身还包含其它候选」的元素，
否则卡片和它内部的段落会双重可评论。`svg` / `figure` 不插按钮，改用双击。

**保存前抓 pristine 副本。** 脚本一执行就存一份 `document.documentElement.outerHTML`，
保存时用它重建文件，所以写回的 HTML 不含运行时注入的按钮、面板、高亮。
**改这个文件时务必保持这一点**——泄漏了会导致重新打开时重复注入。

**授权一次就不再打扰。** `file://` 模式下 File System Access 的句柄存进 IndexedDB，
关浏览器重开仍在，`queryPermission` 还是 granted 就直接进自动写回模式。
不主动 `requestPermission`（那需要用户手势），留给按钮。

## 致命坑：动态生成的 DOM 会被固化进文件

**这个坑会让文档每次打开都多一份目录/图表，必须知道。**

pristine 副本是在 `annotate.js` 执行那一刻抓的。如果页面里还有别的脚本在生成 DOM
（侧边目录、图表、折叠区），而它跑在 `annotate.js` **之前**，
那生成结果就已经在 pristine 里了 → 保存写回文件 → 下次加载脚本再生成一遍 → **翻倍**。

两条防线，优先第一条：

1. **把动态生成脚本放在 `annotate.js` 之后**，并用 `setTimeout(fn, 0)` 延后执行。
   这样 pristine 抓到的是干净的空容器。

   ```html
   <script src="./assets/annotate.js"></script>
   <script>setTimeout(function(){ /* 生成目录等 */ }, 0);</script>
   ```

2. **容器标 `data-anno-volatile`**，保存时其内容会被清空：

   ```html
   <nav id="toc" data-anno-volatile><div class="toc-head">目录</div></nav>
   ```

顺带：在 `annotate.js` 之后跑的脚本读标题 `textContent` 会带上注入的 💬，
取文本要先 `cloneNode(true)` 再移除 `.anno-btn-inline` 和 `.anno-ui`。

**用脚本挪动这个 `<script>` 块时，每一步 replace 都要断言。**
「先删除原位置、再插到 `annotate.js` 之后」是两步字符串替换：
删除成功而插入的锚点没匹配上（锚点常常已被同一批里更早的 replace 改过），
结果就是整段脚本从文件里消失，页面不报错、只是目录不见了。
每个 `replace` 后面跟一句 `assert 新内容 in s`，不要靠肉眼检查产物。

## 坑

- **块外的按钮会被任何 `overflow` 祖先裁掉。** 评论按钮用 `right:-30px` 浮在块外，
  只要有祖先设了 `overflow:hidden/auto/scroll`（卡片为了圆角裁剪很常见），按钮就被切掉一半。
  不能假设页面边上有空地：插按钮时向上走一遍祖先，命中裁剪就加 `.anno-inset` 把按钮收进块内侧。
  只改文档的 CSS 治不了本——换一份文档同样会犯。
- **加新的保存后端时，把所有判旧模式的分支一起改。** 新增服务端落盘后，
  数据确实写回了，但问题卡的状态文案仍只判 `fileHandle`，于是显示「未写回文件」。
  保存状态是用户唯一无法自行验证的东西，文案说谎会直接摧毁他对保存机制的信任——
  改保存逻辑后，grep 一遍所有读旧标志位的地方。
- `describe()` 取摘要必须剔除 `.anno-ui`，否则按钮的 emoji 会混进 excerpt。
- `mouseup` 里要写 `t && t.closest && t.closest(...)`：target 可能是 document，没有 `closest`，
  不防御会抛错导致选中评论整个失效。
- `file://` 下 `showSaveFilePicker` 在 Chrome/Edge 可用；Firefox 走下载分支。
- localStorage **按 origin 隔离**：`file://` 和 `http://127.0.0.1` 互不相通。
  用户先在 `file://` 下批注、后改用服务打开，旧批注不会出现——
  让他用旧方式打开后导出 Markdown，或直接把那份保存过的 HTML 拿来用。
- 服务端写入做了原子替换（先写 `.tmp` 再 `os.replace`）和路径穿越防护，只允许写服务目录内的 `.html`。

## 验证清单

改动这个脚本后至少跑一遍：

1. 块有 `data-anno-id` 且无重复
2. 整块评论能存，`excerpt` 里没有 `💬`
3. 选中文字能评论，重开后有 `mark.anno-mark` 高亮
4. `data-question` 渲染出输入框且自动存
5. 保存出的 HTML 不含 `anno-btn-inline` / `anno-toolbar` / `anno-has`，且含 `annotate-data`
6. **保存后重新加载，目录/图表等动态内容没有翻倍**（见上面「致命坑」）
7. 服务模式下改一条评论，不点任何按钮，文件 md5 应当改变
8. 卡片/圆角容器内的块，评论按钮完整可见没被裁（见「坑」第一条）
9. 每种保存模式下，问题卡的状态文案都说的是实话
