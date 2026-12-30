"""A local, read-only observer for Claude session transcripts."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
try:
    from scripts import session_board_chat, session_board_hosts, session_board_summary
except ModuleNotFoundError:
    import session_board_chat
    import session_board_hosts
    import session_board_summary
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HTML = Path(__file__).with_name("session_board.html")
WEEK = 7 * 86400
INITIAL_BYTES = 128 * 1024
HEAD_BYTES = 256 * 1024
MAX_LINE = 4 * 1024 * 1024
UUID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.I)
SYNC_LOCK = threading.Lock()
HOST = session_board_hosts.get_host()   # swap here to support another host
LIVE_LOCK = threading.Lock()
LIVE_CACHE = {}
# The 12 preset tag colors; a new tag must pick one of these so tags stay distinguishable.
TAG_COLORS = ("#7BAEE8", "#6489DB", "#59B8CA", "#55B8A5", "#83C9A1", "#A7B974",
              "#DFC174", "#E5A36E", "#DF8585", "#D58DB3", "#AC9BDF", "#97A6BA")
MAX_TAGS = 3   # per session, as shown on the card
ATTENTION_TTL = 24 * 3600   # a summary's "needs you" flag expires after a day without messages
PENDING_KINDS = ("blocked", "decision", "risk")   # routine actions stay visible but are not pending


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS items (
      id TEXT PRIMARY KEY, path TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', cwd TEXT NOT NULL DEFAULT '',
      source_time REAL NOT NULL DEFAULT 0, cursor INTEGER NOT NULL DEFAULT 0, identity TEXT NOT NULL DEFAULT '',
      generation INTEGER NOT NULL DEFAULT 0, limited INTEGER NOT NULL DEFAULT 0,
      prefix_len INTEGER NOT NULL DEFAULT 0, prefix_hash TEXT NOT NULL DEFAULT '', aligning INTEGER NOT NULL DEFAULT 0, entrypoint TEXT, human INTEGER NOT NULL DEFAULT 0, fork_of TEXT,
      state TEXT NOT NULL DEFAULT '待查看', group_name TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
      hidden INTEGER NOT NULL DEFAULT 0, read_generation INTEGER NOT NULL DEFAULT 0, read_cursor INTEGER NOT NULL DEFAULT 0,
      read_at REAL, synced_at REAL, error TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS events (
      item_id TEXT NOT NULL, generation INTEGER NOT NULL, position INTEGER NOT NULL,
      kind TEXT NOT NULL, text TEXT NOT NULL, event_time TEXT NOT NULL DEFAULT '',
      PRIMARY KEY(item_id, generation, position)
    );
    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS usage (at REAL NOT NULL, kind TEXT NOT NULL,
      in_tokens INTEGER NOT NULL DEFAULT 0, out_tokens INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS summaries (
      item_id TEXT PRIMARY KEY, generation INTEGER NOT NULL, position INTEGER NOT NULL,
      summary TEXT NOT NULL, attention TEXT NOT NULL, created_at REAL NOT NULL,
      error TEXT NOT NULL DEFAULT '', attempted_at REAL NOT NULL DEFAULT 0,
      kind TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS tags (
      id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, color TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS item_tags (
      item_id TEXT NOT NULL, tag_id INTEGER NOT NULL, PRIMARY KEY(item_id, tag_id)
    );
    """)
    with db:
        db.execute('BEGIN IMMEDIATE')
        # One-time: the single free-text group each item used to carry becomes a real tag.
        if not db.execute("SELECT 1 FROM meta WHERE key='tags'").fetchone():
            if 'group_name' in {row['name'] for row in db.execute('PRAGMA table_info(items)')}:
                names = [row[0] for row in db.execute(
                    "SELECT DISTINCT group_name FROM items WHERE group_name<>'' ORDER BY group_name")]
                for index, name in enumerate(names):
                    db.execute("INSERT OR IGNORE INTO tags(name,color) VALUES(?,?)", (name, TAG_COLORS[index % len(TAG_COLORS)]))
                db.execute("INSERT OR IGNORE INTO item_tags(item_id,tag_id) "
                           "SELECT id,(SELECT id FROM tags WHERE name=items.group_name) FROM items WHERE group_name<>''")
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('tags','1')")
        for table, columns in {
            'items': {'prefix_len': 'INTEGER NOT NULL DEFAULT 0', 'prefix_hash': "TEXT NOT NULL DEFAULT ''",
                      'aligning': 'INTEGER NOT NULL DEFAULT 0', 'entrypoint': 'TEXT', 'fork_of': 'TEXT',
                      'human': 'INTEGER NOT NULL DEFAULT 0', 'fork_of': 'TEXT', 'ai_title': "TEXT NOT NULL DEFAULT ''",
                      'state_at': 'REAL NOT NULL DEFAULT 0',
                      'attention_generation': 'INTEGER NOT NULL DEFAULT -1', 'attention_position': 'INTEGER NOT NULL DEFAULT -1'},
            'summaries': {'attempted_at': 'REAL NOT NULL DEFAULT 0', 'kind': "TEXT NOT NULL DEFAULT ''"},
        }.items():
            existing = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
            for name, definition in columns.items():
                if name not in existing:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
    return db


def classify(path: Path) -> tuple[str, int, str]:
    """Host-specific metadata for one transcript, via the active adapter."""
    return HOST.classify(path)


