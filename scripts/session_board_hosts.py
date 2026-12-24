"""Host adapters: everything that knows how a particular agent host stores sessions.

The board core (sync, items, summaries, chat) only talks to this interface, so adding a host
(e.g. Codex) means writing one adapter instead of touching board logic.

    data source (host files/CLI)  ->  adapter  ->  board state (SQLite)  ->  board UI / tools
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

UUID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.I)
HEAD_BYTES = 256 * 1024
TAIL_BYTES = 256 * 1024
REF = re.compile(rb'"requestSessionId"\s*:\s*"([0-9a-f-]{36})"', re.I)
# `claude agents` states of a background session, in the board's words.
BACKGROUND_STATES = {"done": "已结束", "blocked": "待输入", "failed": "失败", "stopped": "已停止", "working": "运行中"}


@dataclass(frozen=True)
class Source:
    """One transcript file as the adapter sees it."""
    path: Path
    ident: str
    entrypoint: str = ""
    human: int = 0
    fork_of: str = ""


class HostAdapter:
    """Contract for a session host. Implement these five operations and the board works."""

    name = "generic"

    def transcripts(self, home: Path) -> list[Path]:
        raise NotImplementedError

    def classify(self, path: Path) -> tuple[str, int, str]:
        """(entrypoint, human_started, session this file rewinds, forks or compacts from)"""
        raise NotImplementedError

    def live(self, home: Path) -> dict[str, dict]:
        """session id -> {status, link, name}; only sessions the host can confirm right now."""
        raise NotImplementedError

    def auto_title(self, record: dict) -> str:
        """Host-generated title on one transcript line; never the user's own (that one is in hints)."""
        return ""

    def find_auto_title(self, path: Path) -> str:
        """The newest host-generated title anywhere in a transcript."""
        return ""

    def resume_command(self, ident: str, path: Path, cwd: str, live: dict) -> str:
        """Shell command that reopens a session that has no link; empty when the host has none."""
        return ""

    def runs_tools(self, record: dict) -> bool | None:
        """Whether this line shows the agent has its own working tools; None when it says nothing about tools."""
        return None

    def find_mirror(self, path: Path) -> bool:
        return False

    def deleted_mirror(self, user_texts: list[str]) -> bool:
        """Best guess from cached user messages, for copies stored before mirrors were recognised and since deleted."""
        return False

    def describe(self, source: Source) -> dict:
        """Host-specific fields stored per item; the core treats them as opaque."""
        return {"entrypoint": source.entrypoint, "human": source.human, "fork_of": source.fork_of}

    worker_paths: tuple[str, ...] = ()
    uses_temp = False          # True for hosts whose one-off workers run in the OS temp dir
    injected_prefixes: tuple[str, ...] = ()   # harness traffic that looks like a user line but is not

    def hints(self, record: dict) -> tuple[str, str]:
        """(title, cwd) carried by one transcript line; either may be empty."""
        return "", ""

    def message(self, record: dict) -> tuple[str, str, str] | None:
        """(role, text, timestamp) when the line is conversation; None for bookkeeping and wrappers."""
        return None

    def clean_text(self, text: str) -> str:
        """Undo this host's storage wrappers before text is shown."""
        return text

    def is_side_chat(self, title: str) -> bool:
        """A side question next to a session: not a card of its own, and it does not continue that session."""
        return False

    def is_background(self, title: str, entrypoint: str, human: int, cwd: str = "") -> bool:
        """Whether an item is a worker/sub session that should stay off the board."""
        if (entrypoint or "").startswith("sdk") or (not title and not human) or self.is_side_chat(title):
            return True
        roots = (tempfile.gettempdir(), *self.worker_paths) if self.uses_temp else self.worker_paths
        return any(under(cwd, root) for root in roots)


def under(path: str, root: str) -> bool:
    if not path or not root:
        return False
    return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(os.path.abspath(root)) + os.sep)


PASTED = re.compile(r"^<pasted_content[^>]*>\s*", re.I)
INJECTED_TAG = re.compile(r"^<[a-z][a-z0-9_-]*[\s>]", re.I)


