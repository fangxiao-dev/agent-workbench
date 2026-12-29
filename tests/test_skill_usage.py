from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "skill_usage"
UNTIL = "2026-12-13T22:50:48.924Z"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


count = load("count_usage_under_test", SCRIPTS / "count_usage.py")
adapter = load("claude_code_adapter_under_test", SCRIPTS / "claude_code_adapter.py")

SKILL_HEADER = "\t".join(
    ["timestamp", "skill", "args", "session_id", "session_title", "project",
     "is_subagent", "agent_file", "archived", "source", "tool_use_id"]
)
SLASH_HEADER = "\t".join(
    ["timestamp", "command", "category", "args", "session_id", "session_title", "project",
     "is_subagent", "archived", "source"]
)


def skill_line(ts, skill, sid, sub="", archived="", tid=""):
    return "\t".join([ts, skill, "", sid, "", "proj", sub, "", archived, "transcript", tid])


def slash_line(ts, cmd, cat, sid, source="transcript"):
    return "\t".join([ts, cmd, cat, "", sid, "", "proj", "", "", source])


def write_records(data: Path, skills: list[str], slashes: list[str]) -> None:
    data.mkdir(parents=True, exist_ok=True)
    (data / "skill_call_records.tsv").write_text("\n".join([SKILL_HEADER, *skills]) + "\n", encoding="utf-8")
    (data / "slash_call_records.tsv").write_text("\n".join([SLASH_HEADER, *slashes]) + "\n", encoding="utf-8")


@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "skills" / "alpha").mkdir(parents=True)
    (root / "skills" / "alpha" / "SKILL.md").write_text("---\nname: alpha\n---\n", encoding="utf-8")
    arch = root / "plugin-marketplace" / "plugins" / "impl-package" / "skills" / "review-architecture"
    arch.mkdir(parents=True)
    (arch / "SKILL.md").write_text("---\nname: review-architecture\n---\n", encoding="utf-8")
    return root


def test_counts_drop_unavailable_names_and_apply_aliases(tmp_path, repo):
    data = tmp_path / "data"
    write_records(
        data,
        skills=[
            skill_line("2026-12-01T10:00:00.000Z", "alpha", "s1", tid="t1"),
            skill_line("2026-12-01T11:00:00.000Z", "alpha", "s2", sub="yes", tid="t2"),
            skill_line("2026-12-02T10:00:00.000Z", "architecture-review", "s1", archived="yes", tid="t3"),
            skill_line("2026-12-03T10:00:00.000Z", "gone-skill", "s3", tid="t4"),
        ],
        slashes=[
            slash_line("2026-12-01T10:00:00.000Z", "/usage", "内置命令", "s9", source="history-only"),
            slash_line("2026-12-01T10:01:00.000Z", "/gone", count.TYPED, "s3", source="history-only"),
            slash_line("2026-12-01T10:05:00.000Z", "/architecture-review", count.TYPED, "s1"),
        ],
    )

    result = count.compute(data, repo)

    assert result["skill_table"]["alpha"]["n"] == 2
    assert result["skill_table"]["alpha"]["sub"] == 1
    renamed = result["skill_table"]["impl-package:review-architecture"]
    assert renamed["n"] == 1 and renamed["arch"] == {"s1"}
    assert "gone-skill" not in result["skill_table"]
    assert result["dropped_skill_table"]["gone-skill"]["n"] == 1
    assert result["slash_table"]["/usage"]["hist"] == 1  # built-in commands are never dropped
    assert "/impl-package:review-architecture" in result["slash_table"]
    assert "/gone" in result["dropped_slash_table"]
    assert result["renamed"][("architecture-review", "impl-package:review-architecture", "skill")] == 1


def test_inventory_file_adds_host_names(tmp_path, repo):
    data = tmp_path / "data"
    write_records(data, [skill_line("2026-12-03T10:00:00.000Z", "git-commit", "s3", tid="t4")], [])
    (data / "inventory.txt").write_text("git-commit\n# comment\n", encoding="utf-8")

    result = count.compute(data, repo)

    assert result["skill_table"]["git-commit"]["n"] == 1
    assert result["dropped_skill_table"] == {}