def sync_file(db: sqlite3.Connection, path: Path, now: float) -> None:
    ident = path.stem
    if not UUID.fullmatch(ident):
        return
    info = path.stat()
    if not path.is_file() or path.is_symlink():
        return
    row = db.execute("SELECT * FROM items WHERE id=?", (ident,)).fetchone()
    identity = f"{info.st_dev}:{info.st_ino}"
    prefix_len = row['prefix_len'] if row else 0
    with path.open('rb') as probe:
        prefix = probe.read(prefix_len or min(256, info.st_size))
    prefix_changed = bool(row and prefix_len and hashlib.sha256(prefix).hexdigest() != row['prefix_hash'])
    reset = bool(row and (row["identity"] != identity or info.st_size < row["cursor"] or prefix_changed))
    if reset:
        with path.open('rb') as probe:
            prefix = probe.read(min(256, info.st_size))
    prefix_len = len(prefix)
    prefix_hash = hashlib.sha256(prefix).hexdigest() if prefix else ''
    generation = row["generation"] + int(reset) if row else 0
    start = row['cursor'] if row and not reset else max(0, info.st_size - INITIAL_BYTES)
    limited = bool(row['limited']) if row and not reset else bool(start)
    aligning = bool(row['aligning']) if row and not reset else bool(start)
    events = deque(maxlen=40)
    event_count = 0
    warning = row['error'] if row and not reset and row['error'].startswith('部分') else ''
    title = row["title"] if row else ""
    cwd = row["cwd"] if row else ""
    ai_title = row["ai_title"] if row else ""
    shapes = set()
    with path.open("rb") as stream:
        stream.seek(start)
        if aligning:
            alignment = stream.readline(MAX_LINE + 1)
            if alignment.endswith(b'\n'):
                aligning = False
                start = stream.tell()
            elif (not row or reset) and info.st_size <= MAX_LINE:
                stream.seek(0)
                start = 0
                aligning = False
            else:
                # Initial window fell inside an oversized unfinished record.
                start = stream.tell()
                warning = '部分过大记录正在跳过'
        cursor = start
        def pump(stop_at, track):
            nonlocal cursor, title, ai_title, cwd, limited, warning, event_count, aligning
            while not aligning:
                position = stream.tell()
                if stop_at is not None and position >= stop_at:
                    break
                line = stream.readline(MAX_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_LINE:
                    if track:
                        cursor = stream.tell()
                    aligning = not line.endswith(b'\n')
                    warning = '部分过大记录已跳过'
                    limited = True
                    if aligning:
                        break
                    continue
                if not line.endswith(b"\n"):
                    break
                if track:
                    cursor = stream.tell()
                try:
                    record = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    warning = '部分记录格式无效，已跳过'
                    limited = True
                    continue
                if not isinstance(record, dict):
                    continue
                hinted_title, hinted_cwd = HOST.hints(record)
                if hinted_title:
                    title = hinted_title[:200]
                if hinted_cwd:
                    cwd = hinted_cwd[:1000]
                shapes.add(HOST.runs_tools(record))
                auto = HOST.auto_title(record)
                if auto and (track or not ai_title):
                    ai_title = auto[:200]
                message = HOST.message(record)
                if message:
                    role, text, stamp = message
                    event_count += 1
                    if event_count > 40:
                        limited = True
                    events.append((ident, generation, position, role, text, stamp))

        pump(None, True)
        if not events and start > 0 and not aligning:
            # Some transcripts keep the conversation in the head with only attachments after it; the
            # tail window would leave the card empty, so read the head once without moving the cursor.
            stream.seek(0)
            pump(HEAD_BYTES, False)
    if row is None and not ai_title and info.st_size > INITIAL_BYTES:
        ai_title = HOST.find_auto_title(path)[:200]
    with db:
        db.execute('BEGIN IMMEDIATE')
        latest = db.execute('SELECT cursor,generation,identity FROM items WHERE id=?', (ident,)).fetchone()
        if (row is None and latest is not None) or (row is not None and
                (latest is None or (latest['cursor'], latest['generation'], latest['identity']) !=
                 (row['cursor'], row['generation'], row['identity']))):
            return
        # A newly discovered session starts read: only later activity counts as new.
        # state '自动' = the user has not triaged it; the board places it by runtime/recency.
        db.execute("""INSERT INTO items(id,path,title,cwd,source_time,cursor,identity,generation,limited,prefix_len,prefix_hash,aligning,synced_at,error,read_generation,read_cursor,entrypoint,human,fork_of,ai_title,state)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'自动') ON CONFLICT(id) DO UPDATE SET
          path=excluded.path,title=excluded.title,cwd=excluded.cwd,source_time=excluded.source_time,
          cursor=excluded.cursor,identity=excluded.identity,generation=excluded.generation,
          limited=excluded.limited,prefix_len=excluded.prefix_len,prefix_hash=excluded.prefix_hash,
          aligning=excluded.aligning,synced_at=excluded.synced_at,error=excluded.error,ai_title=excluded.ai_title""",
          (ident, str(path), title, cwd, info.st_mtime, cursor, identity, generation, int(limited), prefix_len, prefix_hash, int(aligning), now, warning, generation, cursor, *(classify(path) if row is None else ('', 0, '')), ai_title))
        # A manual title means the user cares about this session: never push it to the background.
        if title or True in shapes:
            db.execute("UPDATE items SET entrypoint='cli' WHERE id=? AND entrypoint='sdk-relay'", (ident,))
        elif False in shapes and HOST.find_mirror(path):   # an earlier line may already show working tools
            db.execute("UPDATE items SET entrypoint='sdk-relay' WHERE id=?", (ident,))
        db.executemany("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?)", events)
        db.execute("""DELETE FROM events WHERE item_id=? AND rowid NOT IN
                      (SELECT rowid FROM events WHERE item_id=? ORDER BY generation DESC,position DESC LIMIT 40)""", (ident, ident))


def live_sessions(home: Path, fresh: bool = False) -> dict:
    key = str(home.resolve())
    with LIVE_LOCK:
        cached = LIVE_CACHE.get(key)
        if cached and not fresh and time.monotonic() - cached[0] < 5:
            return cached[1]
        result = _live_sessions(home)
        LIVE_CACHE[key] = (time.monotonic(), result)
        return result


def _live_sessions(home: Path) -> dict:
    return HOST.live(home)


def sync(db_path: Path, home: Path) -> dict:
    asked = time.perf_counter()
    with SYNC_LOCK:
        waited = time.perf_counter() - asked
        if waited > 0.5:   # the background loop and the page share this lock
            print(f"[timing] sync waited {waited:.1f}s for another sync", flush=True)
        return _sync(db_path, home)


def _sync(db_path: Path, home: Path) -> dict:
    db = open_db(db_path)
    now = time.time()
    errors = 0
    if not HOST.transcripts(home):
        db.close()
        return {"ok": False, "error": f"宿主 {HOST.name} 没有可读取的会话"}
    marker = db.execute("SELECT value FROM meta WHERE key='links'").fetchone()
    relink = marker is None or marker['value'] != '4'
    if relink:  # links now also follow compaction; recompute every transcript's parent once
        with db:
            db.execute("UPDATE items SET entrypoint=NULL")
    def reclassify(rows) -> None:
        for old in rows:
            try:
                entry, human, parent = classify(Path(old['path']))
            except OSError:
                continue
            if not entry and not parent:
                continue  # the transcript has not written its metadata yet
            with db:
                db.execute("UPDATE items SET entrypoint=CASE WHEN ?1='sdk-relay' AND title<>'' THEN 'cli' ELSE ?1 END,human=?,fork_of=CASE WHEN ?<>'' THEN ? ELSE ifnull(fork_of,'') END WHERE id=?",
                           (entry, human, parent, parent, old['id']))

    reclassify(db.execute("SELECT id,path FROM items WHERE entrypoint IS NULL").fetchall())
    # A transcript can be synced before it writes its entrypoint (rewind and fresh Desktop segments do);
    # retry those on a slow clock instead of leaving them classified as background forever.
    stamp = db.execute("SELECT value FROM meta WHERE key='reclassify_at'").fetchone()
    slow = now - (float(stamp['value']) if stamp else 0) > 600
    # A session that just started writes its metadata within moments: retry recent ones on every sync.
    reclassify(db.execute("SELECT id,path FROM items WHERE ifnull(entrypoint,'')='' AND (? OR source_time>?)",
                          (slow, now - 600)).fetchall())
    if slow:
        with db:
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('reclassify_at',?)", (str(now),))
    if relink:
        with db:
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('links','4')")
    try:
        known = {row['id']: row for row in db.execute("SELECT id,path,source_time,cursor,error,identity FROM items")}
        # One file per session: of two copies the newest wins (the recorded one on a tie), so they never take turns.
        chosen = {}
        for path in HOST.transcripts(home):
            try:
                if path.is_symlink() or path.parent.is_symlink():
                    continue
                info = path.stat()
            except OSError:
                errors += 1
                continue
            rank = (info.st_mtime, path.stem in known and known[path.stem]['path'] == str(path))
            if path.stem not in chosen or rank > chosen[path.stem][0]:
                chosen[path.stem] = (rank, path, info)
        for _, path, info in chosen.values():
            try:
                modified = info.st_mtime
                previous = known.get(path.stem)
                if previous and previous['path'] != str(path):   # moved: follow it, however old it is
                    with db:
                        db.execute("UPDATE items SET path=? WHERE id=?", (str(path), path.stem))
                if modified >= now - WEEK:
                    identity = f'{info.st_dev}:{info.st_ino}'
                    if (not previous or previous['source_time'] != modified or previous['cursor'] != info.st_size
                            or previous['identity'] != identity
                            or (previous['error'] and not previous['error'].startswith('部分'))):
                        sync_file(db, path, now)
                elif previous and previous['source_time'] != modified:
                    with db:
                        db.execute("UPDATE items SET source_time=? WHERE id=?", (modified, path.stem))
            except (OSError, ValueError, sqlite3.Error) as exc:
                errors += 1
                with db:
                    db.execute("UPDATE items SET error=? WHERE id=?", (str(exc)[:200], path.stem))
    except OSError:
        db.close()
        return {"ok": False, "error": "扫描会话目录失败"}
    # One-time: the incremental cursor of stored items is already past their host-generated titles.
    if not db.execute("SELECT 1 FROM meta WHERE key='ai-title'").fetchone():
        for row in db.execute("SELECT id, path FROM items WHERE ai_title=''").fetchall():
            try:
                path = Path(row["path"])
                found = HOST.find_auto_title(path)[:200] if path.stat().st_mtime >= now - WEEK else ""
            except OSError:
                continue
            if found:
                with db:
                    db.execute("UPDATE items SET ai_title=? WHERE id=?", (found, row["id"]))
        with db:
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('ai-title','1')")
    # One-time: relayed copies stored before they were recognised. Deleted files only leave their cached text.
    if not db.execute("SELECT 1 FROM meta WHERE key='relay'").fetchone():
        # Event-less items count too: a host-generated title alone is enough to put one on the board.
        for row in db.execute("SELECT id, path FROM items WHERE entrypoint='cli' AND title=''").fetchall():
            try:
                path = Path(row["path"])
                if not path.exists():
                    mirror = HOST.deleted_mirror([r[0] for r in db.execute(
                        "SELECT text FROM events WHERE item_id=? AND kind='user'", (row["id"],))])
                else:
                    mirror = path.stat().st_mtime >= now - WEEK and HOST.find_mirror(path)
            except OSError:
                continue
            if mirror:
                with db:
                    db.execute("UPDATE items SET entrypoint='sdk-relay' WHERE id=?", (row["id"],))
        with db:
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('relay','1')")
    # Sessions whose first scan only saw attachments kept an empty card; re-read them once so the
    # head fallback can pick the conversation up.
    for stale in db.execute("SELECT path FROM items WHERE title<>'' AND human=1 AND hidden=0"
                            " AND NOT EXISTS(SELECT 1 FROM events WHERE item_id=items.id)").fetchall():
        try:
            sync_file(db, Path(stale["path"]), now)
        except (OSError, ValueError, sqlite3.Error):
            continue
    # A session that continues another one (compaction keeps the Desktop conversation, not the file id).
    with db:
        for ident, info in live_sessions(home, fresh=True).items():
            previous = info.get("previous")
            if previous:
                db.execute("UPDATE items SET fork_of=? WHERE id=? AND ifnull(fork_of,'')=''", (previous, ident))
        # The newer transcript replaces the earlier card, so the user's triage has to follow it.
        for link in db.execute("SELECT id, fork_of, title FROM items WHERE ifnull(fork_of,'')<>''").fetchall():
            prior = db.execute("SELECT title, state, state_at, note, hidden, human, entrypoint FROM items WHERE id=?",
                               (link["fork_of"],)).fetchone()
            if not prior:
                continue
            # A branch with a title of its own is another piece of work, so it does not take the triage over.
            # shortcut: a fork still carrying its parent's title at first sync inherits; the lane lapses later.
            same = (link["title"] or "").strip() in ("", (prior["title"] or "").strip())
            moved = same and db.execute(
                "UPDATE items SET state=?, state_at=?, note=?, hidden=? WHERE id=? AND state='自动' AND note='' AND hidden=0"
                " AND NOT EXISTS(SELECT 1 FROM item_tags WHERE item_id=items.id)",
                (prior["state"], prior["state_at"], prior["note"], prior["hidden"], link["id"])).rowcount
            if moved:
                db.execute("INSERT OR IGNORE INTO item_tags(item_id,tag_id)"
                           " SELECT ?, tag_id FROM item_tags WHERE item_id=?", (link["id"], link["fork_of"]))
            # A continuation replays its history first, so its own first record says nothing about who
            # started it: it belongs to the same card as its parent.
            if prior["human"]:
                db.execute("UPDATE items SET human=1 WHERE id=? AND human=0", (link["id"],))
            if prior["entrypoint"]:
                db.execute("UPDATE items SET entrypoint=? WHERE id=? AND ifnull(entrypoint,'')=''",
                           (prior["entrypoint"], link["id"]))
        # One-time: items stored before agent-launched briefs were recognised as workers get re-read.
        if not db.execute("SELECT 1 FROM meta WHERE key='human-rule'").fetchone():
            for row in db.execute("SELECT id, path FROM items WHERE title='' AND human=1").fetchall():
                try:
                    _, human, _ = HOST.classify(Path(row["path"]))
                except (OSError, ValueError):
                    continue
                if not human:
                    db.execute("UPDATE items SET human=0 WHERE id=?", (row["id"],))
            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('human-rule','1')")
    with db:
        # Older syncs stored background-task notifications as events; they are not messages.
        for marker in (HOST.injected_prefixes):
            db.execute("DELETE FROM events WHERE text LIKE ?", ('%' + marker + '%',))
        db.execute("DELETE FROM events WHERE item_id IN (SELECT id FROM items WHERE source_time < ?)", (now - WEEK,))
        db.execute("DELETE FROM summaries WHERE item_id IN (SELECT id FROM items WHERE source_time < ?)", (now - WEEK,))
    db.close()
    return {"ok": True, "errors": errors, "time": now}


def superseded_ids(db_path: Path) -> set[str]:
    """Sessions a newer rewind/fork/compaction file continues; they should not appear as separate cards."""
    db = open_db(db_path)
    try:
        return _dead_ids(db)
    finally:
        db.close()


def _dead_ids(db) -> set[str]:
    known = {row["id"]: row["title"] for row in db.execute("SELECT id, title FROM items")}
    rows = [row for row in db.execute(
        "SELECT id, fork_of, title, source_time FROM items WHERE ifnull(fork_of,'')<>''")
        if row["fork_of"] in known
        and not (HOST.is_side_chat(row["title"]) and not HOST.is_side_chat(known[row["fork_of"]]))]
    dead = {row["fork_of"] for row in rows}
    # Rewinding from the same point leaves the parent with several continuations; only the one written
    # last is current. A branch the user renamed carries its own title and keeps its own card.
    newest = {}
    for row in rows:
        key = (row["fork_of"], (row["title"] or "").strip())
        if key not in newest or row["source_time"] > newest[key][0]:
            newest[key] = (row["source_time"], row["id"])
    dead.update(row["id"] for row in rows
                if newest[(row["fork_of"], (row["title"] or "").strip())][1] != row["id"])
    return dead


def add_usage(db_path: Path, kind: str, usage: dict) -> None:
    # One row per model call: "summary" is the automatic digest, "chat" is what the user asked for.
    try:
        prompt = int(usage.get("input_tokens") or 0)
        answer = int(usage.get("output_tokens") or 0)
    except (TypeError, ValueError, AttributeError):
        return
    if prompt <= 0 and answer <= 0:
        return
    db = open_db(db_path)
    try:
        with db:
            db.execute("INSERT INTO usage(at,kind,in_tokens,out_tokens) VALUES(?,?,?,?)",
                       (time.time(), kind, prompt, answer))
    finally:
        db.close()


def usage_totals(db, since: float) -> dict:
    totals = {kind: [0, 0] for kind in ("summary", "chat")}
    for row in db.execute("SELECT kind, SUM(in_tokens), SUM(out_tokens) FROM usage WHERE at>=? GROUP BY kind",
                          (since,)):
        if row[0] in totals:
            totals[row[0]] = [int(row[1] or 0), int(row[2] or 0)]
    return totals


def usage_ranges(db) -> dict:
    now = time.time()
    midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    return {"1h": usage_totals(db, now - 3600), "today": usage_totals(db, midnight),
            "7d": usage_totals(db, now - 7 * 86400)}


def refresh_seconds(db) -> int:
    """How often the board syncs and may re-summarise; the page and the background loop share it."""
    row = db.execute("SELECT value FROM meta WHERE key='refresh_seconds'").fetchone()
    try:
        seconds = int(row["value"]) if row else 30
    except (TypeError, ValueError):
        seconds = 30
    return seconds if seconds in (30, 60, 300) else 30


def recent_days(db) -> int:
    # How far back the 最近 lane reaches; chosen in the lane header, one day unless stored otherwise.
    row = db.execute("SELECT value FROM meta WHERE key='recent_days'").fetchone()
    try:
        days = int(row["value"]) if row else 1
    except (TypeError, ValueError):
        days = 1
    return days if days in (1, 3, 7) else 1


def parse_activity(events: list[dict]) -> float:
    for event in events:
        stamp = event.get("event_time") or ""
        try:
            return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
    return 0.0


def list_items(db_path: Path, home: Path, since: float | None = None) -> list[dict]:
    db = open_db(db_path)
    live = live_sessions(home)
    superseded = _dead_ids(db)
    parents = {row["id"]: row["fork_of"] for row in db.execute("SELECT id, fork_of FROM items")}
    items = []
    for row in db.execute("SELECT * FROM items ORDER BY source_time DESC"):
        if row["id"] in superseded:
            continue  # continued by a newer rewind/fork file
        info = live.get(row["id"], {})
        busy = info.get("status") in ("运行中", "待输入")
        # Skipping old rows before touching their files and events is what keeps a windowed listing fast.
        if since and not busy and max(row["source_time"], row["state_at"] or 0) < since:
            continue
        item = dict(row)
        gone = item["gone"] = not os.path.exists(row["path"])   # derived, so a restored file comes back by itself
        # Background/sub sessions are the host's call: SDK workers, untitled sessions, temp-dir runs.
        item['agent'] = HOST.is_background(row['title'], row['entrypoint'] or '', row['human'], row['cwd'] or '')
        item["runtime"] = "未知" if gone else info.get("status", "未知")
        item["link"] = "" if gone else info.get("link", "")
        item["resume"] = (HOST.resume_command(row["id"], Path(row["path"]), row["cwd"] or "", info)
                          if row["entrypoint"] == "cli" and not gone and not item["link"] else "")
        item["title"] = item["title"] or item["ai_title"] or info.get("name") or ""
        item["events"] = [dict(event) for event in db.execute(
            "SELECT generation,position,kind,text,event_time FROM events WHERE item_id=? ORDER BY generation DESC,position DESC LIMIT 8", (item["id"],))]
        for event in item["events"]:
            event["text"] = HOST.clean_text(event["text"])
        # Activity means the last real message: the host also rewrites bookkeeping lines, which bump the file
        # mtime without anything happening in the conversation.
        item["activity"] = parse_activity(item["events"]) or item["source_time"]
        if since and not busy and max(item["activity"], row["state_at"] or 0) < since:
            continue
        if not item["title"]:
            # Untitled sessions still need a recognizable label; derive one from the first human message.
            first = next((e["text"] for e in reversed(item["events"]) if e["kind"] == "user"), "")
            item["title"] = " ".join(first.split())[:40] or "未命名会话"
            item["title_derived"] = True
        if gone and not row["title"]:
            item["title_derived"] = True   # without a manual title, a deleted card lasts only as long as its cached text
        item["unread"] = not gone and any(e["generation"] > item["read_generation"] or
                             (e["generation"] == item["read_generation"] and e["position"] >= item["read_cursor"]) for e in item["events"])
        summary = db.execute("SELECT * FROM summaries WHERE item_id=?", (item['id'],)).fetchone()
        item['summary'] = dict(summary) if summary else None
        if item['summary'] and item['events']:
            latest = item['events'][0]
            item['summary']['stale'] = (summary['generation'], summary['position']) < (latest['generation'], latest['position'])
        # 待处理 is the summary's "needs you" flag: only blocked/decision/risk count, acknowledged per summary
        # version, withdrawn once the user replies, and stale after a day unless kind is risk.
        kind = summary['kind'] if summary else ''
        answered = bool(summary and any(e['kind'] == 'user' and (e['generation'], e['position'])
                                        > (summary['generation'], summary['position']) for e in item['events']))
        fresh = bool(item['activity'] and time.time() - item['activity'] <= ATTENTION_TTL)
        active = bool(not gone and summary and summary['attention'] and not answered
                      and (kind == 'risk' or fresh)
                      and (summary['generation'], summary['position'])
                      > (row['attention_generation'], row['attention_position']))
        item['pending'] = active and kind in PENDING_KINDS
        item['routine'] = active and kind == 'routine'
        depth, walk, seen = 0, parents.get(item["id"]), set()
        while walk and walk in parents and walk not in seen:
            seen.add(walk)
            depth += 1
            walk = parents.get(walk)
        item["forks"] = depth
        item["tags"] = tags_of(db, item["id"])
        for field in ("path", "identity", "prefix_hash", "prefix_len", "fork_of", "group_name", "ai_title"):
            item.pop(field, None)
        items.append(item)
    db.close()
    return items


def page_items(db_path: Path, home: Path, include: set[str]) -> tuple[list[dict], dict]:
    """What the page loads: the last week only; background, deleted and removed cards only on request."""
    counts = {"agents": 0, "gone": 0, "removed": 0}
    shown = []
    for item in list_items(db_path, home, since=time.time() - WEEK):
        if not (item["events"] or (item["summary"] and item["summary"]["summary"])
                or (not item["agent"] and item["title"] and not item.get("title_derived"))):
            continue   # the page never renders these
        kind = "removed" if item["hidden"] else "agents" if item["agent"] else "gone" if item["gone"] else ""
        if kind:
            counts[kind] += 1
        if not kind or kind in include:
            shown.append(item)
    return shown, counts


def tags_of(db, item_id: str) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT t.id, t.name, t.color FROM item_tags it JOIN tags t ON t.id=it.tag_id"
        " WHERE it.item_id=? ORDER BY t.name", (item_id,))]


