#!/usr/bin/env python3
"""
annotate-serve.py — 让批注真正做到「写完即落盘」的本地小服务。

为什么需要它：
  file:// 下浏览器禁止 JS 直接写本地文件；File System Access API 第一次必须弹
  文件选择框授权，这是安全模型的硬规定，绕不过去。
  改成 http://127.0.0.1 由服务端落盘，就能零弹窗静默保存。

用法：
  python annotate-serve.py                  # 服务当前目录，自动开浏览器
  python annotate-serve.py doc.html         # 服务该文件所在目录并直接打开它
  python annotate-serve.py --port 8777 --no-open

零依赖，只用标准库。Ctrl+C 停止。
"""
import argparse
import http.server
import json
import os
import re
import socket
import socketserver
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
PING = "/__annotate-ping"
SAVE = "/__annotate-save"


def log(msg):
    print(f"  [{datetime.now():%H:%M:%S}] {msg}", flush=True)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    # 安静一点：只报我们关心的请求
    def log_message(self, format, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == PING:
            return self._json(200, {"ok": True, "root": str(ROOT)})
        return super().do_GET()

    def do_POST(self):
        if self.path.split("?")[0] != SAVE:
            return self._json(404, {"error": "unknown endpoint"})

        target = self.headers.get("X-Annotate-Target", "")
        if not target:
            return self._json(400, {"error": "missing X-Annotate-Target"})

        # 只允许写服务目录内的 .html，挡住路径穿越
        rel = target.lstrip("/").split("?")[0]
        try:
            dest = (ROOT / rel).resolve()
            dest.relative_to(ROOT.resolve())
        except (ValueError, OSError):
            log(f"拒绝越界写入: {rel}")
            return self._json(403, {"error": "path escapes served directory"})
        if dest.suffix.lower() not in (".html", ".htm"):
            return self._json(403, {"error": "only .html may be written"})
        if not dest.exists():
            return self._json(404, {"error": "target does not exist"})

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return self._json(400, {"error": "empty body"})
        body = self.rfile.read(length)

        # 关键：客户端只发批注数据，服务端把它合并进磁盘上的当前文件。
        # 不接收整个 HTML —— 否则页面加载后对文件的任何外部修改，
        # 都会被浏览器里那份陈旧的快照覆盖掉。
        mode = self.headers.get("X-Annotate-Mode", "full")
        if mode == "data":
            try:
                current = dest.read_text(encoding="utf-8")
            except OSError as e:
                return self._json(500, {"error": f"read failed: {e}"})
            payload = body.decode("utf-8")
            tag = ('<script id="annotate-data" type="application/json">\n'
                   + payload + "\n</script>")
            pat = re.compile(r'<script id="annotate-data"[^>]*>.*?</script>', re.S)
            if pat.search(current):
                merged = pat.sub(lambda _: tag, current, count=1)
            elif re.search(r"</body>", current, re.I):
                merged = re.sub(r"</body>", tag + "\n</body>", current, count=1, flags=re.I)
            else:
                merged = current + "\n" + tag
            data = merged.encode("utf-8")
        else:
            data = body

        # 原子写：先写临时文件再替换，中途断电不会毁掉原文件
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dest)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            log(f"写入失败 {rel}: {e}")
            return self._json(500, {"error": str(e)})

        log(f"已保存 {rel}  ({len(data) / 1024:.0f} KB)")
        return self._json(200, {"ok": True, "bytes": len(data)})


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def free_port(preferred):
    for p in [preferred] + list(range(preferred + 1, preferred + 40)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit("找不到可用端口")


def main():
    global ROOT
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("target", nargs="?", default=".", help="要服务的目录，或直接给一个 .html")
    ap.add_argument("--port", type=int, default=8777)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    t = Path(args.target).resolve()
    open_file = None
    if t.is_file():
        ROOT, open_file = t.parent, t.name
    elif t.is_dir():
        ROOT = t
    else:
        raise SystemExit(f"找不到：{t}")

    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}/" + (open_file or "")

    print()
    print("  批注服务已启动 —— 评论会直接落盘，不弹任何框")
    print(f"  目录  {ROOT}")
    print(f"  地址  {url}")
    print("  按 Ctrl+C 停止")
    print()

    srv = Server(("127.0.0.1", port), Handler)
    if not args.no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
