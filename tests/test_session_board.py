import gzip
import io
import json
import os
import re
import shlex
import sqlite3
import sys
import tempfile
import time
import threading
import http.client
from pathlib import Path

from scripts import session_board as board
from scripts import session_board_chat
from scripts import session_board_hosts
from scripts import session_board_summary
from scripts import session_board_ollama


def titled(name='T'):
    return (json.dumps({'type': 'custom-title', 'customTitle': name}, ensure_ascii=False) + '\n').encode()


def record(kind, text, **extra):
    return (json.dumps({'type': kind, 'message': {'role': kind, 'content': text}, **extra}, ensure_ascii=False) + '\n').encode()


def setup_source(tmp_path):
    home = tmp_path / 'claude'
    source = home / 'projects' / 'project' / '11111111-1111-4111-8111-111111111111.jsonl'
    source.parent.mkdir(parents=True)
    return home, source, tmp_path / 'board.db'


def test_incremental_incomplete_and_user_state(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'start') + b'{"type":')
    assert board.sync(dbpath, home)['ok']
    item = board.list_items(dbpath, home)[0]
    assert [e['text'] for e in item['events']] == ['start']
    tag = board.create_tag(dbpath, 'alpha', board.TAG_COLORS[0])
    board.update_item(dbpath, item['id'], {'state': '已完成', 'tags': [tag['id']], 'note': 'keep'})
    with source.open('ab') as f:
        f.write(b'"assistant","message":{"role":"assistant","content":"done"}}\n')
    assert board.sync(dbpath, home)['ok']
    item = board.list_items(dbpath, home)[0]
    assert {e['text'] for e in item['events']} == {'start', 'done'}
    assert (item['state'], item['note']) == ('已完成', 'keep')
    assert [t['name'] for t in item['tags']] == ['alpha']
    assert board.sync(dbpath, home)['ok']
    assert len(board.list_items(dbpath, home)[0]['events']) == 2


def test_large_unfinished_first_record_is_not_skipped(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    full = record('assistant', 'x' * (board.INITIAL_BYTES + 1024))
    source.write_bytes(full[:-20])
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['cursor'] == 0
    with source.open('ab') as stream:
        stream.write(full[-20:])
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['events'][0]['text'].startswith('xxx')


def test_first_import_of_huge_unfinished_line_stays_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(board, 'MAX_LINE', 200)
    monkeypatch.setattr(board, 'INITIAL_BYTES', 50)
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(b'x' * 1000)
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['cursor'] == 1000 and item['aligning'] == 1
    with source.open('ab') as stream:
        stream.write(b'end\n' + record('assistant', 'later'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['events'][0]['text'] == 'later'
    assert item['aligning'] == 0


def test_oversized_complete_line_does_not_block_following_events(tmp_path, monkeypatch):
    monkeypatch.setattr(board, 'MAX_LINE', 150)
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'x' * 300) + record('assistant', 'later'))
    for _ in range(4):
        board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['events'][0]['text'] == 'later'
    assert item['limited'] and '跳过' in item['error']


def test_existing_oversized_unfinished_line_advances_bounded_cursor(tmp_path, monkeypatch):
    monkeypatch.setattr(board, 'MAX_LINE', 150)
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'first'))
    board.sync(dbpath, home)
    with source.open('ab') as stream:
        stream.write(b'x' * 500)
    board.sync(dbpath, home)
    first = board.list_items(dbpath, home)[0]
    assert first['aligning'] and first['cursor'] < source.stat().st_size
    board.sync(dbpath, home)
    second = board.list_items(dbpath, home)[0]
    assert second['cursor'] > first['cursor']
    with source.open('ab') as stream:
        stream.write(b'\n' + record('assistant', 'later'))
    for _ in range(8):
        board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['events'][0]['text'] == 'later'