def test_report_states_headline_and_excluded_names(tmp_path, repo):
    data = tmp_path / "data"
    write_records(
        data,
        skills=[
            skill_line("2026-12-01T10:00:00.000Z", "alpha", "s1", tid="t1"),
            skill_line("2026-12-01T11:00:00.000Z", "alpha", "s2", sub="yes", tid="t2"),
            skill_line("2026-12-02T10:00:00.000Z", "architecture-review", "s1", tid="t3"),
            skill_line("2026-12-03T10:00:00.000Z", "gone-skill", "s3", tid="t4"),
        ],
        slashes=[],
    )

    text = count.render(count.compute(data, repo))

    assert "Skill 工具调用 **3 次**，2 个名字，涉及 2 个会话。" in text
    assert "| `gone-skill` | 1 | 1 | 2026-12-03 | 2026-12-03 |" in text
    assert "## 清单外（已从上表剔除）" in text


def test_report_reads_adapter_meta(tmp_path, repo):
    data = tmp_path / "data"
    write_records(data, [skill_line("2026-12-01T10:00:00.000Z", "alpha", "s1", tid="t1")], [])
    (data / "meta.json").write_text(
        json.dumps({"until": UNTIL, "transcript_files": {"top": 2, "sub": 1}}), encoding="utf-8"
    )

    text = count.render(count.compute(data, repo))

    assert f"数据截止：{UNTIL}" in text
    assert "子代理 1 个文件" in text


# Adapter: a synthetic ~/.claude with one origin session, one fork copy, one subagent file,
# one untimed snapshot record, one record after the cutoff, and a history file.

def ms(ts: str) -> int:
    return round(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)


def write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def record(ts: str, sid: str, uuid: str, content, kind: str = "assistant") -> str:
    return json.dumps({"type": kind, "uuid": uuid, "sessionId": sid, "timestamp": ts,
                       "message": {"role": kind, "content": content}})


def tool_use(tid: str, name: str, skill: str, args: str = "") -> list:
    return [{"type": "tool_use", "id": tid, "name": name, "input": {"skill": skill, "args": args}}]


def typed(cmd: str) -> str:
    return (f"<command-name>{cmd}</command-name>\n<command-message>{cmd[1:]}</command-message>\n"
            "<command-args></command-args>")


def read_tsv(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").split("\n")
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]


@pytest.fixture()
def host(tmp_path):
    home = tmp_path / ".claude"
    demo = home / "projects" / "D--CodeSpace-demo"
    write_lines(demo / "sess-b.jsonl", [
        record("2026-12-01T10:00:00.000Z", "sess-b", "u-usage", typed("/usage"), kind="user"),
        record("2026-12-01T10:01:00.000Z", "sess-b", "a-1", tool_use("tu-1", "Skill", "impl-package:do-review", "--x")),
        json.dumps({"type": "file-history-snapshot", "sessionId": "sess-b",
                    "message": {"role": "assistant", "content": tool_use("tu-untimed", "Skill", "alpha")}}),
        record("2026-12-14T00:00:00.000Z", "sess-b", "a-2", tool_use("tu-late", "Skill", "alpha")),
    ])
    # The fork copy sorts first, but its records still carry the origin sessionId.
    write_lines(demo / "sess-a.jsonl", [
        record("2026-12-01T10:00:00.000Z", "sess-b", "u-usage", typed("/usage"), kind="user"),
        record("2026-12-01T10:01:00.000Z", "sess-b", "a-1", tool_use("tu-1", "Skill", "impl-package:do-review", "--x")),
    ])
    # A replayed copy re-stamped with its own session id, in a file that sorts before the origin.
    write_lines(demo / "sess-0.jsonl", [
        record("2026-12-01T10:01:00.000Z", "sess-0", "a-1", tool_use("tu-1", "Skill", "impl-package:do-review", "--x")),
    ])
    write_lines(demo / "sess-b" / "subagents" / "agent-1.jsonl", [
        record("2026-12-01T10:05:00.000Z", "sess-b", "a-3", tool_use("tu-sub", "mcp__x__Skill", "alpha")),
    ])
    write_lines(home / "skills" / "mine" / "SKILL.md", ["---", "name: mine", "---"])
    project = "D:\\CodeSpace\\demo"
    write_lines(home / "history.jsonl", [
        json.dumps({"display": "/usage", "timestamp": ms("2026-12-01T09:59:59.000Z"), "project": project, "sessionId": "sess-b"}),
        json.dumps({"display": "/compact", "timestamp": ms("2026-12-02T10:00:00.000Z"), "project": project, "sessionId": "sess-b"}),
        json.dumps({"display": "plain text", "timestamp": ms("2026-12-02T11:00:00.000Z"), "project": project, "sessionId": "sess-b"}),
        json.dumps({"display": "/alpha fix it", "timestamp": ms("2026-12-03T10:00:00.000Z"), "project": project, "sessionId": "sess-zz"}),
        json.dumps({"display": "/usage", "timestamp": ms("2026-12-14T00:00:00.000Z"), "project": project, "sessionId": "sess-b"}),
    ])
    meta_root = tmp_path / "meta"
    write_lines(meta_root / "acct" / "local_1.json", [json.dumps(
        {"cliSessionId": "sess-b", "sessionId": "local_1", "title": "Demo Title", "isArchived": True})])
    return home, meta_root