def tags_index(db) -> list[dict]:
    """Every tag with how many sessions carry it; the top bar renders this."""
    return [dict(row) for row in db.execute(
        "SELECT t.id, t.name, t.color, COUNT(it.item_id) AS count FROM tags t"
        " LEFT JOIN item_tags it ON it.tag_id=t.id GROUP BY t.id ORDER BY t.name")]


def replace_tags(db, ident: str, ids: list[int]) -> None:
    db.execute("DELETE FROM item_tags WHERE item_id=?", (ident,))
    db.executemany("INSERT INTO item_tags(item_id,tag_id) VALUES(?,?)", [(ident, tag) for tag in ids])


def create_tag(db_path: Path, name: str, color: str) -> dict:
    name = (name or "").strip()
    if not 0 < len(name) <= 20 or color not in TAG_COLORS:
        raise ValueError("标签名需为 1–20 字，颜色需从预设中选择")
    db = open_db(db_path)
    try:
        with db:
            if db.execute("SELECT 1 FROM tags WHERE name=?", (name,)).fetchone():
                raise ValueError("标签已存在")
            db.execute("INSERT INTO tags(name,color) VALUES(?,?)", (name, color))
            row = db.execute("SELECT id,name,color FROM tags WHERE name=?", (name,)).fetchone()
    finally:
        db.close()
    return dict(row)


