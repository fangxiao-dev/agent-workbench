/*!
 * annotate.js — 给任意静态 HTML 加「选中/逐块评论 + 问题作答」的能力
 * 零依赖 · 单文件 · 自带样式 · 可在 file:// 下直接用
 *
 * 用法：在 </body> 前加 <script src="annotate.js"></script> 或整段内联。
 * 可选配置：window.ANNOTATE_CONFIG = { docId: "my-doc", title: "..." }
 *
 * 锚定策略（混合，不依赖 DOM 位置下标）：
 *   - 每个可评论块按「标签名 + 规范化文本前 120 字的哈希」生成稳定 ID，
 *     内容不变则 ID 不变；同内容重复出现时追加序号。
 *   - 若用户是选中文字后评论，额外记录 quote / prefix / suffix，
 *     重开时先按块 ID 定位，再在块内按 quote 高亮；块内找不到也不会丢评论。
 *
 * 存储：localStorage 自动存（防丢）+ 「保存到文件」把数据内嵌回 HTML。
 */
(function () {
  "use strict";
  if (window.__ANNOTATE_LOADED__) return;
  window.__ANNOTATE_LOADED__ = true;

  // 必须在注入任何运行时 DOM 之前抓一份干净副本，保存时用它重建文件
  var PRISTINE = "<!DOCTYPE html>\n" + document.documentElement.outerHTML;

  var CFG = window.ANNOTATE_CONFIG || {};
  var DOC_ID = CFG.docId || (location.pathname.split("/").pop() || "doc").replace(/\.html?$/i, "");
  var LS_KEY = "annotate:" + DOC_ID;

  /* ---------------- 数据 ---------------- */
  var state = { items: [], answers: {} };

  function loadEmbedded() {
    var el = document.getElementById("annotate-data");
    if (!el) return null;
    try { return JSON.parse(el.textContent.trim() || "null"); } catch (e) { return null; }
  }
  function loadLocal() {
    try { return JSON.parse(localStorage.getItem(LS_KEY) || "null"); } catch (e) { return null; }
  }
  function persistLocal() {
    try { localStorage.setItem(LS_KEY, JSON.stringify(state)); } catch (e) {}
  }

  /* ---------------- 工具 ---------------- */
  function norm(s) { return (s || "").replace(/\s+/g, " ").trim(); }
  function hash(s) {
    var h = 0, i;
    for (i = 0; i < s.length; i++) { h = (h * 31 + s.charCodeAt(i)) | 0; }
    return (h >>> 0).toString(36);
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function nowISO() { return new Date().toISOString(); }
  function uid() { return Math.random().toString(36).slice(2, 9); }

  /* ---------------- 识别可评论块 ---------------- */
  var CANDIDATE =
    "p, li, tr, h1, h2, h3, h4, blockquote, pre, svg, figure, dl > div, .quote, .note, .warnbox, .cap, .srcline";

  function collectBlocks() {
    var all = Array.prototype.slice.call(document.querySelectorAll(CANDIDATE));
    // 只保留「叶子块」：自身不包含其它候选块，避免卡片和其内部段落重复可评论
    var leaves = all.filter(function (el) {
      if (el.closest("#anno-panel, #anno-toolbar, .anno-ui")) return false;
      if (!norm(el.textContent) && el.tagName.toLowerCase() !== "svg") return false;
      return !el.querySelector(CANDIDATE);
    });
    var seen = {};
    leaves.forEach(function (el) {
      var tag = el.tagName.toLowerCase();
      var txt = tag === "svg" ? (el.getAttribute("aria-label") || "svg") : norm(el.textContent);
      var base = tag + "-" + hash(txt.slice(0, 120));
      seen[base] = (seen[base] || 0) + 1;
      var id = seen[base] > 1 ? base + "_" + seen[base] : base;
      el.setAttribute("data-anno-id", id);
      el.classList.add("anno-block");
      if (isClipped(el)) el.classList.add("anno-inset");
    });
    return leaves;
  }

  // 块的人类可读定位：所在章节 + 文本摘要（剔除运行时注入的 UI 元素）
  function cleanText(el) {
    var c = el.cloneNode(true);
    Array.prototype.slice.call(c.querySelectorAll(".anno-ui, .anno-btn-inline, mark.anno-mark > button"))
      .forEach(function (n) { n.parentNode && n.parentNode.removeChild(n); });
    return norm(c.textContent);
  }

  function describe(el) {
    var sec = "";
    var node = el;
    while (node && node !== document.body) {
      var prev = node.previousElementSibling;
      while (prev) {
        if (/^H[1-4]$/.test(prev.tagName)) { sec = cleanText(prev); break; }
        prev = prev.previousElementSibling;
      }
      if (sec) break;
      node = node.parentElement;
    }
    var tag = el.tagName.toLowerCase();
    var txt = tag === "svg" ? "[图] " + (el.getAttribute("aria-label") || "") : cleanText(el);
    return { section: sec, excerpt: txt.slice(0, 90) };
  }

  /* ---------------- 样式 ---------------- */
  var CSS = `
  .anno-block{position:relative}
  .anno-block:hover{background:rgba(255,196,0,.07)}
  .anno-btn-inline{position:absolute;right:-30px;top:2px;width:22px;height:22px;border:none;
    border-radius:6px;background:#ece7dd;color:#6b655c;cursor:pointer;font-size:12px;line-height:22px;
    padding:0;opacity:0;transition:opacity .13s;z-index:5}
  .anno-block:hover > .anno-btn-inline{opacity:1}
  /* 祖先有 overflow 裁剪时，按钮收进块内侧，否则会被截断 */
  .anno-block.anno-inset > .anno-btn-inline{right:4px;top:4px;background:#e4ded2}
  .anno-block.anno-inset.anno-has > .anno-btn-inline{background:#e0a106}
  .anno-btn-inline:hover{background:#b4531f;color:#fff}
  .anno-has{background:rgba(255,196,0,.14)!important;box-shadow:inset 3px 0 0 #e0a106}
  .anno-has > .anno-btn-inline{opacity:1;background:#e0a106;color:#fff}
  mark.anno-mark{background:rgba(224,161,6,.3);border-bottom:1.5px solid #e0a106;padding:0 1px}
  .anno-active{outline:2px solid #b4531f;outline-offset:3px;border-radius:4px}

  #anno-sel{position:absolute;z-index:9999;display:none;background:#1c1b19;color:#fff;border:none;
    border-radius:7px;padding:6px 12px;font-size:12.5px;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.26)}
  #anno-sel:hover{background:#b4531f}

  #anno-toolbar{position:fixed;right:18px;bottom:18px;z-index:9998;display:flex;gap:8px;align-items:center}
  #anno-toolbar button{border:1px solid #d8d2c8;background:#fff;color:#3f3d3a;border-radius:9px;
    padding:9px 14px;font-size:13px;cursor:pointer;box-shadow:0 3px 12px rgba(0,0,0,.1);font-family:inherit}
  #anno-toolbar button:hover{border-color:#b4531f;color:#b4531f}
  #anno-toolbar .anno-primary{background:#1c1b19;color:#fff;border-color:#1c1b19}
  #anno-toolbar .anno-primary:hover{background:#b4531f;border-color:#b4531f;color:#fff}
  #anno-toolbar .anno-ok{background:#e8f4ed;color:#1f7a4d;border-color:#aed4c1}
  #anno-toolbar .anno-ok:hover{background:#d8ecdf;color:#1f7a4d;border-color:#1f7a4d}
  #anno-more{padding:9px 12px!important;font-weight:700}
  #anno-menu{position:fixed;right:18px;bottom:62px;z-index:9999;background:#fff;border:1px solid #d8d2c8;
    border-radius:10px;box-shadow:0 6px 20px rgba(0,0,0,.14);padding:5px;display:none;min-width:158px}
  #anno-menu.open{display:block}
  #anno-menu button{display:block;width:100%;text-align:left;border:none;background:none;padding:9px 13px;
    font-size:13px;cursor:pointer;border-radius:7px;color:#3f3d3a;font-family:inherit}
  #anno-menu button:hover{background:#f3efe8}
  #anno-menu button[data-m="clear"]{color:#b02a1f}
  #anno-count{background:#e0a106;color:#fff;border-radius:99px;padding:1px 8px;font-size:11.5px;
    font-weight:700;margin-left:5px}

  #anno-panel{position:fixed;top:0;right:0;width:366px;height:100%;background:#fff;
    border-left:1px solid #ddd7cd;box-shadow:-6px 0 26px rgba(0,0,0,.09);z-index:9997;
    display:none;flex-direction:column;font-size:14px;font-family:inherit}
  #anno-panel.open{display:flex}
  #anno-panel header{padding:15px 18px;border-bottom:1px solid #eee8de;display:flex;
    justify-content:space-between;align-items:center}
  #anno-panel header strong{font-size:14.5px}
  #anno-panel .anno-close{border:none;background:none;font-size:21px;cursor:pointer;color:#8a847b;line-height:1}
  #anno-list{flex:1;overflow:auto;padding:10px 14px 24px}
  .anno-card{border:1px solid #e8e2d8;border-radius:11px;padding:12px 13px;margin-bottom:11px;background:#fdfcfa}
  .anno-card:hover{border-color:#e0a106}
  .anno-card .anno-sec{font-size:11px;color:#b4531f;letter-spacing:.05em;text-transform:uppercase;margin-bottom:5px}
  .anno-card .anno-ex{font-size:12.5px;color:#78736c;line-height:1.55;margin-bottom:7px;
    padding-left:9px;border-left:2px solid #e3ddd2}
  .anno-card .anno-q{font-size:12.5px;color:#1c1b19;background:rgba(224,161,6,.16);padding:2px 5px;border-radius:3px}
  .anno-card .anno-body{font-size:13.5px;line-height:1.6;white-space:pre-wrap;margin:7px 0 0}
  .anno-card .anno-ops{margin-top:9px;display:flex;gap:9px}
  .anno-card .anno-ops button{border:none;background:none;color:#8a847b;font-size:12px;cursor:pointer;padding:0}
  .anno-card .anno-ops button:hover{color:#b02a1f}
  .anno-empty{color:#a39d94;font-size:13px;text-align:center;padding:40px 16px;line-height:1.7}

  #anno-editor{position:fixed;inset:0;background:rgba(28,27,25,.42);z-index:10000;display:none;
    align-items:center;justify-content:center}
  #anno-editor.open{display:flex}
  #anno-editor .anno-box{background:#fff;border-radius:15px;width:min(560px,92vw);padding:22px 24px;
    box-shadow:0 18px 50px rgba(0,0,0,.3)}
  #anno-editor h4{margin:0 0 4px;font-size:15.5px}
  #anno-editor .anno-ctx{font-size:12.5px;color:#78736c;margin:0 0 13px;padding-left:10px;
    border-left:2.5px solid #e0a106;line-height:1.55;max-height:88px;overflow:auto}
  #anno-editor textarea{width:100%;min-height:118px;border:1px solid #ddd7cd;border-radius:9px;
    padding:11px 13px;font:14px/1.65 inherit;resize:vertical;box-sizing:border-box}
  #anno-editor textarea:focus{outline:none;border-color:#b4531f}
  #anno-editor .anno-act{display:flex;justify-content:flex-end;gap:9px;margin-top:13px}
  #anno-editor .anno-act button{border:1px solid #d8d2c8;background:#fff;border-radius:9px;
    padding:8px 17px;font-size:13.5px;cursor:pointer;font-family:inherit}
  #anno-editor .anno-act .anno-save{background:#1c1b19;color:#fff;border-color:#1c1b19}
  #anno-editor .anno-hint{font-size:11.5px;color:#a39d94;margin-top:9px}

  .anno-question{border:1.5px solid #e0a106;background:#fffdf6;border-radius:13px;padding:18px 20px;margin:22px 0}
  .anno-question .anno-qhead{display:flex;gap:9px;align-items:baseline;margin-bottom:9px}
  .anno-question .anno-qnum{background:#e0a106;color:#fff;border-radius:6px;padding:1px 8px;
    font-size:11.5px;font-weight:700;flex:none}
  .anno-question .anno-qtitle{font-weight:620;font-size:15.5px}
  .anno-question textarea{width:100%;min-height:82px;border:1px solid #e3d9c0;border-radius:9px;
    padding:10px 12px;font:14px/1.65 inherit;resize:vertical;box-sizing:border-box;background:#fff;margin-top:9px}
  .anno-question textarea:focus{outline:none;border-color:#b4531f}
  .anno-question .anno-saved{font-size:11.5px;color:#1f7a4d;margin-top:6px;height:15px}

  @media print{#anno-toolbar,#anno-panel,#anno-sel,.anno-btn-inline{display:none!important}
    .anno-has{background:none!important;box-shadow:none!important}}
  `;

  /* ---------------- UI 构建 ---------------- */
  function el(tag, attrs, html) {
    var n = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (html != null) n.innerHTML = html;
    return n;
  }

  var selBtn, panel, listEl, editor, countEl;

  function buildUI() {
    document.head.appendChild(el("style", null, CSS));

    selBtn = el("button", { id: "anno-sel", class: "anno-ui" }, "💬 评论选中");
    document.body.appendChild(selBtn);

    var bar = el("div", { id: "anno-toolbar", class: "anno-ui" });
    var bList = el("button", { type: "button" }, '评论 <span id="anno-count">0</span>');
    var bSave = el("button", { type: "button", id: "anno-savebtn", class: "anno-primary" }, "⚡ 开启自动保存");
    var bMore = el("button", { type: "button", id: "anno-more", title: "更多" }, "⋯");
    bar.appendChild(bList); bar.appendChild(bSave); bar.appendChild(bMore);
    document.body.appendChild(bar);
    countEl = bar.querySelector("#anno-count");

    var menu = el("div", { id: "anno-menu", class: "anno-ui" });
    menu.innerHTML =
      '<button type="button" data-m="md">导出 Markdown</button>' +
      '<button type="button" data-m="as">另存为副本…</button>' +
      '<button type="button" data-m="clear">清空全部</button>';
    document.body.appendChild(menu);
    menu.querySelector('[data-m="md"]').onclick = function () { menu.classList.remove("open"); exportMarkdown(); };
    menu.querySelector('[data-m="as"]').onclick = function () { menu.classList.remove("open"); saveAs(); };
    menu.querySelector('[data-m="clear"]').onclick = function () { menu.classList.remove("open"); clearAll(); };
    bMore.onclick = function (e) { e.stopPropagation(); menu.classList.toggle("open"); };
    document.addEventListener("click", function () { menu.classList.remove("open"); });

    panel = el("div", { id: "anno-panel", class: "anno-ui" });
    panel.appendChild(el("header", null,
      "<strong>我的评论</strong><button class='anno-close' type='button'>&times;</button>"));
    listEl = el("div", { id: "anno-list" });
    panel.appendChild(listEl);
    document.body.appendChild(panel);

    editor = el("div", { id: "anno-editor", class: "anno-ui" });
    editor.innerHTML =
      '<div class="anno-box">' +
      '<h4>写评论</h4><div class="anno-ctx"></div>' +
      '<textarea placeholder="这里写你的意见、疑问或要改的地方…"></textarea>' +
      '<div class="anno-act"><button type="button" class="anno-cancel">取消</button>' +
      '<button type="button" class="anno-save">保存 (⌘/Ctrl+Enter)</button></div>' +
      '<div class="anno-hint">自动存在浏览器里；写完点右下「保存到文件」写回 HTML。</div>' +
      "</div>";
    document.body.appendChild(editor);

    bList.onclick = function () { panel.classList.toggle("open"); };
    panel.querySelector(".anno-close").onclick = function () { panel.classList.remove("open"); };
    bSave.onclick = function () { if (fileHandle) { writeNow(); toast("已写回 ✓"); } else enableAutoSave(); };
    editor.querySelector(".anno-cancel").onclick = closeEditor;
    editor.querySelector(".anno-save").onclick = commitEditor;
    editor.querySelector("textarea").addEventListener("keydown", function (e) {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") commitEditor();
      if (e.key === "Escape") closeEditor();
    });
    editor.addEventListener("click", function (e) { if (e.target === editor) closeEditor(); });
  }

  /* ---------------- 编辑器 ---------------- */
  var pending = null;

  function openEditor(target) {
    pending = target;
    var ctx = editor.querySelector(".anno-ctx");
    ctx.innerHTML =
      (target.section ? "<strong>" + esc(target.section) + "</strong><br>" : "") +
      (target.quote ? "“" + esc(target.quote) + "”" : esc(target.excerpt));
    var ta = editor.querySelector("textarea");
    ta.value = target.existing ? target.existing.text : "";
    editor.classList.add("open");
    setTimeout(function () { ta.focus(); }, 30);
  }
  function closeEditor() { editor.classList.remove("open"); pending = null; }

  function commitEditor() {
    if (!pending) return;
    var text = editor.querySelector("textarea").value.trim();
    if (!text) { closeEditor(); return; }
    if (pending.existing) {
      pending.existing.text = text;
      pending.existing.updated = nowISO();
    } else {
      state.items.push({
        id: uid(), blockId: pending.blockId, section: pending.section,
        excerpt: pending.excerpt, quote: pending.quote || "",
        text: text, created: nowISO()
      });
    }
    closeEditor(); scheduleSave(); render();
  }

  /* ---------------- 渲染 ---------------- */
  function render() {
    document.querySelectorAll(".anno-has").forEach(function (n) { n.classList.remove("anno-has"); });
    document.querySelectorAll("mark.anno-mark").forEach(function (m) {
      var p = m.parentNode; while (m.firstChild) p.insertBefore(m.firstChild, m);
      p.removeChild(m); p.normalize();
    });

    state.items.forEach(function (it) {
      var b = document.querySelector('[data-anno-id="' + CSS_escape(it.blockId) + '"]');
      if (!b) return;
      b.classList.add("anno-has");
      if (it.quote) highlightIn(b, it.quote);
    });

    countEl.textContent = state.items.length;
    countEl.style.display = state.items.length ? "" : "none";

    if (!state.items.length) {
      listEl.innerHTML = '<div class="anno-empty">还没有评论。<br><br>' +
        '把鼠标移到任意段落，点右边的 💬<br>或者选中一段文字，点浮出的「评论选中」。</div>';
      return;
    }
    listEl.innerHTML = "";
    state.items.forEach(function (it) {
      var c = el("div", { class: "anno-card", "data-for": it.blockId });
      c.innerHTML =
        (it.section ? '<div class="anno-sec">' + esc(it.section) + "</div>" : "") +
        '<div class="anno-ex">' +
        (it.quote ? '<span class="anno-q">' + esc(it.quote.slice(0, 110)) + "</span>" : esc(it.excerpt)) +
        "</div>" +
        '<div class="anno-body">' + esc(it.text) + "</div>" +
        '<div class="anno-ops"><button data-act="go">定位</button>' +
        '<button data-act="edit">编辑</button><button data-act="del">删除</button></div>';
      c.querySelector('[data-act="go"]').onclick = function () { gotoBlock(it.blockId); };
      c.querySelector('[data-act="edit"]').onclick = function () {
        openEditor({ blockId: it.blockId, section: it.section, excerpt: it.excerpt, quote: it.quote, existing: it });
      };
      c.querySelector('[data-act="del"]').onclick = function () {
        state.items = state.items.filter(function (x) { return x.id !== it.id; });
        scheduleSave(); render();
      };
      listEl.appendChild(c);
    });
  }

  function CSS_escape(s) { return String(s).replace(/"/g, '\\"'); }

  function highlightIn(block, quote) {
    var walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT, null);
    var node;
    while ((node = walker.nextNode())) {
      var i = node.nodeValue.indexOf(quote);
      if (i < 0) continue;
      var range = document.createRange();
      range.setStart(node, i); range.setEnd(node, i + quote.length);
      var mk = document.createElement("mark"); mk.className = "anno-mark";
      try { range.surroundContents(mk); } catch (e) {}
      return;
    }
  }

  function gotoBlock(id) {
    var b = document.querySelector('[data-anno-id="' + CSS_escape(id) + '"]');
    if (!b) return;
    b.scrollIntoView({ behavior: "smooth", block: "center" });
    b.classList.add("anno-active");
    setTimeout(function () { b.classList.remove("anno-active"); }, 1600);
  }

  /* ---------------- 交互绑定 ---------------- */
  // 任何祖先设了 overflow hidden/auto/scroll，块外的按钮都会被裁掉
  function isClipped(el) {
    var n = el.parentElement;
    while (n && n !== document.body) {
      var cs = getComputedStyle(n);
      if (/hidden|auto|scroll/.test(cs.overflow + " " + cs.overflowX)) return true;
      n = n.parentElement;
    }
    return false;
  }

  function bindBlocks(blocks) {
    blocks.forEach(function (b) {
      if (b.tagName.toLowerCase() === "svg") return; // svg 内不插按钮，用选中或点击整体
      var btn = el("button", { class: "anno-btn-inline anno-ui", type: "button", title: "评论这一段" }, "💬");
      btn.onclick = function (e) {
        e.stopPropagation();
        var d = describe(b);
        openEditor({ blockId: b.getAttribute("data-anno-id"), section: d.section, excerpt: d.excerpt });
      };
      if (getComputedStyle(b).position === "static") b.style.position = "relative";
      b.appendChild(btn);
    });
    // svg / figure 用双击
    document.querySelectorAll("svg.anno-block, figure.anno-block").forEach(function (b) {
      b.addEventListener("dblclick", function () {
        var d = describe(b);
        openEditor({ blockId: b.getAttribute("data-anno-id"), section: d.section, excerpt: d.excerpt });
      });
      b.style.cursor = "copy";
    });
  }

  function bindSelection() {
    document.addEventListener("mouseup", function (e) {
      var t = e.target;
      if (t && t.closest && t.closest(".anno-ui")) return;
      setTimeout(function () {
        var sel = window.getSelection();
        var txt = sel ? norm(sel.toString()) : "";
        if (!txt || txt.length < 2) { selBtn.style.display = "none"; return; }
        var node = sel.anchorNode;
        var block = node && (node.nodeType === 1 ? node : node.parentElement);
        block = block && block.closest("[data-anno-id]");
        if (!block) { selBtn.style.display = "none"; return; }
        var r = sel.getRangeAt(0).getBoundingClientRect();
        selBtn.style.display = "block";
        selBtn.style.left = (window.scrollX + r.left) + "px";
        selBtn.style.top = (window.scrollY + r.bottom + 7) + "px";
        selBtn.onclick = function () {
          var d = describe(block);
          openEditor({ blockId: block.getAttribute("data-anno-id"), section: d.section,
            excerpt: d.excerpt, quote: txt.slice(0, 220) });
          selBtn.style.display = "none";
          sel.removeAllRanges();
        };
      }, 10);
    });
    document.addEventListener("scroll", function () { selBtn.style.display = "none"; }, true);
  }

  /* ---------------- 问题卡 ---------------- */
  function bindQuestions() {
    document.querySelectorAll("[data-question]").forEach(function (q) {
      var key = q.getAttribute("data-question");
      q.classList.add("anno-question");
      var ta = el("textarea", { placeholder: "在这里直接写你的答案…" });
      ta.value = state.answers[key] || "";
      var tip = el("div", { class: "anno-saved" }, state.answers[key] ? "已保存" : "");
      var t;
      ta.addEventListener("input", function () {
        state.answers[key] = ta.value;
        clearTimeout(t);
        tip.textContent = "…";
        t = setTimeout(function () {
          scheduleSave();
          tip.textContent = (serverMode || fileHandle) ? "已写回文件" : "已存在浏览器（未写回文件）";
        }, 400);
      });
      q.appendChild(ta); q.appendChild(tip);
    });
  }

  /* ---------------- 导出与自动写回 ---------------- */
  var fileHandle = null;      // file:// 降级用：已授权的原文件句柄
  var serverMode = false;     // http://127.0.0.1 + annotate-serve.py：静默落盘
  var saveTimer = null;
  var dirty = false;

  function payload() {
    return JSON.stringify({ doc: DOC_ID, title: document.title, saved: nowISO(),
      answers: state.answers, items: state.items }, null, 2);
  }

  function buildFile() {
    // 标了 data-anno-volatile 的容器是脚本运行时生成的（目录、图表等），
    // 其内容不写进文件，否则下次加载会被重复生成一遍。
    // 更稳的做法仍是把生成脚本放在 annotate.js 之后加载。
    var vol = PRISTINE.replace(
      /(<([a-z]+)[^>]*\sdata-anno-volatile[^>]*>)[\s\S]*?(<\/\2>)/gi,
      function (m, open, tag, close) { return open + close; }
    );
    var data = payload();
    var tag = '<script id="annotate-data" type="application/json">\n' + data + "\n<\/script>";
    if (/<script id="annotate-data"[^>]*>[\s\S]*?<\/script>/.test(vol)) {
      return vol.replace(/<script id="annotate-data"[^>]*>[\s\S]*?<\/script>/, tag);
    }
    return vol.replace(/<\/body>/i, tag + "\n</body>");
  }

  /* --- 句柄持久化：授权一次，以后自动写回 --- */
  var DB = "annotate-handles";
  function idb() {
    return new Promise(function (res, rej) {
      if (!window.indexedDB) return rej("no-idb");
      var r = indexedDB.open(DB, 1);
      r.onupgradeneeded = function () { r.result.createObjectStore("h"); };
      r.onsuccess = function () { res(r.result); };
      r.onerror = function () { rej(r.error); };
    });
  }
  function idbPut(k, v) {
    return idb().then(function (db) {
      return new Promise(function (res, rej) {
        var t = db.transaction("h", "readwrite");
        t.objectStore("h").put(v, k);
        t.oncomplete = res; t.onerror = function () { rej(t.error); };
      });
    });
  }
  function idbGet(k) {
    return idb().then(function (db) {
      return new Promise(function (res, rej) {
        var t = db.transaction("h", "readonly");
        var q = t.objectStore("h").get(k);
        q.onsuccess = function () { res(q.result); };
        q.onerror = function () { rej(q.error); };
      });
    });
  }

  async function restoreHandle() {
    if (!window.showOpenFilePicker) return null;
    try {
      var h = await idbGet(DOC_ID);
      if (!h) return null;
      var p = await h.queryPermission({ mode: "readwrite" });
      if (p === "granted") return h;
      // 不主动 request：那需要用户手势，留给按钮
      return null;
    } catch (e) { return null; }
  }

  async function enableAutoSave() {
    if (!window.showOpenFilePicker) {
      toast("此浏览器不支持直接写回，改用「另存为」");
      return saveAs();
    }
    try {
      var picked = await window.showOpenFilePicker({
        types: [{ description: "HTML", accept: { "text/html": [".html", ".htm"] } }]
      });
      var h = picked[0];
      var p = await h.requestPermission({ mode: "readwrite" });
      if (p !== "granted") { toast("没有写入权限"); return; }
      fileHandle = h;
      try { await idbPut(DOC_ID, h); } catch (e) {}
      await writeNow();
      refreshSaveUI();
      toast("已开启自动保存 ✓ 以后改动直接写回这个文件");
    } catch (e) { if (e && e.name !== "AbortError") toast("开启失败：" + e.message); }
  }

  /* --- 服务端静默落盘（annotate-serve.py）--- */
  function probeServer() {
    if (location.protocol !== "http:" && location.protocol !== "https:") return Promise.resolve(false);
    return fetch("/__annotate-ping", { method: "GET" })
      .then(function (r) { return r.ok; })
      .catch(function () { return false; });
  }

  function postToServer() {
    // 只发批注数据，让服务端合并进磁盘上的当前文件。
    // 发整个 buildFile() 会用页面加载时的旧快照覆盖掉外部对文件的修改。
    return fetch("/__annotate-save", {
      method: "POST",
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "X-Annotate-Target": location.pathname,
        "X-Annotate-Mode": "data"
      },
      body: payload()
    }).then(function (r) {
      if (!r.ok) return r.json().then(function (j) { throw new Error(j.error || r.status); });
      dirty = false; refreshSaveUI(); return true;
    }).catch(function (e) { toast("保存失败：" + e.message); return false; });
  }

  async function writeNow() {
    if (serverMode) return postToServer();
    if (!fileHandle) return false;
    try {
      var w = await fileHandle.createWritable();
      await w.write(buildFile());
      await w.close();
      dirty = false;
      refreshSaveUI();
      return true;
    } catch (e) { toast("写回失败：" + e.message); return false; }
  }

  // 任何改动都调它
  function scheduleSave() {
    persistLocal();
    dirty = true;
    refreshSaveUI();
    if (!serverMode && !fileHandle) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(writeNow, 500);
  }

  async function saveAs() {
    var html = buildFile();
    if (window.showSaveFilePicker) {
      try {
        var h = await window.showSaveFilePicker({
          suggestedName: DOC_ID + ".html",
          types: [{ description: "HTML", accept: { "text/html": [".html"] } }]
        });
        var w = await h.createWritable();
        await w.write(html); await w.close();
        toast("已另存 ✓"); return;
      } catch (e) { if (e && e.name === "AbortError") return; }
    }
    var blob = new Blob([html], { type: "text/html" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = DOC_ID + ".html";
    a.click(); URL.revokeObjectURL(a.href);
    toast("已下载");
  }

  /* --- 导出 Markdown（business-alignment 的公共约定） --- */
  function exportMarkdown() {
    var L = ["# " + document.title, "", "导出时间：" + new Date().toLocaleString(), ""];
    var qs = Object.keys(state.answers).filter(function (k) { return (state.answers[k] || "").trim(); });
    if (qs.length) {
      L.push("## 问题回答", "");
      qs.forEach(function (k) {
        var node = document.querySelector('[data-question="' + k + '"] .anno-qtitle');
        L.push("### " + k.toUpperCase() + (node ? " · " + norm(node.textContent) : ""), "", state.answers[k], "");
      });
    }
    if (state.items.length) {
      L.push("## 逐条意见", "");
      state.items.forEach(function (it, i) {
        L.push("### " + (i + 1) + ". " + (it.section || "(无章节)"));
        L.push("");
        L.push("> " + (it.quote ? "选中：" + it.quote : it.excerpt).replace(/\n/g, " "));
        L.push("");
        L.push(it.text, "", "`" + it.blockId + "`", "");
      });
    }
    if (!qs.length && !state.items.length) L.push("（没有任何意见）");
    var t = L.join("\n");
    if (navigator.clipboard) navigator.clipboard.writeText(t).then(function () { toast("Markdown 已复制 ✓"); });
    else { var ta = el("textarea"); ta.value = t; document.body.appendChild(ta); ta.select();
      document.execCommand("copy"); ta.remove(); toast("Markdown 已复制 ✓"); }
  }

  function clearAll() {
    if (!state.items.length && !Object.keys(state.answers).length) { toast("本来就是空的"); return; }
    if (!confirm("清空全部意见和回答？建议先用「导出 Markdown」留个底。\n\n此操作不可撤销。")) return;
    state.items = []; state.answers = {};
    document.querySelectorAll("[data-question] textarea").forEach(function (t) { t.value = ""; });
    scheduleSave(); render();
    toast("已清空");
  }

  function refreshSaveUI() {
    var b = document.getElementById("anno-savebtn");
    if (!b) return;
    if (serverMode) {
      b.textContent = dirty ? "⟳ 保存中…" : "✓ 已落盘";
      b.classList.remove("anno-primary"); b.classList.add("anno-ok");
      b.title = "本地服务已接管：每次改动直接写进这个 HTML 文件，不会弹任何框";
      b.disabled = false;
    } else if (fileHandle) {
      b.textContent = dirty ? "⟳ 写回中…" : "✓ 自动保存";
      b.classList.remove("anno-primary"); b.classList.add("anno-ok");
      b.title = "改动会自动写回这个 HTML 文件";
    } else {
      b.textContent = dirty ? "⚡ 开启自动保存（有未保存）" : "⚡ 开启自动保存";
      b.classList.add("anno-primary"); b.classList.remove("anno-ok");
      b.title = "file:// 下浏览器要求先选一次文件授权。想完全不弹框，用 annotate-serve.py 打开本文档。";
    }
  }

  function toast(msg) {
    var n = el("div", { class: "anno-ui" }, msg);
    n.style.cssText = "position:fixed;left:50%;bottom:76px;transform:translateX(-50%);background:#1c1b19;" +
      "color:#fff;padding:10px 20px;border-radius:9px;font-size:13.5px;z-index:10001;box-shadow:0 5px 18px rgba(0,0,0,.3)";
    document.body.appendChild(n);
    setTimeout(function () { n.remove(); }, 2300);
  }

  /* ---------------- 启动 ---------------- */
  async function init() {
    var embedded = loadEmbedded();
    var local = loadLocal();
    // 取较新的一份；本地通常更新
    if (embedded && local) {
      state = (local.saved || "") >= (embedded.saved || "") ? local : embedded;
    } else { state = local || embedded || state; }
    if (!state.items) state.items = [];
    if (!state.answers) state.answers = {};

    var blocks = collectBlocks();
    buildUI();
    bindBlocks(blocks);
    bindSelection();
    bindQuestions();
    render();
    persistLocal();

    // 优先用本地服务静默落盘；没有服务再看之前授权过的句柄
    serverMode = await probeServer();
    if (!serverMode) fileHandle = await restoreHandle();
    refreshSaveUI();

    // 两种自动模式都没有时才提醒：改动只在浏览器里
    window.addEventListener("beforeunload", function (e) {
      if (serverMode || fileHandle || !dirty) return;
      e.preventDefault(); e.returnValue = "";
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