def test_corrupt_complete_line_does_not_block_later_events(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(b'{bad json}\n' + record('assistant', 'later'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['events'][0]['text'] == 'later'
    assert item['limited'] and '格式无效' in item['error']
    board.sync(dbpath, home)
    assert '格式无效' in board.list_items(dbpath, home)[0]['error']


def agent_flag(tmp_path, *records):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(b''.join(records))
    board.sync(dbpath, home)
    return board.list_items(dbpath, home)[0]['agent']


def test_untitled_session_gets_derived_label(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', '帮我把发票号补全'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['title'] == '帮我把发票号补全' and item['title_derived']


def test_subagent_sessions_are_flagged(tmp_path):
    titled = (json.dumps({'type': 'custom-title', 'customTitle': 'mine'}) + '\n').encode()
    assert agent_flag(tmp_path / 'a', record('user', 'go', entrypoint='sdk-cli'), titled)        # programmatic launch
    assert agent_flag(tmp_path / 'b', record('user', 'go', entrypoint='claude-desktop'))          # untitled, not human-typed
    assert not agent_flag(tmp_path / 'c', record('user', 'go', entrypoint='claude-desktop'), titled)
    assert not agent_flag(tmp_path / 'd', record('user', 'go', entrypoint='cli', origin={'kind': 'human'}))


def test_new_item_is_untriaged(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'x'))
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['state'] == '自动'


def test_new_session_starts_read_and_later_events_are_unread(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'old'))
    board.sync(dbpath, home)
    assert not board.list_items(dbpath, home)[0]['unread']
    with source.open('ab') as stream:
        stream.write(record('assistant', 'new'))
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['unread']


def test_read_marker_uses_rendered_cursor(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'old'))
    board.sync(dbpath, home)
    stale = board.list_items(dbpath, home)[0]
    with source.open('ab') as stream:
        stream.write(record('assistant', 'new'))
    board.sync(dbpath, home)
    board.update_item(dbpath, stale['id'], {'mark_read': True, 'read_generation': stale['generation'], 'read_cursor': stale['cursor']})
    assert board.list_items(dbpath, home)[0]['unread']


def test_recent_discovery_and_hidden_retained(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'result'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    board.update_item(dbpath, item['id'], {'hidden': True, 'note': 'retained'})
    old = time.time() - 8 * 86400
    os.utime(source, (old, old))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['hidden'] and item['note'] == 'retained'
    assert item['events'] == []
    with source.open('ab') as stream:
        stream.write(record('assistant', 'new event'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['hidden'] and item['note'] == 'retained'
    assert item['events'][0]['text'] == 'new event'


def test_truncated_transcript_has_new_generation(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'long ' * 100))
    board.sync(dbpath, home)
    source.write_bytes(record('assistant', 'new'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['generation'] == 1
    assert item['events'][0]['text'] == 'new'


def test_replaced_file_is_not_silently_skipped(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'original'))
    board.sync(dbpath, home)
    replacement = source.with_suffix('.replacement')
    replacement.write_bytes(record('assistant', 'replacement ' * 10))
    os.replace(replacement, source)
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['generation'] == 1
    assert item['events'][0]['text'].startswith('replacement')


def test_rewrite_with_same_inode_and_larger_size_is_detected(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'original'))
    board.sync(dbpath, home)
    source.write_bytes(record('assistant', 'replacement ' * 20))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['generation'] == 1
    assert item['events'][0]['text'].startswith('replacement')


def test_event_cache_is_bounded(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(b''.join(record('assistant', f'event {n}') for n in range(60)))
    board.sync(dbpath, home)
    with sqlite3.connect(dbpath) as db:
        assert db.execute('SELECT COUNT(*) FROM events').fetchone()[0] == 40
    assert board.list_items(dbpath, home)[0]['limited']


def test_legacy_schema_columns_are_added(tmp_path):
    dbpath = tmp_path / 'legacy.sqlite3'
    with sqlite3.connect(dbpath) as db:
        db.execute("CREATE TABLE items (id TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE summaries (item_id TEXT PRIMARY KEY)")
    db = board.open_db(dbpath)
    try:
        items = {row['name'] for row in db.execute('PRAGMA table_info(items)')}
        summaries = {row['name'] for row in db.execute('PRAGMA table_info(summaries)')}
        assert {'prefix_len', 'prefix_hash', 'aligning'} <= items
        assert {'attempted_at', 'kind'} <= summaries
    finally:
        db.close()


def test_injected_wrappers_are_not_conversation():
    host = session_board_hosts.ClaudeDesktopHost()
    for text in ('<task-notification>x</task-notification>', '<system-reminder>x</system-reminder>', '<command-name>/model</command-name>'):
        assert host.message({'type': 'user', 'message': {'role': 'user', 'content': text}}) is None
    assert host.message({'type': 'user', 'message': {'role': 'user', 'content': '<pasted_content id="1">hi</pasted_content>'}})[:2] == ('user', 'hi')
    relayed = '<pasted_content id="2"> Another Claude session sent a message: <agent-message>x</agent-message>'
    assert host.message({'type': 'user', 'message': {'role': 'user', 'content': relayed}}) is None


def test_boilerplate_reply_is_not_an_event():
    assert session_board_hosts.ClaudeDesktopHost().message(
        {'type': 'assistant', 'message': {'role': 'assistant', 'content': 'No response requested.'}}) is None


def test_untrusted_tool_content_filtered():
    host = session_board_hosts.ClaudeDesktopHost()
    assert host.message({'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'content': 'secret'}]}}) is None
    assert host.message({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
        {'type': 'thinking', 'thinking': 'hidden'}, {'type': 'text', 'text': '<b>plain</b>'}]}})[:2] == ('assistant', '<b>plain</b>')


def test_reject_invalid_mutation(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'hi'))
    board.sync(dbpath, home)
    ident = board.list_items(dbpath, home)[0]['id']
    try:
        board.update_item(dbpath, ident, {'cursor': 999})
        assert False
    except ValueError:
        pass


def test_summary_command_accepts_only_synthetic_payload():
    command = [sys.executable, '-c', 'import json,sys; d=json.load(sys.stdin); print(json.dumps({"summary":d["events"][0]["text"],"attention":""}))']
    result = session_board_summary.summarize(command, {'events': [{'text': 'synthetic'}]})
    assert (result['summary'], result['attention']) == ('synthetic', '')


def test_ollama_adapter_sends_only_to_local_endpoint(monkeypatch, capsys):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return json.dumps({'response': '{"summary":"done","attention":""}'}).encode()
    def fake_urlopen(request, timeout):
        assert request.full_url == 'http://127.0.0.1:11434/api/generate'
        assert json.loads(request.data)['model'] == 'test-model'
        return Response()
    class Opener:
        open = staticmethod(fake_urlopen)
    def fake_build_opener(handler):
        assert handler.proxies == {}
        return Opener()
    monkeypatch.setattr(session_board_ollama.urllib.request, 'build_opener', fake_build_opener)
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"events":[]}'))
    monkeypatch.setattr(sys, 'argv', ['adapter', '--model', 'test-model'])
    session_board_ollama.main()
    assert json.loads(capsys.readouterr().out)['summary'] == 'done'


def test_summary_updates_only_for_new_events(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('assistant', 'synthetic'))
    board.sync(dbpath, home)
    command = [sys.executable, '-c', 'import json,sys; d=json.load(sys.stdin); print(json.dumps({"summary":d["events"][0]["text"]}))']
    session_board_summary.update_summaries(dbpath, command)
    with sqlite3.connect(dbpath) as db:
        first = db.execute('SELECT summary,created_at FROM summaries').fetchone()
    session_board_summary.update_summaries(dbpath, command)
    with sqlite3.connect(dbpath) as db:
        second = db.execute('SELECT summary,created_at FROM summaries').fetchone()
    assert first == second
    assert first[0] == 'synthetic'


def test_summary_switch_off_blocks_generation(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('assistant', 'synthetic'))
    board.sync(dbpath, home)
    command = [sys.executable, '-c', 'import json,sys; d=json.load(sys.stdin); print(json.dumps({"summary":"x"}))']
    with sqlite3.connect(dbpath) as db:
        db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('ai_summary','0')")
    session_board_summary.update_summaries(dbpath, command)
    with sqlite3.connect(dbpath) as db:
        assert db.execute('SELECT count(*) FROM summaries').fetchone()[0] == 0
        db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('ai_summary','1')")
    session_board_summary.update_summaries(dbpath, command)
    with sqlite3.connect(dbpath) as db:
        assert db.execute('SELECT count(*) FROM summaries').fetchone()[0] == 1
    assert session_board_summary.progress()['active'] is False


def test_summary_round_is_finished_only_when_its_queue_drains(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('assistant', 'synthetic'))
    board.sync(dbpath, home)
    # 0.4s inside the command, so the round is observably active while it runs.
    command = [sys.executable, '-c',
               'import json,time; time.sleep(0.4); print(json.dumps({"summary": "s", "attention": ""}))']
    worker = threading.Thread(target=session_board_summary.update_summaries, args=(dbpath, command))
    worker.start()
    deadline = time.time() + 5
    seen = {}
    while time.time() < deadline:
        seen = session_board_summary.progress()
        if seen['active'] and seen['total']:
            break
        time.sleep(0.02)
    assert seen['active'] is True and seen['total'] == 1
    worker.join(10)
    done = session_board_summary.progress()
    assert (done['active'], done['done'], done['total']) == (False, 1, 1)
    assert done['finished_at'] > 0


def test_summary_round_skips_when_nothing_moved(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('assistant', 'synthetic'))
    board.sync(dbpath, home)
    command = [sys.executable, '-c', 'import json; print(json.dumps({"summary": "s", "attention": ""}))']
    session_board_summary.update_summaries(dbpath, command, min_gap=0)
    session_board_summary.update_summaries(dbpath, command, min_gap=0)
    assert session_board_summary.progress()['total'] == 0   # nothing new: the round owes no calls


def test_repeated_rewinds_collapse_into_the_newest_card(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    parent = source.stem
    source.write_bytes(titled('同一个会话') + record('user', 'first'))
    board.sync(dbpath, home)
    first = source.with_name('44444444-4444-4444-8444-444444444444.jsonl')
    first.write_bytes(titled('同一个会话') + record('assistant', 'branch one', requestSessionId=parent))
    second = source.with_name('55555555-5555-4555-8555-555555555555.jsonl')
    second.write_bytes(titled('同一个会话') + record('assistant', 'branch two', requestSessionId=parent))
    os.utime(first, (time.time() - 600, time.time() - 600))
    board.sync(dbpath, home)
    items = board.list_items(dbpath, home)
    assert [item['id'] for item in items] == [second.stem]
    assert board.superseded_ids(dbpath) == {parent, first.stem}


def test_conversation_in_the_head_is_found_when_the_tail_is_attachments(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    filler = b''.join(record('attachment', 'x' * 900) for _ in range(200))   # pushes the message out of the tail window
    source.write_bytes(record('user', 'the only message') + filler)
    assert source.stat().st_size > 128 * 1024
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert [event['text'] for event in item['events']] == ['the only message']


def test_continuation_stays_visible_without_its_own_origin(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    parent = source.stem
    source.write_bytes(record('user', 'first question', entrypoint='claude-desktop-3p', origin={'kind': 'human'}))
    board.sync(dbpath, home)
    # A rewound/compacted segment starts by replaying the old conversation, so its own first user
    # record carries no origin — it must still count as part of the same session.
    child = source.with_name('33333333-3333-4333-8333-333333333333.jsonl')
    child.write_bytes(record('user', 'This session is being continued from a previous conversation that ran out of context.',
                             entrypoint='claude-desktop-3p', requestSessionId=parent))
    board.sync(dbpath, home)
    item = next(i for i in board.list_items(dbpath, home) if i['id'] == child.stem)
    assert item['agent'] is False


def test_entrypoint_is_relearned_when_written_late(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'hello'))
    board.sync(dbpath, home)
    with sqlite3.connect(dbpath) as db:
        assert db.execute("SELECT ifnull(entrypoint,'') FROM items").fetchone()[0] == ''
    with source.open('ab') as stream:
        stream.write(record('assistant', 'hi', entrypoint='claude-desktop-3p'))
    with sqlite3.connect(dbpath) as db:   # let the slow retry run on the next sync
        db.execute("UPDATE meta SET value='0' WHERE key='reclassify_at'")
    board.sync(dbpath, home)
    with sqlite3.connect(dbpath) as db:
        assert db.execute("SELECT entrypoint FROM items").fetchone()[0] == 'claude-desktop-3p'


def test_agent_launched_briefs_are_workers_not_sessions(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    brief = ('<pasted_content id="1">' + chr(10) +
             'Human: <system-reminder>Codebase and user instructions are shown below' + chr(10) +
             '</pasted_content>')
    source.write_bytes(record('user', brief, entrypoint='cli', origin={'kind': 'human'}))
    other = source.with_name('22222222-2222-4222-8222-222222222222.jsonl')
    other.write_bytes(record('user', 'please fix the build', entrypoint='cli', origin={'kind': 'human'}))
    board.sync(dbpath, home)
    items = {item['id']: item for item in board.list_items(dbpath, home)}
    assert items[source.stem]['agent'] is True    # another agent's brief, not the human opening a session
    assert items[other.stem]['agent'] is False


def test_tags_are_global_and_capped_per_session(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'go'))
    board.sync(dbpath, home)
    ident = board.list_items(dbpath, home)[0]['id']
    with sqlite3.connect(dbpath) as db:
        db.execute("DELETE FROM meta WHERE key='tags'")
        db.execute("UPDATE items SET group_name='旧分组' WHERE id=?", (ident,))
    board.open_db(dbpath).close()   # reopening migrates the old free-text group into a tag
    db = board.open_db(dbpath)
    migrated = board.tags_index(db)
    db.close()
    assert [(t['name'], t['count']) for t in migrated] == [('旧分组', 1)]
    tag = board.create_tag(dbpath, '测试', board.TAG_COLORS[3])
    for args in (('测试', board.TAG_COLORS[4]), ('颜色不对', '#123456')):
        try:
            board.create_tag(dbpath, *args)
            assert False, 'duplicate name or non-preset color'
        except ValueError:
            pass
    with sqlite3.connect(dbpath) as db:
        extra = [db.execute("INSERT INTO tags(name,color) VALUES(?,?)", (f't{i}', board.TAG_COLORS[i])).lastrowid
                 for i in range(4, 8)]
    try:
        board.update_item(dbpath, ident, {'tags': extra})
        assert False, 'per-session cap'
    except ValueError:
        pass
    board.update_item(dbpath, ident, {'tags': [tag['id'], migrated[0]['id']]})
    assert sorted(t['name'] for t in board.list_items(dbpath, home)[0]['tags']) == sorted(['测试', '旧分组'])
    board.delete_tag(dbpath, tag['id'])
    assert [t['name'] for t in board.list_items(dbpath, home)[0]['tags']] == ['旧分组']
    db = board.open_db(dbpath)
    assert '测试' not in {t['name'] for t in board.tags_index(db)}
    db.close()


def test_summary_ids_limited_to_running_lane(tmp_path, monkeypatch):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'go', entrypoint='claude-desktop', origin={'kind': 'human'}))
    board.sync(dbpath, home)
    ident = board.list_items(dbpath, home)[0]['id']
    live = lambda status: (lambda _home, fresh=False: {ident: {'status': status, 'link': '', 'name': ''}})

    monkeypatch.setattr(board, 'live_sessions', live('运行中'))
    assert board.summary_ids(dbpath, home) == {ident}
    monkeypatch.setattr(board, 'live_sessions', live('空闲'))
    assert board.summary_ids(dbpath, home) == {ident}        # idle but active within 30 min
    with sqlite3.connect(dbpath) as db:
        db.execute("UPDATE items SET source_time=source_time-7200")   # quiet for two hours
    assert board.summary_ids(dbpath, home) == set()
    board.update_item(dbpath, ident, {'state': '进行中'})
    assert board.summary_ids(dbpath, home) == {ident}        # the user put it in progress

    source.write_bytes(titled('btw: 顺手看一眼') + record('user', 'go', entrypoint='claude-desktop', origin={'kind': 'human'}))
    board.sync(dbpath, home)
    assert board.summary_ids(dbpath, home) == set()          # "btw" side questions are skipped


def test_background_sessions_are_not_summarised(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('assistant', 'worker chatter', entrypoint='sdk-cli'))
    board.sync(dbpath, home)
    session_board_summary.update_summaries(dbpath, [sys.executable, '-c', 'raise SystemExit("should not run")'])
    with sqlite3.connect(dbpath) as db:
        assert db.execute('SELECT COUNT(*) FROM summaries').fetchone()[0] == 0


def test_summary_failure_preserves_previous_text(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('assistant', 'first'))
    board.sync(dbpath, home)
    command = [sys.executable, '-c', 'print("{\\\"summary\\\":\\\"ok\\\"}")']
    session_board_summary.update_summaries(dbpath, command)
    with source.open('ab') as stream:
        stream.write(record('assistant', 'second'))
    board.sync(dbpath, home)
    session_board_summary.update_summaries(dbpath, [sys.executable, '-c', 'raise SystemExit(1)'], min_gap=0)
    summary = board.list_items(dbpath, home)[0]['summary']
    assert summary['summary'] == 'ok'
    assert summary['error'].startswith('摘要生成失败')
    assert summary['stale']


def test_live_status_uses_cli_even_if_metadata_is_stale(tmp_path, monkeypatch):
    home = tmp_path / '.claude'
    folder = home / 'sessions'
    folder.mkdir(parents=True)
    ident = '11111111-1111-4111-8111-111111111111'
    meta = folder / '1.json'
    meta.write_text(json.dumps({'sessionId': ident, 'hostSessionId': 'local_' + ident, 'status': 'idle'}), encoding='utf-8')
    old = time.time() - 3600
    os.utime(meta, (old, old))
    monkeypatch.setattr(board.Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(board.shutil, 'which', lambda _: 'fake-claude')
    class Result:
        stdout = json.dumps([{'sessionId': ident, 'status': 'busy'}])
    calls = []
    def fake_run(*args, **kwargs):
        calls.append(1)
        return Result()
    monkeypatch.setattr(board.subprocess, 'run', fake_run)
    live = board.live_sessions(home)[ident]
    board.live_sessions(home)
    assert len(calls) == 1
    assert live['status'] == '运行中'
    assert live['link'].endswith('local_' + ident)
    monkeypatch.setattr(board.shutil, 'which', lambda _: None)
    board.LIVE_CACHE.clear()
    assert ident not in board.live_sessions(home)


def test_server_allows_configured_origin(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'synthetic'))
    origin = 'https://board.example.ts.net'
    server = board.ThreadingHTTPServer(('127.0.0.1', 0), board.BaseHTTPRequestHandler)
    port = server.server_address[1]
    server.RequestHandlerClass = board.make_handler(dbpath, home, 'known-test-token', port, None, origin)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = http.client.HTTPConnection('127.0.0.1', port)
        host = {'Host': 'board.example.ts.net'}
        client.request('GET', '/', headers=host)
        assert client.getresponse().status == 200
        client.request('GET', '/api/items', headers={**host, 'X-Board-Token': 'known-test-token'})
        assert client.getresponse().status == 200
        client.request('POST', '/api/sync', body='{}', headers={**host, 'Origin': origin, 'X-Board-Token': 'known-test-token'})
        assert client.getresponse().status == 200
        # a page on another origin still cannot write, and an unknown host stays blocked
        client.request('POST', '/api/sync', body='{}',
                       headers={**host, 'Origin': 'http://attacker.test', 'X-Board-Token': 'known-test-token'})
        assert client.getresponse().status == 403
        client.request('GET', '/api/items', headers={'Host': 'attacker.test', 'X-Board-Token': 'known-test-token'})
        assert client.getresponse().status == 403
        client.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_tailscale_origin_reads_self_dnsname(monkeypatch):
    monkeypatch.setattr(board.shutil, 'which', lambda _: 'tailscale')

    class Result:
        stdout = '{"Self": {"DNSName": "xiao.tail1b6e93.ts.net."}}'

    monkeypatch.setattr(board.subprocess, 'run', lambda *a, **k: Result())
    assert board.tailscale_origin(43188) == 'https://xiao.tail1b6e93.ts.net'
    Result.stdout = json.dumps({'Web': {
        'box.example.ts.net:443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8765'}}},
        'box.example.ts.net:8443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:43188'}}}}})
    assert board.tailscale_origin(43188) == 'https://box.example.ts.net:8443'
    assert board.tailscale_origin(8765) == 'https://box.example.ts.net'
    Result.stdout = 'not json'
    assert board.tailscale_origin(43188) is None