def delete_tag(db_path: Path, tag_id: int) -> None:
    db = open_db(db_path)
    try:
        with db:
            if not db.execute("DELETE FROM tags WHERE id=?", (tag_id,)).rowcount:
                raise ValueError("标签不存在")
            db.execute("DELETE FROM item_tags WHERE tag_id=?", (tag_id,))
    finally:
        db.close()


def update_item(db_path: Path, ident: str, data: dict) -> None:
    allowed = {"state", "note", "hidden", "tags", "mark_read", "read_generation", "read_cursor",
               "attention_generation", "attention_position"}
    if not UUID.fullmatch(ident) or not isinstance(data, dict) or not data or set(data) - allowed:
        raise ValueError("无效请求")
    if "state" in data and data["state"] not in ("待查看", "进行中", "暂不关注", "已完成"):
        raise ValueError("无效状态")
    if "note" in data and (not isinstance(data["note"], str) or len(data["note"]) > 2000):
        raise ValueError("内容过长或格式错误")
    if "tags" in data:
        ids = data["tags"]
        if (not isinstance(ids, list) or len(ids) > MAX_TAGS or len(set(map(str, ids))) != len(ids)
                or any(type(tag) is not int for tag in ids)):
            raise ValueError(f"每个会话最多 {MAX_TAGS} 个标签")
    if any(key in data and not isinstance(data[key], bool) for key in ("hidden", "mark_read")):
        raise ValueError("无效标记")
    if data.get("mark_read") and any(type(data.get(key)) is not int or data[key] < 0 for key in ("read_generation", "read_cursor")):
        raise ValueError("缺少已展示位置")
    if "attention_generation" in data or "attention_position" in data:
        if any(type(data.get(key)) is not int or data[key] < 0 for key in ("attention_generation", "attention_position")):
            raise ValueError("缺少待处理位置")
    db = open_db(db_path)
    try:
        with db:
            row = db.execute("SELECT * FROM items WHERE id=?", (ident,)).fetchone()
            if row is None:
                raise ValueError("会话不存在")
            for key in ("state", "note", "hidden"):
                if key in data:
                    db.execute(f"UPDATE items SET {key}=? WHERE id=?", (data[key], ident))
            if "state" in data:
                db.execute("UPDATE items SET state_at=? WHERE id=?", (time.time(), ident))
            if "tags" in data:
                known = {r[0] for r in db.execute("SELECT id FROM tags")}
                if set(data["tags"]) - known:
                    raise ValueError("标签不存在，请刷新后重试")
                replace_tags(db, ident, data["tags"])
            if data.get("mark_read"):
                requested = (data['read_generation'], data['read_cursor'])
                current = (row['generation'], row['cursor'])
                previous = (row['read_generation'], row['read_cursor'])
                if requested > current or requested[0] != current[0]:
                    raise ValueError("会话已更新，请刷新后重试")
                if requested >= previous:
                    db.execute("UPDATE items SET read_generation=?,read_cursor=?,read_at=? WHERE id=?",
                               (*requested, time.time(), ident))
            if "attention_generation" in data:
                db.execute("UPDATE items SET attention_generation=?,attention_position=? WHERE id=?",
                           (data["attention_generation"], data["attention_position"], ident))
    finally:
        db.close()


