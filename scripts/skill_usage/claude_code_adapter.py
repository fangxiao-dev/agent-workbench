#!/usr/bin/env python3
"""Capture skill calls and slash commands from a Claude Code install into TSV files.

Host-specific on purpose: only this file knows the Claude Code layout (transcripts under
projects/, history.jsonl, desktop session metadata, installed plugins, bundled skill names).
Counting is in count_usage.py and stays host-neutral. Rules and invocation: README.md.

Usage: python scripts/skill_usage/claude_code_adapter.py <capture-dir> [--until ISO-UTC]
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

SKILL_COLS = [
    "timestamp", "skill", "args", "session_id", "session_title", "project",
    "is_subagent", "agent_file", "archived", "source", "tool_use_id",
]
SLASH_COLS = [
    "timestamp", "command", "category", "args", "session_id", "session_title", "project",
    "is_subagent", "archived", "source",
]
# Category labels are read back by count_usage.py; keep the two files in step.
TYPED = "手打（skill 或插件命令）"
BUILTIN = "内置命令"
TRANSCRIPT = "transcript"
HISTORY_ONLY = "history-only"
COVER_WINDOW_S = 60  # a history entry is covered by a same-command transcript record this many seconds after it

# Claude Code built-in slash commands; counted without checking the skill inventory.
BUILTIN_COMMANDS = {
    "/compact", "/config", "/extra-usage", "/goal", "/list-agents", "/login", "/logout", "/mcp",
    "/model", "/plan", "/plugin", "/rate-limit-options", "/reload-plugins", "/reload-skills",
    "/resume", "/skills", "/status", "/usage",
}
# Skills the desktop app bundles. They are not on disk, so the inventory lists them by name.
BUNDLED_SKILLS = {
    "anthropic-skills:consolidate-memory", "anthropic-skills:docx", "anthropic-skills:explain-usage",
    "anthropic-skills:frontend-design", "anthropic-skills:pdf", "anthropic-skills:pdf-reading",
    "anthropic-skills:pptx", "anthropic-skills:setup-claude", "anthropic-skills:xlsx", "claude-api",
    "code-review", "dataviz", "fewer-permission-prompts", "init", "keybindings-help", "loop",
    "plugin-authoring", "run", "security-review", "simplify", "update-config", "workflow-authoring",
}
CMD_TAG = re.compile(r"<command-name>(/[^<]*)</command-name>")
ARGS_TAG = re.compile(r"<command-args>(.*?)</command-args>", re.S)
FRONTMATTER_NAME = re.compile(r"^name:\s*(.+?)\s*$", re.M)


def clean(value) -> str:
    # One TSV cell per line: tabs and line breaks are written as \t and \n, other separators as spaces.
    text = "" if value is None else str(value)
    text = text.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    return re.sub(r"[\u2028\u2029\x0b\x0c\x1c-\x1e\x85]", " ", text).strip()


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def frontmatter_name(path: Path) -> str | None:
    text = path.read_text(encoding="utf-8", errors="replace")
    end = text.find("\n---", 3)
    head = text[:end] if text.startswith("---") and end > 0 else ""
    match = FRONTMATTER_NAME.search(head)
    return match.group(1).strip().strip("\"'") if match else None


def epoch(ts: str) -> float | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def iso_from_ms(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


def encode_project(path_text: str) -> str:
    # Fallback for a session with no transcript file; transcript folder names are used whenever they exist.
    return re.sub(r"[^A-Za-z0-9-]", "-", path_text)


def default_meta_root() -> Path:
    candidates = [
        Path(os.environ.get("APPDATA", "")) / "Claude" / "claude-code-sessions",
        Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions",
        Path.home() / ".config" / "Claude" / "claude-code-sessions",
    ]
    return next((c for c in candidates if c.exists()), candidates[0])


def app_metadata(meta_root: Path) -> dict[str, dict]:
    """Desktop-app session metadata keyed by CLI session id: title and archived flag."""
    if not meta_root.exists():
        return {}
    archived_local: set[str] = set()
    for idx in meta_root.rglob("archived-sessions.idx"):
        archived_local.update((read_json(idx) or {}).get("archived", []))
    meta: dict[str, dict] = {}
    for path in meta_root.rglob("local_*.json"):
        data = read_json(path)
        if isinstance(data, dict) and data.get("cliSessionId"):
            meta[data["cliSessionId"]] = {
                "title": clean(data.get("title")),
                "archived": bool(data.get("isArchived")) or data.get("sessionId") in archived_local,
            }
    return meta


def tool_uses(node):
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if item.get("type") == "tool_use":
                yield item
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def user_texts(obj: dict) -> list[str]:
    # Only text the user typed: text blocks of a user message. Tool results are not counted.
    message = obj.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return []


def category(command: str) -> str:
    return BUILTIN if command in BUILTIN_COMMANDS else TYPED


def resolve(copies: list, meta: dict, session_project: dict) -> dict:
    """Pick one row among the copies of one call.

    copies: [(sessionId the record names, session of the file it sits in, row)]. Forks copy
    records verbatim, so the session that most copies name is the origin. The origin's own
    transcript copy is used when present, else the first copy in path order.
    """
    claims = Counter(claim for claim, _, _ in copies)
    origin = max(claims, key=claims.get)
    own = [row for claim, path_session, row in copies if claim == origin and path_session == origin]
    row = (own or [row for claim, _, row in copies if claim == origin])[0]
    info = meta.get(origin, {})
    return {
        **row,
        "session_id": origin,
        "session_title": info.get("title", ""),
        "archived": "yes" if info.get("archived") else "",
        "project": session_project.get(origin) or row["project"],
    }


def capture_transcripts(projects: Path, meta: dict, until: str | None):
    skill_copies: dict = {}     # tool_use id -> [(claimed session, file session, row)]
    slash_copies: dict = {}     # (message uuid, command) -> [(claimed session, file session, row)]
    tag_times: dict = {}        # (session, command) -> epoch seconds of typed commands in that session's own transcript
    session_project: dict = {}  # session id -> project folder, from its top-level transcript
    files = {"top": 0, "sub": 0}
    # Sorted, so the same data always produces the same output.
    for path in sorted(projects.rglob("*.jsonl")):
        rel = path.relative_to(projects).parts
        is_sub = "subagents" in rel
        session = rel[1] if is_sub else path.stem
        project = rel[0]
        files["sub" if is_sub else "top"] += 1
        if not is_sub:
            session_project.setdefault(session, project)
        with path.open(encoding="utf-8", errors="replace") as f:
            for ln, line in enumerate(f):
                if "Skill" not in line and "<command-name>/" not in line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                ts = obj.get("timestamp") if isinstance(obj, dict) else None
                # Only message records carry a timestamp; records without one are skipped.
                if not isinstance(ts, str) or not ts or (until and ts >= until):
                    continue
                claim = obj.get("sessionId") or session
                for tu in tool_uses(obj):
                    name = tu.get("name") or ""
                    if name != "Skill" and not name.endswith("__Skill"):
                        continue
                    inp = tu.get("input") if isinstance(tu.get("input"), dict) else {}
                    tid = tu.get("id") or f"{path}:{ln}"
                    skill_copies.setdefault(tid, []).append((claim, session, {
                        "timestamp": ts, "skill": clean(inp.get("skill")) or "(empty)",
                        "args": clean(inp.get("args")), "project": project,
                        "is_subagent": "yes" if is_sub else "", "agent_file": path.name if is_sub else "",
                        "source": TRANSCRIPT, "tool_use_id": tid,
                    }))
                if obj.get("type") != "user":
                    continue
                epoch_ts = epoch(ts)
                for text in user_texts(obj):
                    args_match = ARGS_TAG.search(text)
                    for command in CMD_TAG.findall(text):
                        if claim == session and epoch_ts is not None:
                            tag_times.setdefault((session, command), []).append(epoch_ts)
                        slash_copies.setdefault((obj.get("uuid") or f"{path}:{ln}", command), []).append((claim, session, {
                            "timestamp": ts, "command": command, "category": category(command),
                            "args": clean(args_match.group(1)) if args_match else "",
                            "project": project, "is_subagent": "yes" if is_sub else "",
                            "source": TRANSCRIPT,
                        }))
    skills = [resolve(copies, meta, session_project) for copies in skill_copies.values()]
    slashes = [resolve(copies, meta, session_project) for copies in slash_copies.values()]
    return skills, slashes, tag_times, files, session_project


def capture_history(history: Path, meta: dict, tag_times: dict, session_project: dict, until: str | None):
    rows, lines = [], 0
    if not history.exists():
        return rows, lines
    with history.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            lines += 1
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            display = entry.get("display") if isinstance(entry, dict) else None
            ms = entry.get("timestamp") if isinstance(entry, dict) else None
            if not isinstance(display, str) or not display.startswith("/") or not isinstance(ms, (int, float)):
                continue
            ts = iso_from_ms(ms)
            if until and ts >= until:
                continue
            session = entry.get("sessionId") or ""
            parts = display.split(None, 1)
            command = parts[0]
            # A typed command is also written to its session transcript just after it is entered.
            if any(0 <= t - ms / 1000 <= COVER_WINDOW_S for t in tag_times.get((session, command), [])):
                continue
            info = meta.get(session, {})
            rows.append({
                "timestamp": ts, "command": command, "category": category(command),
                "args": clean(parts[1]) if len(parts) > 1 else "", "session_id": session,
                "session_title": info.get("title", ""),
                "project": session_project.get(session) or encode_project(clean(entry.get("project"))),
                "is_subagent": "", "archived": "yes" if info.get("archived") else "",
                "source": HISTORY_ONLY,
            })
    return rows, lines


def host_inventory(claude_home: Path) -> set[str]:
    names = set(BUNDLED_SKILLS)
    for md in (claude_home / "skills").glob("*/SKILL.md"):
        if md.parent.name.startswith("."):
            continue
        names.add(md.parent.name)
        if name := frontmatter_name(md):
            names.add(name)
    installed = read_json(claude_home / "plugins" / "installed_plugins.json") or {}
    for key, installs in (installed.get("plugins") or {}).items():
        plugin = key.split("@", 1)[0]
        for install in installs:
            root = install.get("installPath")
            if not root:
                continue
            for md in (Path(root) / "skills").glob("*/SKILL.md"):
                names.add(f"{plugin}:{md.parent.name}")
                if name := frontmatter_name(md):
                    names.add(f"{plugin}:{name}")
    return names


def write_tsv(path: Path, cols: list[str], rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: tuple(str(r.get(k, "")) for k in
                                             ("timestamp", "session_id", "tool_use_id", "command", "skill", "args")))
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(cols) + "\n")
        for row in rows:
            f.write("\t".join(clean(row.get(c, "")) for c in cols) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Capture Claude Code skill and slash-command records.")
    parser.add_argument("out_dir", type=Path, help="folder to write the TSV files, inventory and meta")
    parser.add_argument("--until", help="skip records at or after this UTC time, e.g. 2026-12-13T22:50:48.924Z")
    parser.add_argument("--claude-home", type=Path, default=Path.home() / ".claude")
    parser.add_argument("--meta-root", type=Path, default=default_meta_root())
    args = parser.parse_args(argv)
    if args.until:
        seconds = epoch(args.until)
        if seconds is None:
            parser.error("--until needs an ISO time such as 2026-12-13T22:50:48.924Z")
        # Same format as the transcript timestamps, so the string comparison is exact.
        args.until = iso_from_ms(round(seconds * 1000))

    home = args.claude_home
    meta = app_metadata(args.meta_root)
    skills, slashes, tag_times, files, session_project = capture_transcripts(home / "projects", meta, args.until)
    history, history_lines = capture_history(home / "history.jsonl", meta, tag_times, session_project, args.until)
    slashes += history

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_tsv(args.out_dir / "skill_call_records.tsv", SKILL_COLS, skills)
    write_tsv(args.out_dir / "slash_call_records.tsv", SLASH_COLS, slashes)
    inventory = sorted(host_inventory(home))
    (args.out_dir / "inventory.txt").write_text("\n".join(inventory) + "\n", encoding="utf-8", newline="\n")
    meta_out = {
        "until": args.until or "",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "transcript_files": files,
        "history_lines": history_lines,
        "app_sessions": len(meta),
        "archived_sessions": sum(1 for v in meta.values() if v["archived"]),
    }
    (args.out_dir / "meta.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=1) + "\n",
                                            encoding="utf-8", newline="\n")
    print(f"skill rows {len(skills)}, slash rows {len(slashes)} (history-only {len(history)}), "
          f"inventory {len(inventory)} host names, transcript files {files}, history lines {history_lines}")
    print(f"wrote {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