def test_server_rejects_foreign_origin_and_host(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('user', 'synthetic'))   # untitled ones are background, not in the default view
    server = board.ThreadingHTTPServer(('127.0.0.1', 0), board.BaseHTTPRequestHandler)
    port = server.server_address[1]
    server.RequestHandlerClass = board.make_handler(dbpath, home, 'known-test-token', port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = http.client.HTTPConnection('127.0.0.1', port)
        client.request('GET', '/api/items', headers={'Host': 'attacker.test'})
        assert client.getresponse().status == 403
        client.request('GET', '/api/items')
        assert client.getresponse().status == 403
        client.request('POST', '/api/sync', body='{}', headers={'Origin': 'http://attacker.test', 'X-Board-Token': 'known-test-token'})
        assert client.getresponse().status == 403
        headers = {'Origin': f'http://127.0.0.1:{port}', 'X-Board-Token': 'known-test-token'}
        client.request('POST', '/api/sync', body='{}', headers=headers)
        assert client.getresponse().status == 200
        client.request('GET', '/api/items', headers={'X-Board-Token': 'known-test-token'})
        payload = json.loads(client.getresponse().read())
        assert isinstance(payload['summary'], dict)   # the page needs the round state to know when a refresh ends
        item = payload['items'][0]
        client.request('POST', '/api/tags', body=json.dumps({'name': 'test', 'color': board.TAG_COLORS[1]}), headers=headers)
        tag = json.loads(client.getresponse().read())['tag']
        client.request('POST', '/api/items/' + item['id'], body=json.dumps({'state': '进行中', 'tags': [tag['id']]}), headers=headers)
        assert client.getresponse().status == 200
        client.request('GET', '/api/items', headers={'X-Board-Token': 'known-test-token'})
        payload = json.loads(client.getresponse().read())
        updated = payload['items'][0]
        assert (updated['state'], [t['name'] for t in updated['tags']]) == ('进行中', ['test'])
        assert [(t['name'], t['count']) for t in payload['tags']] == [('test', 1)]
        client.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

def test_rewound_session_merges_into_one_card(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    parent = source.stem
    source.write_bytes(titled('同一个会话') + record('user', 'first'))
    board.sync(dbpath, home)
    # a rewind writes a new file that points back at the original session
    child = source.with_name('22222222-2222-4222-8222-222222222222.jsonl')
    child.write_bytes(titled('同一个会话') + record('assistant', 'continued', requestSessionId=parent))
    board.sync(dbpath, home)
    items = board.list_items(dbpath, home)
    assert len(items) == 1
    assert items[0]['id'] == child.stem and items[0]['forks'] == 1
    assert board.superseded_ids(dbpath) == {parent}

def test_compacted_session_merges_into_one_card(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    parent = source.stem
    source.write_bytes(titled('同一个会话') + record('user', 'first'))
    board.sync(dbpath, home)
    # compaction replays the whole history into a new file and only then points back at the old one
    child = source.with_name('33333333-3333-4333-8333-333333333333.jsonl')
    filler = record('user', 'x' * 4000) * 80  # taller than the head window classify reads
    child.write_bytes(titled('同一个会话') + filler + record('assistant', 'continued', requestSessionId=parent))
    board.sync(dbpath, home)
    items = board.list_items(dbpath, home)
    assert len(items) == 1
    assert items[0]['id'] == child.stem
    assert board.superseded_ids(dbpath) == {parent}


def test_compacted_session_links_through_host_conversation(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    parent = source.stem
    source.write_bytes(record('user', 'first'))
    board.sync(dbpath, home)
    # compaction keeps the Desktop conversation id and starts a new transcript id
    child = source.with_name('44444444-4444-4444-8444-444444444444.jsonl')
    child.write_bytes(record('user', 'first') + record('assistant', 'continued'))
    (home / 'sessions').mkdir()
    (home / 'sessions' / '1.json').write_text(json.dumps(
        {'sessionId': child.stem, 'hostSessionId': 'local_' + parent, 'status': 'busy'}))
    tag = board.create_tag(dbpath, '工作台', board.TAG_COLORS[2])
    board.update_item(dbpath, parent, {'state': '进行中', 'tags': [tag['id']], 'note': 'keep me'})
    board.sync(dbpath, home)
    items = board.list_items(dbpath, home)
    assert [item['id'] for item in items] == [child.stem]
    assert board.superseded_ids(dbpath) == {parent}
    # the continuation inherits the triage the user did on the earlier card
    assert (items[0]['state'], items[0]['note']) == ('进行中', 'keep me')
    assert [t['name'] for t in items[0]['tags']] == ['工作台']


def test_temp_dir_workers_stay_off_the_board(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    temp = Path(tempfile.gettempdir()) / 'worker-run'
    source.write_bytes(record('user', 'hi', cwd=str(temp), entrypoint='cli', origin={'kind': 'human'}))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['agent'] is True


def test_attention_flag_clears_once_acknowledged(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled('待办') + record('user', 'go'))
    board.sync(dbpath, home)
    ident = board.list_items(dbpath, home)[0]['id']
    db = board.open_db(dbpath)
    with db:
        db.execute("""INSERT INTO summaries(item_id,generation,position,summary,attention,kind,created_at,error,attempted_at)
                      VALUES(?,2,0,'做到一半','需要拍板','decision',?,'',0)""",
                   (ident, time.time()))
    db.close()
    item = board.list_items(dbpath, home)[0]
    assert item['pending'] is True
    board.update_item(dbpath, ident, {'attention_generation': item['summary']['generation'],
                                      'attention_position': item['summary']['position']})
    assert board.list_items(dbpath, home)[0]['pending'] is False
    db = board.open_db(dbpath)
    with db:
        db.execute("UPDATE summaries SET generation=3 WHERE item_id=?", (ident,))
    db.close()
    assert board.list_items(dbpath, home)[0]['pending'] is True   # a newer summary raises it again


def test_routine_summary_is_not_pending(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled('待办') + record('user', 'go'))
    board.sync(dbpath, home)
    ident = board.list_items(dbpath, home)[0]['id']
    db = board.open_db(dbpath)
    with db:
        db.execute("""INSERT INTO summaries(item_id,generation,position,summary,attention,kind,created_at,error,attempted_at)
                      VALUES(?,2,0,'PR 已开','请合并','routine',?,'',0)""", (ident, time.time()))
    db.close()
    item = board.list_items(dbpath, home)[0]
    assert item['pending'] is False
    assert item['routine'] is True


def test_user_reply_after_summary_clears_pending(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled('待办') + record('user', 'go') + record('assistant', '选 A 还是 B？'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    ident = item['id']
    db = board.open_db(dbpath)
    with db:
        db.execute("""INSERT INTO summaries(item_id,generation,position,summary,attention,kind,created_at,error,attempted_at)
                      VALUES(?,?,?,'等你选','选方案','decision',?,'',0)""",
                   (ident, item['events'][0]['generation'], item['events'][0]['position'], time.time()))
    db.close()
    assert board.list_items(dbpath, home)[0]['pending'] is True
    with source.open('ab') as stream:
        stream.write(record('user', '选 A'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['pending'] is False
    assert item['routine'] is False


def test_pending_expires_after_a_day(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled('待办') + record('user', 'go'))
    board.sync(dbpath, home)
    ident = board.list_items(dbpath, home)[0]['id']
    db = board.open_db(dbpath)
    with db:
        db.execute("""INSERT INTO summaries(item_id,generation,position,summary,attention,kind,created_at,error,attempted_at)
                      VALUES(?,2,0,'撞上权限','需要登录','blocked',?,'',0)""", (ident, time.time()))
    db.close()
    assert board.list_items(dbpath, home)[0]['pending'] is True
    with sqlite3.connect(dbpath) as db:
        db.execute("UPDATE events SET event_time='2020-01-01T00:00:00Z'")
    assert board.list_items(dbpath, home)[0]['pending'] is False


def test_risk_stays_pending_after_a_day_but_decision_does_not(tmp_path):
    for kind, expected in (('risk', True), ('decision', False)):
        home, source, dbpath = setup_source(tmp_path / kind)
        source.write_bytes(titled('待办') + record('user', 'go'))
        board.sync(dbpath, home)
        ident = board.list_items(dbpath, home)[0]['id']
        db = board.open_db(dbpath)
        with db:
            db.execute("""INSERT INTO summaries(item_id,generation,position,summary,attention,kind,created_at,error,attempted_at)
                          VALUES(?,2,0,'风险或待定','需要处理',?,?,'',0)""", (ident, kind, time.time()))
        db.close()
        old = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 48 * 3600))
        with sqlite3.connect(dbpath) as db:
            db.execute("UPDATE events SET event_time=?", (old,))
        assert board.list_items(dbpath, home)[0]['pending'] is expected


def test_summary_waits_for_the_refresh_gap(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('assistant', 'first'))
    board.sync(dbpath, home)
    first = [sys.executable, '-c', 'import json; print(json.dumps({"summary": "one", "attention": ""}))']
    second = [sys.executable, '-c', 'import json; print(json.dumps({"summary": "two", "attention": ""}))']
    session_board_summary.update_summaries(dbpath, first, min_gap=0)
    assert board.list_items(dbpath, home)[0]['summary']['summary'] == 'one'
    with source.open('ab') as stream:
        stream.write(record('assistant', 'second'))
    board.sync(dbpath, home)
    # a new message arrived, but the last call is inside the gap: keep the old text
    session_board_summary.update_summaries(dbpath, second, min_gap=300)
    assert board.list_items(dbpath, home)[0]['summary']['summary'] == 'one'
    # past the gap it refreshes
    session_board_summary.update_summaries(dbpath, second, min_gap=0)
    assert board.list_items(dbpath, home)[0]['summary']['summary'] == 'two'


def test_background_notifications_are_not_messages(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    note = '<pasted_content id="e1">' + chr(10) + '<system-reminder>' + chr(10) + '[SYSTEM NOTIFICATION - NOT USER INPUT]' + chr(10) + '<task-notification>job done</task-notification>'
    source.write_bytes(titled() + record('user', note))
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['events'] == []
    # a real paste keeps its text and loses the wrapper tag
    with source.open('ab') as stream:
        stream.write(record('user', '<pasted_content id="e2">' + chr(10) + '重做这一版'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert [e['text'] for e in item['events']] == ['重做这一版']


def test_board_runs_on_any_host_adapter(tmp_path, monkeypatch):
    """The core must not care which host produced the transcripts."""
    from scripts import session_board_hosts as hosts
    home = tmp_path / 'host'
    source = home / 'sessions' / '11111111-1111-4111-8111-111111111111.jsonl'
    source.parent.mkdir(parents=True)
    source.write_bytes(record('assistant', 'hello from another host'))

    class FakeHost(hosts.HostAdapter):
        name = 'fake'
        def transcripts(self, _home): return [source]
        def classify(self, _path): return ('fake-entry', 1, '')
        def message(self, record): return (record['type'], record['message']['content'], '')
        def live(self, _home): return {source.stem: {'status': '运行中', 'link': '', 'name': 'fake session'}}

    monkeypatch.setattr(board, 'HOST', FakeHost())
    dbpath = tmp_path / 'board.db'
    assert board.sync(dbpath, home)['ok']
    item = board.list_items(dbpath, home)[0]
    assert item['entrypoint'] == 'fake-entry'
    assert item['runtime'] == '运行中' and item['events'][0]['text'] == 'hello from another host'


def test_deleted_session_goes_to_the_trash_and_comes_back(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled('mine') + record('user', 'go'))
    board.sync(dbpath, home)
    board.update_item(dbpath, source.stem, {'state': '进行中'})
    content = source.read_bytes()
    source.unlink()
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['gone'] and item['state'] == '进行中' and 'path' not in item and not item['unread']
    assert board.summary_ids(dbpath, home) == set()
    assert session_board_chat._rows(dbpath, home) == []
    source.write_bytes(content)
    board.sync(dbpath, home)
    assert not board.list_items(dbpath, home)[0]['gone']
    assert board.summary_ids(dbpath, home) == {source.stem}


def test_moved_or_duplicated_session_is_not_gone(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('user', 'go'))
    old = time.time() - 30 * 86400
    board.sync(dbpath, home)
    os.utime(source, (old, old))
    board.sync(dbpath, home)
    moved = home / 'projects' / 'other' / source.name
    moved.parent.mkdir()
    os.replace(source, moved)                       # same inode, size and mtime, outside the scan window
    board.sync(dbpath, home)
    assert not board.list_items(dbpath, home)[0]['gone']
    source.write_bytes(moved.read_bytes())          # a second, newer copy
    for _ in range(3):
        board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert not item['gone'] and item['generation'] == 1
    source.unlink()
    board.sync(dbpath, home)
    assert not board.list_items(dbpath, home)[0]['gone']


def ai_titled(name):
    return (json.dumps({'type': 'ai-title', 'aiTitle': name}) + '\n').encode()


def test_auto_title_is_shown_but_does_not_count_as_a_manual_title(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'go', entrypoint='cli') + ai_titled('auto name'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['title'] == 'auto name' and item['agent'] and 'ai_title' not in item
    with source.open('ab') as stream:
        stream.write(titled('manual') + ai_titled('newer auto'))
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['title'] == 'manual'


def test_auto_title_is_backfilled_once(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'go') + ai_titled('auto name'))
    board.sync(dbpath, home)
    with sqlite3.connect(dbpath) as db:
        db.execute("UPDATE items SET ai_title=''")
        db.execute("DELETE FROM meta WHERE key='ai-title'")
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['title'] == 'auto name'


def test_resume_command_finds_the_project_dir_and_quotes_it(tmp_path, monkeypatch):
    host = session_board_hosts.ClaudeDesktopHost()
    ident = '11111111-1111-4111-8111-111111111111'
    root = tmp_path / "it's here"
    transcript = tmp_path / re.sub(r'[^A-Za-z0-9]', '-', str(root)) / (ident + '.jsonl')
    quoted = session_board_hosts.quote_dir(str(root), os.name == 'nt')
    assert host.resume_command(ident, transcript, str(root / 'sub' / 'deeper'), {}) == f'cd {quoted}; claude --resume {ident}'
    assert host.resume_command(ident, transcript, 'x\ny', {}) == f'claude --resume {ident}'
    assert host.resume_command(ident, transcript, '', {'attach': 'ab12'}) == 'claude attach ab12'
    assert session_board_hosts.quote_dir("a'b\u2019c", True) == "'a''b\u2019\u2019c'"
    assert session_board_hosts.quote_dir("a'b", False) == shlex.quote("a'b")


def test_background_sessions_report_their_state_without_a_session_file(tmp_path, monkeypatch):
    home = tmp_path / '.claude'
    home.mkdir()
    states = ['done', 'blocked', 'failed', 'stopped', 'working']
    rows = [{'sessionId': f'{n}1111111-1111-4111-8111-111111111111', 'id': f'job{n}', 'kind': 'background',
             'state': state} for n, state in enumerate(states)]
    rows[1]['status'] = 'busy'
    rows[4]['id'] = 'x; rm'
    class Result:
        stdout = json.dumps(rows)
    monkeypatch.setattr(board.Path, 'home', classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(board.shutil, 'which', lambda _: 'fake-claude')
    monkeypatch.setattr(board.subprocess, 'run', lambda *a, **k: Result())
    live = board.live_sessions(home, fresh=True)
    assert [live[r['sessionId']]['status'] for r in rows] == ['已结束', '待输入', '失败', '已停止', '运行中']
    assert [live[r['sessionId']]['attach'] for r in rows] == ['job0', 'job1', 'job2', 'job3', '']


def shape(*names):
    return (json.dumps({'type': 'api-request-shape', 'shape': {'tools': [{'name': n} for n in names]}}) + '\n').encode()


MIRROR = shape('mcp__server__x', 'EndConversation')


def test_only_working_tools_make_a_real_session(tmp_path):
    host = session_board_hosts.ClaudeDesktopHost()
    check = lambda line: host.runs_tools(json.loads(line))
    assert check(MIRROR) is False
    assert check(shape('Bash', 'mcp__server__x')) is True
    assert check(shape()) is None and check(record('user', 'Read')) is None
    path = tmp_path / 'x.jsonl'
    path.write_bytes(MIRROR + shape('Read') + MIRROR)
    assert not host.find_mirror(path)
    path.write_bytes(shape() + MIRROR)
    assert host.find_mirror(path)


def test_working_tools_win_across_incremental_syncs(tmp_path):
    home, source, dbpath = setup_source(tmp_path)

    def entry_after(line):
        with source.open('ab') as stream:
            stream.write(line)
        board.sync(dbpath, home)
        return board.list_items(dbpath, home)[0]['entrypoint']

    assert entry_after(record('user', 'go', entrypoint='cli')) == 'cli'
    assert entry_after(MIRROR) == 'sdk-relay'
    assert entry_after(shape('Bash')) == 'cli'
    assert entry_after(MIRROR) == 'cli'


def test_relayed_copy_moves_to_the_background_unless_named(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'go', entrypoint='cli', origin={'kind': 'human'}))
    board.sync(dbpath, home)
    assert not board.list_items(dbpath, home)[0]['agent']
    with source.open('ab') as stream:
        stream.write(MIRROR)                                   # written after the first sync
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['agent'] and item['entrypoint'] == 'sdk-relay' and not item['resume']
    with sqlite3.connect(dbpath) as db:
        db.execute("UPDATE items SET entrypoint=NULL")           # a relink re-reads the file
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['entrypoint'] == 'sdk-relay'
    with source.open('ab') as stream:
        stream.write(titled('mine'))
    board.sync(dbpath, home)
    item = board.list_items(dbpath, home)[0]
    assert item['entrypoint'] == 'cli' and not item['agent']


def test_large_relayed_copy_is_found_on_first_sync(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    filler = record('assistant', 'x' * 4000) * 100
    source.write_bytes(record('user', 'go', entrypoint='cli') + filler + MIRROR + filler)
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['entrypoint'] == 'sdk-relay'


def test_stored_relayed_copies_are_backfilled(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    cli = {'entrypoint': 'cli', 'origin': {'kind': 'human'}}
    deleted, real = [source.with_name(f'{n}2222222-2222-4222-8222-222222222222.jsonl') for n in (1, 2)]
    source.write_bytes(record('user', 'go', **cli) + record('assistant', 'ok'))
    deleted.write_bytes(record('assistant', 'only a reply', **cli))
    real.write_bytes(record('user', 'a real question', **cli))
    board.sync(dbpath, home)
    with source.open('ab') as stream:
        stream.write(MIRROR)
    board.sync(dbpath, home)
    with sqlite3.connect(dbpath) as db:                          # as stored before mirrors were recognised
        db.execute("UPDATE items SET entrypoint='cli'")
        db.execute("DELETE FROM events WHERE item_id=?", (source.stem,))   # event-less copies count too
        db.execute("DELETE FROM meta WHERE key='relay'")
    deleted.unlink()
    real.unlink()
    board.sync(dbpath, home)
    entry = {i['id']: i['entrypoint'] for i in board.list_items(dbpath, home)}
    assert entry == {source.stem: 'sdk-relay', deleted.stem: 'sdk-relay', real.stem: 'cli'}


def test_hand_placed_in_progress_lapses_and_can_be_placed_again():
    day, now = 86400, 1_000_000.0
    lane = session_board_chat.column_of
    assert lane('进行中', '未知', now - 8 * day, now) == '暂不关注'
    assert lane('进行中', '运行中', now - 8 * day, now) == '进行中'
    assert lane('进行中', '未知', now - 8 * day, now, 1, now - 60) == '进行中'     # just dragged back
    assert lane('已完成', '未知', now - 8 * day, now) == '已完成'


def test_side_chat_neither_shows_nor_takes_over_its_session(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    child = source.with_name('12222222-2222-4222-8222-222222222222.jsonl')
    branch = source.with_name('23333333-3333-4333-8333-333333333333.jsonl')
    source.write_bytes(titled('main') + record('user', 'go'))
    board.sync(dbpath, home)
    board.update_item(dbpath, source.stem, {'state': '进行中'})
    child.write_bytes(titled('Side chat') + record('user', 'aside', requestSessionId=source.stem))
    board.sync(dbpath, home)
    items = {i['id']: i for i in board.list_items(dbpath, home)}
    assert not items[source.stem]['agent'] and items[child.stem]['agent']
    assert items[child.stem]['state'] == '自动'
    branch.write_bytes(titled('other work') + record('user', 'fork', requestSessionId=source.stem))
    board.sync(dbpath, home)
    items = {i['id']: i for i in board.list_items(dbpath, home)}
    assert items[branch.stem]['state'] == '自动'


def test_page_loads_last_week_and_extra_views_on_request(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled('recent') + record('user', 'synthetic'))
    old = source.with_name('22222222-2222-4222-8222-222222222222.jsonl')
    old.write_bytes(titled('old') + record('user', 'another conversation'))
    board.sync(dbpath, home)
    stamp = time.time() - 8 * 86400
    os.utime(old, (stamp, stamp))
    board.sync(dbpath, home)
    assert len(board.list_items(dbpath, home)) == 2
    items, counts = board.page_items(dbpath, home, set())
    assert [i['title'] for i in items] == ['recent']
    source.unlink()
    items, counts = board.page_items(dbpath, home, set())
    assert (items, counts['gone']) == ([], 1)
    assert [i['title'] for i in board.page_items(dbpath, home, {'gone'})[0]] == ['recent']


def test_server_compresses_large_replies(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('user', 'synthetic ' * 400))
    board.sync(dbpath, home)
    server = board.ThreadingHTTPServer(('127.0.0.1', 0), board.BaseHTTPRequestHandler)
    port = server.server_address[1]
    server.RequestHandlerClass = board.make_handler(dbpath, home, 'known-test-token', port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = http.client.HTTPConnection('127.0.0.1', port)
        client.request('GET', '/api/items?with=agents,gone', headers={'X-Board-Token': 'known-test-token', 'Accept-Encoding': 'gzip'})
        response = client.getresponse()
        assert response.getheader('Content-Encoding') == 'gzip'
        assert json.loads(gzip.decompress(response.read()))['counts'] == {'agents': 0, 'gone': 0, 'removed': 0}
        client.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_queue_leaves_a_running_round_progress_alone(tmp_path):
    session_board_summary._STATUS.update(active=True, done=1, total=3)
    with session_board_summary._LOCK:
        session_board_summary.queue(tmp_path / 'board.db', ['unused'])
    assert (session_board_summary.progress()['done'], session_board_summary.progress()['total']) == (1, 3)
    session_board_summary._STATUS.update(active=False, done=0, total=0)


def test_summary_ids_skips_week_old_rows_without_touching_their_files(tmp_path, monkeypatch):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(titled() + record('user', 'synthetic'))
    board.sync(dbpath, home)
    stamp = time.time() - 8 * 86400
    os.utime(source, (stamp, stamp))
    board.sync(dbpath, home)
    monkeypatch.setattr(board.os.path, 'exists', lambda path: (_ for _ in ()).throw(AssertionError(path)))
    monkeypatch.setattr(board, 'live_sessions', lambda *a, **k: {})
    assert board.summary_ids(dbpath, home) == set()


def test_board_opts_out_of_windows_power_throttling():
    assert board.unthrottle() is (os.name == 'nt')


def test_new_session_is_classified_on_the_next_sync(tmp_path):
    home, source, dbpath = setup_source(tmp_path)
    source.write_bytes(record('user', 'go'))
    board.sync(dbpath, home)
    board.sync(dbpath, home)                          # uses up the slow retry
    source.write_bytes(record('user', 'go') + record('assistant', 'ok', entrypoint='cli'))
    board.sync(dbpath, home)
    board.sync(dbpath, home)
    assert board.list_items(dbpath, home)[0]['entrypoint'] == 'cli'