def summary_ids(db_path: Path, home: Path) -> set[str]:
    """Sessions worth a model call: the running lane only, minus background and "btw:" side questions."""
    live = live_sessions(home)
    db = open_db(db_path)
    days = recent_days(db)
    wanted = set()
    # Rows the page no longer loads cannot be in the running lane; leaving them out keeps this off the slow path.
    busy = [ident for ident, info in live.items() if info.get("status") in ("运行中", "待输入")]
    try:
        for row in db.execute(f"""SELECT id,path,title,entrypoint,human,state,state_at,source_time,cwd,
                              (SELECT MAX(event_time) FROM events WHERE item_id=items.id) AS last_event
                              FROM items WHERE hidden=0 AND (max(source_time, ifnull(state_at,0)) >= ?
                              OR id IN ({",".join("?" * len(busy))}))""", [time.time() - WEEK, *busy]):
            if not os.path.exists(row['path']):
                continue
            if HOST.is_background(row['title'], row['entrypoint'] or '', row['human'], row['cwd'] or ''):
                continue
            if (row['title'] or '').strip().lower().startswith('btw'):
                continue
            activity = parse_activity([{'event_time': row['last_event']}]) or row['source_time']
            column = session_board_chat.column_of(row['state'], live.get(row['id'], {}).get('status', '未知'),
                                                  activity, time.time(), days, row['state_at'])
            if column == '进行中':
                wanted.add(row['id'])
    finally:
        db.close()
    return wanted - superseded_ids(db_path)