def user_text(record: dict) -> str:
    """The text a transcript line carries, with this host's paste wrapper removed."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = chr(10).join(str(block.get("text", "")) for block in content
                            if isinstance(block, dict) and block.get("type") == "text")
    else:
        return ""
    return strip_pasted(text).lstrip()


def strip_pasted(text: str) -> str:
    text = PASTED.sub("", str(text).strip()).strip()
    if text.lower().endswith("</pasted_content>"):
        text = text[:-len("</pasted_content>")].strip()
    return text


class ClaudeDesktopHost(HostAdapter):
    """Claude Code / Claude Desktop: JSONL transcripts under ~/.claude/projects plus a live-agent CLI."""

    name = "claude-desktop"
    uses_temp = True   # one-off CLI workers (magpie and friends) run inside the OS temp dir
    # Harness traffic that arrives as a "user" line but is not the human: system notices, command echoes,
    # relays between sessions. Extend here rather than editing the parser.
    injected_prefixes = ("[Request interrupted", "[SYSTEM NOTIFICATION", "[SUGGESTION MODE",
                         "Another Claude session sent a message")

    def hints(self, record: dict) -> tuple[str, str]:
        title = record.get("customTitle") if record.get("type") == "custom-title" else None
        cwd = record.get("cwd")
        return (title[:200] if isinstance(title, str) else "",
                cwd[:1000] if isinstance(cwd, str) else "")

    work_tools = frozenset(("Read", "Edit", "Write", "Bash", "PowerShell", "Glob", "Grep", "Agent", "Task"))

    def runs_tools(self, record: dict) -> bool | None:
        shape = record.get("shape") if record.get("type") == "api-request-shape" else None
        tools = shape.get("tools") if isinstance(shape, dict) else None
        if not isinstance(tools, list) or not tools:
            return None
        # A gateway may serve the built-in tools over MCP, where they are named mcp__<server>__<tool>.
        names = [str(t.get("name") or "") for t in tools if isinstance(t, dict)]
        return any((n.rsplit("__", 1)[-1] if n.startswith("mcp__") else n) in self.work_tools for n in names)

    def find_mirror(self, path: Path) -> bool:
        # A CLI transcript whose requests never offer a working tool is a program relaying another conversation
        # through Claude Code. One request with tools settles it, since a real session also sends bare side requests.
        bare = False
        with path.open("rb") as stream:
            for line in stream:
                if b'"api-request-shape"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                works = self.runs_tools(record) if isinstance(record, dict) else None
                if works:
                    return False
                bare = bare or works is False
        return bare

    def deleted_mirror(self, user_texts: list[str]) -> bool:
        return not user_texts

    def is_side_chat(self, title: str) -> bool:
        return (title or "").strip() == "Side chat"   # Desktop's default name; a renamed one is a normal session

    def auto_title(self, record: dict) -> str:
        title = record.get("aiTitle") if record.get("type") == "ai-title" else None
        return title[:200] if isinstance(title, str) else ""

    def find_auto_title(self, path: Path) -> str:
        found = ""
        with path.open("rb") as stream:
            for line in stream:
                if b'"ai-title"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    found = self.auto_title(record) or found
        return found

    def resume_command(self, ident: str, path: Path, cwd: str, live: dict) -> str:
        if live.get("attach"):
            return f"claude attach {live['attach']}"
        if not UUID.fullmatch(ident):
            return ""
        command = f"claude --resume {ident}"
        # cwd comes from the transcript, so it is untrusted: quote it, and drop it if it could break the line.
        if not cwd or not cwd.isprintable():
            return command
        # --resume looks the session up by project directory; the latest cwd may be a subdirectory of it.
        project = path.parent.name.lower()
        folder = next((str(d) for d in (Path(cwd), *Path(cwd).parents)
                       if re.sub(r"[^A-Za-z0-9]", "-", str(d)).lower() == project), cwd)
        return f"cd {quote_dir(folder, os.name == 'nt')}; {command}"

    def message(self, record: dict) -> tuple[str, str, str] | None:
        kind = record.get("type")
        if kind not in ("user", "assistant") or record.get("isSidechain") or record.get("isMeta"):
            return None
        message = record.get("message")
        if not isinstance(message, dict) or message.get("role") != kind:
            return None
        content = message.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = chr(10).join(str(block.get("text", "")) for block in content
                             if isinstance(block, dict) and block.get("type") == "text")
        else:
            return None
        text = strip_pasted(text)
        # Injected wrappers (<task-notification>, <system-reminder>, ...) are not conversation.
        if not text or (kind == "user" and (INJECTED_TAG.match(text) or text.startswith(self.injected_prefixes))):
            return None
        if kind == "assistant" and text.lower().rstrip(".") == "no response requested":
            return None
        return kind, text[:2000], str(record.get("timestamp") or "")[:40]

    def clean_text(self, text: str) -> str:
        return strip_pasted(text)

    def transcripts(self, home: Path) -> list[Path]:
        projects = home / "projects"
        if not projects.is_dir():
            return []
        return [p for p in projects.glob("*/*.jsonl") if UUID.fullmatch(p.stem)]

    def classify(self, path: Path) -> tuple[str, int, str]:
        entry, human, parent = "", -1, ""
        refs: dict[str, int] = {}

        def scan(block: bytes, meta: bool) -> None:
            nonlocal entry, human
            lines = block.splitlines()
            for line in (lines[:400] if meta else lines):
                try:
                    record = json.loads(line)
                except ValueError:  # includes the line cut off at the window edge
                    continue
                if not isinstance(record, dict):
                    continue
                if meta:
                    if not entry and isinstance(record.get("entrypoint"), str):
                        entry = record["entrypoint"][:40]
                    if human < 0 and record.get("type") == "user" and not record.get("isMeta"):
                        # A worker launched by another agent gets its whole brief as the first "user"
                        # turn — a pasted block starting with "Human:" and carrying a system prompt, or
                        # a history dump. It carries an origin, but the human did not start it.
                        text = user_text(record)
                        launched = text.startswith(("Human:", "<conversation_history"))
                        human = int(isinstance(record.get("origin"), dict) and not launched)
                ref = record.get("requestSessionId")
                if isinstance(ref, str) and UUID.fullmatch(ref) and ref != path.stem:
                    refs[ref] = refs.get(ref, 0) + 1

        with path.open("rb") as stream:
            scan(stream.read(HEAD_BYTES), True)
            # Compaction starts a new transcript that replays the whole conversation and only then
            # points back at the episode it continues, so the newest link has to be read from the tail.
            size = path.stat().st_size
            if size > HEAD_BYTES:
                stream.seek(size - TAIL_BYTES)
                scan(stream.read().split(b"\n", 1)[-1], False)
            if not refs and size > HEAD_BYTES:
                # Compaction and forks replay the history, so the pointer back sits mid-file and only
                # a full pass finds it. This runs once per transcript, when the item is first seen.
                stream.seek(0)
                for match in REF.finditer(stream.read()):
                    ref = match.group(1).decode().lower()
                    if ref != path.stem:
                        refs[ref] = refs.get(ref, 0) + 1
        if refs:
            parent = max(refs, key=refs.get)
        if entry == "cli" and self.find_mirror(path):
            entry = "sdk-relay"   # the "sdk" prefix makes it background, with no resume command
        return entry, max(human, 0), parent

    def live(self, home: Path) -> dict[str, dict]:
        result: dict[str, dict] = {}
        cli = shutil.which("claude") if home.resolve() == (Path.home() / ".claude").resolve() else None
        agents = None
        if cli:
            try:
                out = subprocess.run([cli, "agents", "--json", "--all"], capture_output=True, text=True,
                                     encoding="utf-8", timeout=10, check=True)
                rows = json.loads(out.stdout)
                if isinstance(rows, list):
                    agents = {r["sessionId"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("sessionId"), str)}
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        for file in (home / "sessions").glob("*.json"):
            try:
                if file.is_symlink():
                    continue
                data = json.loads(file.read_text(encoding="utf-8"))
                ident, host = data.get("sessionId"), data.get("hostSessionId")
                if not isinstance(ident, str) or not UUID.fullmatch(ident):
                    continue
                observed = agents.get(ident) if agents is not None else (data if time.time() - file.stat().st_mtime <= 300 else None)
                if not observed:
                    continue
                conversation = host if isinstance(host, str) else ""
                link = "claude://claude.ai/epitaxy/" + conversation if re.fullmatch(r"local_[0-9a-f-]{36}", conversation, re.I) else ""
                # The Desktop conversation id outlives a compaction while the transcript id changes,
                # so it names the earlier transcript this one continues ("" once they are the same episode).
                previous = conversation[6:] if conversation and conversation[6:].lower() != ident.lower() else ""
                result[ident] = {"status": agent_status(observed), "link": link, "name": str(data.get("name") or "")[:200],
                                 "previous": previous, "attach": attach_id(observed)}
            except (OSError, ValueError, TypeError):
                continue
        # Finished background sessions have no session file any more; the CLI still lists them.
        for ident, row in (agents or {}).items():
            if ident not in result and row.get("kind") == "background" and UUID.fullmatch(ident):
                result[ident] = {"status": agent_status(row), "link": "", "name": str(row.get("name") or "")[:200],
                                 "previous": "", "attach": attach_id(row)}
        return result


def quote_dir(path: str, windows: bool) -> str:
    if not windows:
        return shlex.quote(path)
    # PowerShell also ends a single-quoted string at the typographic quotes, so double those as well.
    return "'" + re.sub("['\u2018\u2019\u201a\u201b]", lambda m: m[0] * 2, path) + "'"


def agent_status(row: dict) -> str:
    live = {"busy": "运行中", "idle": "空闲"}.get(row.get("status"), "未知")
    state = row.get("state")
    if row.get("kind") != "background" or (live == "运行中" and state != "blocked"):
        return live
    return BACKGROUND_STATES.get(state, live)


def attach_id(row: dict) -> str:
    ident = row.get("id")
    ok = row.get("kind") == "background" and isinstance(ident, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", ident)
    return ident if ok else ""


HOSTS = {ClaudeDesktopHost.name: ClaudeDesktopHost}


def get_host(name: str = ClaudeDesktopHost.name) -> HostAdapter:
    try:
        return HOSTS[name]()
    except KeyError as exc:
        raise ValueError(f"未知宿主 {name}") from exc
