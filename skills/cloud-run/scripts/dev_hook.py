#!/usr/bin/env python3
"""云端开发会话的 hook：每收到一次指令重新计时，到检查点提醒一次；拦住误推共享分支。"""
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

NOTE = ("到检查点了。把现有改动提交并推送到 {branch}，在 {dir}/dev/report.md 写下"
        "做完了什么、还剩什么、下一步打算（首行写本轮编号和 done / partial / blocked），然后停下。"
        "没做完是正常的，之后会接着派给你，半成品照实交，不用补成“看起来完成”。")
PROTECTED = re.compile(
    r"\bgit\b[^;&|\n]*\bpush\b[^;&|\n]*[\s:/+](develop|main|master)(?=$|[\s;&|'\"])")


def handle(event, state, minutes, branch, now):
    name = event.get("hook_event_name")
    if name == "UserPromptSubmit":
        state.write_text(json.dumps({"start": now, "fired": False}))
    elif name == "PreToolUse":
        if PROTECTED.search((event.get("tool_input") or {}).get("command", "")):
            return {"hookSpecificOutput": {
                "hookEventName": name, "permissionDecision": "deny",
                "permissionDecisionReason": f"这个任务只能推到 {branch}"}}
    elif name == "PostToolUse":
        s = json.loads(state.read_text()) if state.exists() else {"start": now, "fired": False}
        due = not s["fired"] and now - s["start"] >= minutes * 60
        s["fired"] = s["fired"] or due
        state.write_text(json.dumps(s))
        if due:
            return {"hookSpecificOutput": {
                "hookEventName": name, "additionalContext": NOTE.format(branch=branch, dir=Path(__file__).resolve().parent.name)}}
    return None


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    ev = json.load(sys.stdin)
    out = handle(ev, Path(tempfile.gettempdir()) / f"ct-dev-{ev.get('session_id', 'x')}.json",
                 float(os.environ.get("CT_DEV_CHECKPOINT_MIN", "25")),
                 os.environ.get("CT_DEV_BRANCH", "claude/ct-dev-*"), time.time())
    if out:
        print(json.dumps(out, ensure_ascii=False))