def capture(tmp_path, host):
    home, meta_root = host
    out = tmp_path / "out"
    adapter.main([str(out), "--until", UNTIL, "--claude-home", str(home), "--meta-root", str(meta_root)])
    return out


def test_clean_keeps_one_tsv_cell_per_line():
    assert adapter.clean("a\tb\nc\r\n") == "a\\tb\\nc\\r\\n"
    assert adapter.clean(None) == ""


def test_adapter_keeps_origin_copy_and_skips_untimed_and_late_calls(tmp_path, host):
    out = capture(tmp_path, host)
    skills = {r["tool_use_id"]: r for r in read_tsv(out / "skill_call_records.tsv")}

    assert set(skills) == {"tu-1", "tu-sub"}
    assert skills["tu-1"]["session_id"] == "sess-b"  # not the fork copy in sess-a
    assert skills["tu-1"]["project"] == "D--CodeSpace-demo"
    assert skills["tu-1"]["session_title"] == "Demo Title" and skills["tu-1"]["archived"] == "yes"
    assert skills["tu-sub"]["is_subagent"] == "yes" and skills["tu-sub"]["agent_file"] == "agent-1.jsonl"
    assert skills["tu-sub"]["skill"] == "alpha"


def test_adapter_drops_history_entries_already_in_transcripts(tmp_path, host):
    out = capture(tmp_path, host)
    slashes = read_tsv(out / "slash_call_records.tsv")
    keyed = {(r["command"], r["source"]): r for r in slashes}

    assert len(slashes) == 3  # /usage from the transcript; /compact and /alpha from history only
    assert ("/usage", "transcript") in keyed
    assert ("/usage", "history-only") not in keyed  # the history line is covered by the typed record
    assert keyed[("/compact", "history-only")]["category"] == adapter.BUILTIN
    assert keyed[("/alpha", "history-only")]["category"] == adapter.TYPED
    assert keyed[("/alpha", "history-only")]["args"] == "fix it"
    assert keyed[("/alpha", "history-only")]["project"] == "D--CodeSpace-demo"


def test_adapter_inventory_meta_and_counter_round_trip(tmp_path, host, repo):
    out = capture(tmp_path, host)

    assert "mine" in (out / "inventory.txt").read_text(encoding="utf-8").split()
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["until"] == UNTIL
    assert meta["transcript_files"] == {"top": 3, "sub": 1}
    assert meta["history_lines"] == 5
    assert meta["archived_sessions"] == 1

    result = count.compute(out, repo)
    assert result["skill_table"]["alpha"]["n"] == 1
    assert result["dropped_skill_table"]["impl-package:do-review"]["n"] == 1  # not in the repo fixture