def make_handler(db_path: Path, home: Path, token: str, port: int,
                 summary_command: list[str] | None = None, allow_origin: str | None = None):
    allowed_origins = {f"http://127.0.0.1:{port}"}
    if allow_origin:
        allowed_origins.add(allow_origin)
    allowed_hosts = {urlsplit(o).netloc for o in allowed_origins}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def permitted(self, write=False):
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            return (host in allowed_hosts and (not origin or origin in allowed_origins)
                    and (not write or (origin in allowed_origins and secrets.compare_digest(self.headers.get("X-Board-Token", ""), token))))

        def reply(self, status, body, content_type="application/json; charset=utf-8"):
            content = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            if len(content) > 1024 and "gzip" in self.headers.get("Accept-Encoding", ""):
                content = gzip.compress(content, 5)
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(content)
            return len(content)

        def do_GET(self):
            if not self.permitted():
                return self.reply(403, {"error": "请求来源不允许"})
            path = urlsplit(self.path).path
            if path == "/":
                page = HTML.read_text(encoding="utf-8").replace("__BOARD_TOKEN__", token)
                return self.reply(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/api/items":
                if not secrets.compare_digest(self.headers.get('X-Board-Token', ''), token):
                    return self.reply(403, {'error': '请求未授权'})
                started = time.perf_counter()
                db = open_db(db_path)
                try:
                    days = recent_days(db)
                    usage = usage_ranges(db)
                    cadence = refresh_seconds(db)
                    tags = tags_index(db)
                    ai_on = session_board_summary.enabled(db)
                finally:
                    db.close()
                include = set(parse_qs(urlsplit(self.path).query).get("with", [""])[0].split(","))
                items, counts = page_items(db_path, home, include)
                listed = time.perf_counter()
                size = self.reply(200, {"items": items, "counts": counts, "recent_days": days,
                                        "usage": usage, "refresh_seconds": cadence, "tags": tags,
                                        "ai_summary": ai_on and bool(summary_command),
                                        "summary": session_board_summary.progress()})
                print(f"[timing] items: list {listed - started:.1f}s, send {time.perf_counter() - listed:.1f}s, "
                      f"{len(items)} items, {size / 1e6:.1f}MB", flush=True)
                return
            return self.reply(404, {"error": "未找到"})

        def do_POST(self):
            if not self.permitted(write=True):
                return self.reply(403, {"error": "请求来源不允许"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192:
                    raise ValueError("请求大小无效")
                data = json.loads(self.rfile.read(length))
                path = urlsplit(self.path).path
                if path == "/api/sync":
                    started = time.perf_counter()
                    result = sync(db_path, home)
                    synced = time.perf_counter()
                    if result.get('ok') and summary_command:
                        session_board_summary.queue(db_path, summary_command, summary_ids(db_path, home))
                    print(f"[timing] sync: {synced - started:.1f}s, pick summaries {time.perf_counter() - synced:.1f}s", flush=True)
                    return self.reply(200, result)
                if path == "/api/chat":
                    if not isinstance(data, dict) or not isinstance(data.get("message"), str) or not data["message"].strip():
                        raise ValueError("消息不能为空")
                    try:
                        return self.reply(200, session_board_chat.chat(db_path, home, data["message"].strip()))
                    except (OSError, ValueError, KeyError) as exc:
                        return self.reply(502, {"error": f"助手调用失败：{exc}"})
                if path == "/api/settings":
                    days = data.get("recent_days") if isinstance(data, dict) else None
                    cadence = data.get("refresh_seconds") if isinstance(data, dict) else None
                    ai = data.get("ai_summary") if isinstance(data, dict) else None
                    if days not in (1, 3, 7) and cadence not in (30, 60, 300) and not isinstance(ai, bool):
                        raise ValueError("设置无效")
                    db = open_db(db_path)
                    with db:
                        if isinstance(ai, bool):
                            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('ai_summary',?)", ('1' if ai else '0',))
                        if days in (1, 3, 7):
                            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('recent_days',?)", (str(days),))
                        if cadence in (30, 60, 300):
                            db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('refresh_seconds',?)", (str(cadence),))
                    db.close()
                    return self.reply(200, {"ok": True, "recent_days": days, "refresh_seconds": cadence})
                if path == "/api/tags":
                    if not isinstance(data, dict):
                        raise ValueError("请求无效")
                    return self.reply(200, {"tag": create_tag(db_path, data.get("name"), data.get("color"))})
                if path.startswith("/api/tags/"):
                    if not (isinstance(data, dict) and data.get("delete") is True):
                        raise ValueError("请求无效")
                    delete_tag(db_path, int(path.removeprefix("/api/tags/")))
                    return self.reply(200, {"ok": True})
                if path.startswith("/api/items/"):
                    update_item(db_path, path.removeprefix("/api/items/"), data)
                    return self.reply(200, {"ok": True})
                return self.reply(404, {"error": "未找到"})
            except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                return self.reply(400, {"error": str(exc)})
    return Handler


def tailscale_origin(port: int) -> str | None:
    """经 tailscale 访问看板的来源，用来免手填 --allow-origin；没装或没登录就返回 None。
    tailscale serve 里反代到本端口的那一项优先（它可能不在 443），没有就用 ts.net 节点名。"""
    exe = shutil.which("tailscale")
    if not exe and os.name == "nt":
        local = Path(r"C:\Program Files\Tailscale\tailscale.exe")
        exe = str(local) if local.exists() else None
    if not exe:
        return None
    def query(*command):
        try:
            out = subprocess.run([exe, *command, "--json"], capture_output=True, text=True, timeout=5)
            return json.loads(out.stdout or "{}")
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}

    targets = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    for site, served in (query("serve", "status").get("Web") or {}).items():
        if any(handler.get("Proxy") in targets for handler in (served.get("Handlers") or {}).values()):
            return "https://" + site.removesuffix(":443")
    name = query("status").get("Self", {}).get("DNSName", "").rstrip(".")
    return f"https://{name}" if name else None


def unthrottle() -> bool:
    """Windows runs window-less background processes on slow cores (EcoQoS), several times slower; opt out."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    class State(ctypes.Structure):   # PROCESS_POWER_THROTTLING_STATE
        _fields_ = [("version", wintypes.ULONG), ("control", wintypes.ULONG), ("state", wintypes.ULONG)]

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    state = State(1, 1, 0)   # control execution speed, throttling off
    return bool(kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state)))


def main():
    parser = argparse.ArgumentParser(description="本地 Claude session 看板")
    parser.add_argument("--port", type=int, default=43188)
    parser.add_argument("--db", type=Path, required=True, help="看板数据库路径；包含会话文本，请选择私有位置")
    parser.add_argument("--claude-home", type=Path, default=Path.home() / ".claude")
    parser.add_argument("--worker-path", action="append", default=[], metavar="DIR",
                        help="该目录下的会话按后台 worker 处理，可重复；系统临时目录已默认包含")
    parser.add_argument("--allow-origin", metavar="https://host[:port]",
                        help="额外放行一个浏览器来源；经反向代理（如 tailscale serve）访问时需要，写操作仍要 X-Board-Token")
    summaries = parser.add_mutually_exclusive_group()
    summaries.add_argument("--summary-command", help="JSON 字符串数组；配置后会将所选会话文本发送给此命令")
    summaries.add_argument("--ollama-model", help="启用本机 Ollama 摘要；会向本机服务发送所选会话文本")
    summaries.add_argument("--deepseek-model", nargs="?", const="deepseek-v4-flash",
                           help="启用 DeepSeek 摘要（默认 deepseek-v4-flash）；会把所选会话文本发送给 DeepSeek")
    args = parser.parse_args()
    HOST.worker_paths = tuple(args.worker_path)
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1 到 65535 之间")
    allow_origin = args.allow_origin.rstrip("/") if args.allow_origin else tailscale_origin(args.port)
    if args.allow_origin:
        parts = urlsplit(allow_origin)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path:
            parser.error("--allow-origin 必须是 https://host[:port] 形式的来源")
    try:
        adapters = [('session_board_ollama.py', args.ollama_model), ('session_board_deepseek.py', args.deepseek_model)]
        chosen = next(((n, m) for n, m in adapters if m), None)
        command = ([sys.executable, str(Path(__file__).with_name(chosen[0])), '--model', chosen[1]] if chosen
                   else json.loads(args.summary_command) if args.summary_command else None)
    except ValueError:
        parser.error("摘要命令必须是 JSON 字符串数组")
    if command is not None and (not isinstance(command, list) or not command or any(not isinstance(s, str) or not s for s in command)):
        parser.error("摘要命令必须是非空 JSON 字符串数组")
    unthrottle()
    token = secrets.token_urlsafe(32)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.db, args.claude_home, token, args.port, command, allow_origin))
    server.daemon_threads = True
    stop = threading.Event()

    def watch():
        cadence = 30
        while not stop.is_set():
            try:
                result = sync(args.db, args.claude_home)
                db = open_db(args.db)
                try:
                    cadence = refresh_seconds(db)
                finally:
                    db.close()
                if result.get('ok') and command:
                    session_board_summary.update_summaries(args.db, command, summary_ids(args.db, args.claude_home),
                                                           min_gap=cadence)
            except (OSError, sqlite3.Error):
                print('后台同步失败；请检查数据库和会话目录权限', flush=True)
            stop.wait(cadence)

    threading.Thread(target=watch, daemon=True).start()
    print(f"Session 看板：http://127.0.0.1:{args.port}", flush=True)
    if allow_origin:
        print(f"远程：{allow_origin}", flush=True)
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
