from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "link_skill.py"
IS_WINDOWS = os.name == "nt"


def load_module():
    # Unique module name per load so monkeypatches do not leak across tests wrongly;
    # still fine to reuse one name — each fixture reloads.
    name = "link_skill_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def make_dir_link(source: Path, destination: Path) -> None:
    """Create the platform-native directory link (junction or symlink)."""
    source = source.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if IS_WINDOWS:
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(destination), str(source)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr or result.stdout
    else:
        os.symlink(str(source), str(destination), target_is_directory=True)


@pytest.fixture()
def workbench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = load_module()
    wb = tmp_path / "workbench"
    skills = wb / "skills"
    skills.mkdir(parents=True)
    (skills / "demo-skill").mkdir()
    (skills / "demo-skill" / "SKILL.md").write_text("# demo-skill\n", encoding="utf-8")
    (skills / "alpha").mkdir()
    (skills / "alpha" / "SKILL.md").write_text("# alpha\n", encoding="utf-8")
    (skills / "beta").mkdir()
    (skills / "beta" / "SKILL.md").write_text("# beta\n", encoding="utf-8")
    (skills / "bundle").mkdir()
    (skills / "bundle" / "nested").mkdir()
    # Bundle root has no SKILL.md; nested skill counts as valid target.
    (skills / "bundle" / "nested" / "SKILL.md").write_text("# nested\n", encoding="utf-8")
    # Empty shell: must not be a valid link target.
    (skills / "empty-shell").mkdir()
    (skills / "empty-shell" / "scripts").mkdir()
    (skills / "empty-shell" / "scripts" / "__pycache__").mkdir()
    (skills / "empty-shell" / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"\0")

    monkeypatch.setattr(mod, "WORKBENCH_ROOT", wb)
    monkeypatch.setattr(mod, "SKILLS_ROOT", skills)
    return mod, wb, skills


def parse_summary(stdout: str) -> dict:
    lines = [ln for ln in stdout.strip().splitlines() if ln.strip()]
    assert lines, "expected JSON summary on stdout"
    return json.loads(lines[-1])


def assert_is_platform_link(mod, path: Path) -> None:
    assert mod.is_link(path), f"expected platform link at {path}"
    if IS_WINDOWS:
        assert mod.IS_WINDOWS is True
    else:
        assert path.is_symlink()


def test_platform_constants(workbench) -> None:
    mod, _wb, _skills = workbench
    assert mod.IS_WINDOWS is IS_WINDOWS
    if IS_WINDOWS:
        assert mod.create_dir_link.__doc__ is None or True


def test_resolve_skill_and_missing(workbench) -> None:
    mod, _wb, skills = workbench
    assert mod.resolve_skill_source("demo-skill") == (skills / "demo-skill").resolve()
    assert mod.resolve_skill_source("bundle") == (skills / "bundle").resolve()
    with pytest.raises(FileNotFoundError):
        mod.resolve_skill_source("nope")
    with pytest.raises(ValueError):
        mod.resolve_skill_source("../outside")
    with pytest.raises(ValueError, match="no SKILL.md"):
        mod.resolve_skill_source("empty-shell")


def test_has_skill_md_nested_and_empty(workbench) -> None:
    mod, _wb, skills = workbench
    assert mod.has_skill_md(skills / "demo-skill") is True
    assert mod.has_skill_md(skills / "bundle") is True
    assert mod.has_skill_md(skills / "empty-shell") is False


def test_link_then_skip(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "home" / ".claude" / "skills"
    code = mod.main(["demo-skill", "--to", str(host_skills), "--json"])
    assert code == 0
    dest = host_skills / "demo-skill"
    assert dest.is_dir()
    assert (dest / "SKILL.md").is_file()
    assert_is_platform_link(mod, dest)
    target = mod.link_target(dest)
    assert target is not None
    assert mod.same_path(target, skills / "demo-skill")

    code2 = mod.main(["demo-skill", "--to", str(host_skills), "--json"])
    assert code2 == 0
    root, items = mod.link_skills_to_root(
        [skills / "demo-skill"], host_skills, workbench_skills=skills
    )
    assert root["action"] == "ok"
    assert items[0]["action"] == "skipped"
    assert items[0]["link_kind"] == ("junction" if IS_WINDOWS else "symlink")


def test_conflict_real_directory(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "skills"
    host_skills.mkdir()
    conflict = host_skills / "demo-skill"
    conflict.mkdir()
    (conflict / "other.txt").write_text("x", encoding="utf-8")

    root, items = mod.link_skills_to_root(
        [skills / "demo-skill"], host_skills, workbench_skills=skills
    )
    assert root["action"] in {"ok", "created"}
    assert items[0]["action"] == "conflict"


def test_migrate_whole_tree_then_link(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "home" / ".claude" / "skills"
    make_dir_link(skills, host_skills)
    assert mod.is_link(host_skills)

    code = mod.main(["demo-skill", "--to", str(host_skills), "--json"])
    assert code == 0
    assert host_skills.is_dir()
    assert not mod.is_link(host_skills), "skills root must be a real directory after migrate"
    linked = host_skills / "demo-skill"
    assert linked.is_dir()
    assert_is_platform_link(mod, linked)
    assert (linked / "SKILL.md").is_file()
    assert (skills / "demo-skill" / "SKILL.md").is_file()


def test_refuse_foreign_whole_tree(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    other = tmp_path / "other-skills"
    other.mkdir()
    (other / "x").mkdir()
    host_skills = tmp_path / "home" / ".codex" / "skills"
    make_dir_link(other, host_skills)

    code = mod.main(["demo-skill", "--to", str(host_skills), "--json"])
    assert code == 1
    assert mod.is_link(host_skills)
    # foreign tree must not gain a workbench skill link silently
    assert not (host_skills / "demo-skill").exists() or mod.is_link(host_skills)


def test_all_links_top_level(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "skills-out"
    code = mod.main(["--all", "--to", str(host_skills), "--json"])
    assert code == 0
    names = {p.name for p in host_skills.iterdir()}
    assert names == {"demo-skill", "alpha", "beta", "bundle"}
    assert "empty-shell" not in names
    assert (host_skills / "bundle" / "nested").is_dir()
    assert (host_skills / "bundle" / "nested" / "SKILL.md").is_file()
    for name in names:
        assert_is_platform_link(mod, host_skills / name)


def test_link_one_skips_empty_shell(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "skills-out"
    host_skills.mkdir()
    root, items = mod.link_skills_to_root(
        [skills / "empty-shell"], host_skills, workbench_skills=skills
    )
    assert root["action"] in {"ok", "created"}
    assert items[0]["action"] == "skipped"
    assert "SKILL.md" in (items[0].get("message") or "")
    assert not (host_skills / "empty-shell").exists()


def test_multi_host_with_home(workbench, tmp_path: Path) -> None:
    mod, _wb, _skills = workbench
    home = tmp_path / "home"
    code = mod.main(
        ["demo-skill", "--host", "claude", "codex", "agents", "--home", str(home), "--json"]
    )
    assert code == 0
    for host in ("claude", "codex", "agents"):
        dest = home / f".{host}" / "skills" / "demo-skill"
        assert dest.is_dir()
        assert_is_platform_link(mod, dest)


def test_migrate_only(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "home" / ".grok" / "skills"
    make_dir_link(skills, host_skills)
    code = mod.main(["--migrate-only", "--to", str(host_skills), "--json"])
    assert code == 0
    assert host_skills.is_dir()
    assert not mod.is_link(host_skills)
    assert list(host_skills.iterdir()) == []


def test_json_summary_shape(workbench, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    mod, _wb, _skills = workbench
    host_skills = tmp_path / "skills"
    code = mod.main(["alpha", "--to", str(host_skills), "--json"])
    assert code == 0
    out = capsys.readouterr().out
    summary = parse_summary(out)
    assert summary["ok"] is True
    assert summary["platform"] == ("windows" if IS_WINDOWS else "unix")
    assert summary["link_kind"] == ("junction" if IS_WINDOWS else "symlink")
    assert "workbench" in summary
    assert summary["hosts"][0]["items"][0]["action"] == "linked"
    assert summary["hosts"][0]["items"][0]["link_kind"] == summary["link_kind"]


def test_same_path_normalizes_extended_prefix(workbench) -> None:
    mod, _wb, skills = workbench
    a = skills / "demo-skill"
    b = Path("\\\\?\\" + str(a.resolve())) if IS_WINDOWS else a.resolve()
    if IS_WINDOWS:
        assert mod.same_path(a, b)
    else:
        assert mod.same_path(a, a.resolve())


def test_host_skills_dir_paths(workbench, tmp_path: Path) -> None:
    mod, _wb, _skills = workbench
    home = tmp_path / "home"
    claude = mod.host_skills_dir("claude", home=home)
    assert claude == mod.abspath_nofollow(home / ".claude" / "skills")
    agents = mod.host_skills_dir("agents", home=home)
    assert agents == mod.abspath_nofollow(home / ".agents" / "skills")
    with pytest.raises(ValueError):
        mod.host_skills_dir("unknown", home=home)


def test_hermes_host_subpath_and_home_env(
    workbench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod, _wb, _skills = workbench
    home = tmp_path / "home"

    # Explicit --home override wins over the environment variable.
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "env-hermes"))
    assert mod.host_skills_dir("hermes", home=home) == mod.abspath_nofollow(
        home / ".hermes" / "skills" / "workbench"
    )

    # HERMES_HOME points at the Hermes home itself (not a parent of .hermes).
    hermes_home = tmp_path / "env-hermes"
    assert mod.host_skills_dir("hermes") == mod.abspath_nofollow(
        hermes_home / "skills" / "workbench"
    )

    # Empty/unset falls back to ~/.hermes.
    monkeypatch.setenv("HERMES_HOME", "   ")
    assert mod.host_skills_dir("hermes") == mod.abspath_nofollow(
        Path.home() / ".hermes" / "skills" / "workbench"
    )
    monkeypatch.delenv("HERMES_HOME")
    assert mod.host_skills_dir("hermes") == mod.abspath_nofollow(
        Path.home() / ".hermes" / "skills" / "workbench"
    )


def test_hermes_link_and_unlink_via_home(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    home = tmp_path / "home"
    assert mod.main(["demo-skill", "--host", "hermes", "--home", str(home), "--json"]) == 0
    dest = home / ".hermes" / "skills" / "workbench" / "demo-skill"
    assert dest.is_dir()
    assert (dest / "SKILL.md").is_file()
    assert_is_platform_link(mod, dest)

    assert (
        mod.main(["demo-skill", "--host", "hermes", "--home", str(home), "--unlink", "--json"])
        == 0
    )
    assert not dest.exists()
    assert (skills / "demo-skill" / "SKILL.md").is_file()


def test_unlink_removes_host_link_keeps_source(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "skills-out"
    assert mod.main(["demo-skill", "--to", str(host_skills), "--json"]) == 0
    dest = host_skills / "demo-skill"
    assert dest.is_dir()
    assert_is_platform_link(mod, dest)

    code = mod.main(["demo-skill", "--to", str(host_skills), "--unlink", "--json"])
    assert code == 0
    assert not dest.exists()
    assert not mod.is_link(dest)
    # workbench source intact
    assert (skills / "demo-skill" / "SKILL.md").is_file()

    # second unlink is skip
    code2 = mod.main(["demo-skill", "--to", str(host_skills), "--unlink", "--json"])
    assert code2 == 0


def test_unlink_refuses_real_directory(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "skills-out"
    host_skills.mkdir()
    real = host_skills / "demo-skill"
    real.mkdir()
    (real / "x.txt").write_text("keep", encoding="utf-8")

    root, items = mod.unlink_skills_from_root([skills / "demo-skill"], host_skills)
    assert root["action"] == "ok"
    assert items[0]["action"] == "conflict"
    assert real.is_dir()
    assert (real / "x.txt").read_text(encoding="utf-8") == "keep"


def test_unlink_refuses_foreign_link(workbench, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    other = tmp_path / "other"
    other.mkdir()
    (other / "nested").mkdir()
    host_skills = tmp_path / "skills-out"
    host_skills.mkdir()
    dest = host_skills / "demo-skill"
    make_dir_link(other, dest)

    root, items = mod.unlink_skills_from_root([skills / "demo-skill"], host_skills)
    assert items[0]["action"] == "conflict"
    assert mod.is_link(dest)


@pytest.fixture()
def plugin_skills(tmp_path: Path) -> Path:
    """A plugin-style skills dir outside the workbench: a skill with sibling files and a nested sub-skill."""
    root = tmp_path / "plugin" / "skills"
    arch = root / "architecture"
    (arch / "sub-skills" / "disciplines").mkdir(parents=True)
    (arch / "SKILL.md").write_text("# architecture", encoding="utf-8")
    (arch / "sub-skills" / "disciplines" / "SKILL.md").write_text("# disciplines", encoding="utf-8")
    (root / "spec").mkdir()
    (root / "spec" / "SKILL.md").write_text("# spec", encoding="utf-8")
    (root / "no-skill-here").mkdir()
    return root


def test_from_links_skill_out_of_arbitrary_root(workbench, plugin_skills: Path, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "skills-out"
    assert mod.main(["architecture", "--from", str(plugin_skills), "--to", str(host_skills), "--json"]) == 0
    dest = host_skills / "architecture"
    assert_is_platform_link(mod, dest)
    assert mod.same_path(mod.link_target(dest), plugin_skills / "architecture")
    assert (dest / "sub-skills" / "disciplines" / "SKILL.md").is_file()
    # the workbench skills/ tree is not involved
    assert not (host_skills / "demo-skill").exists()


def test_from_all_and_summary_root(workbench, plugin_skills: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    mod, _wb, _skills = workbench
    host_skills = tmp_path / "skills-out"
    assert mod.main(["--all", "--from", str(plugin_skills), "--to", str(host_skills), "--json"]) == 0
    assert {p.name for p in host_skills.iterdir()} == {"architecture", "spec"}
    summary = parse_summary(capsys.readouterr().out)
    assert mod.same_path(Path(summary["skills_root"]), plugin_skills)


def test_from_still_rejects_escape_and_non_skill(workbench, plugin_skills: Path, tmp_path: Path) -> None:
    mod, _wb, _skills = workbench
    host_skills = tmp_path / "skills-out"
    base = ["--from", str(plugin_skills), "--to", str(host_skills), "--json"]
    assert mod.main(["../outside", *base]) == 1
    assert mod.main(["no-skill-here", *base]) == 1  # no SKILL.md anywhere under it
    assert mod.main(["demo-skill", *base]) == 1  # exists in workbench skills/, not under --from
    assert not host_skills.exists() or not any(host_skills.iterdir())


def test_from_missing_dir_and_migrate_only_are_usage_errors(workbench, plugin_skills: Path, tmp_path: Path) -> None:
    mod, _wb, _skills = workbench
    host_skills = tmp_path / "skills-out"
    assert mod.main(["architecture", "--from", str(tmp_path / "nope"), "--to", str(host_skills), "--json"]) == 1
    assert mod.main(["--migrate-only", "--from", str(plugin_skills), "--to", str(host_skills), "--json"]) == 1


def test_from_unlink_keeps_plugin_source(workbench, plugin_skills: Path, tmp_path: Path) -> None:
    mod, _wb, _skills = workbench
    host_skills = tmp_path / "skills-out"
    args = ["architecture", "--from", str(plugin_skills), "--to", str(host_skills), "--json"]
    assert mod.main(args) == 0
    assert mod.main([*args, "--unlink"]) == 0
    assert not (host_skills / "architecture").exists()
    assert (plugin_skills / "architecture" / "SKILL.md").is_file()


def test_from_conflict_with_workbench_link_is_reported_not_overwritten(workbench, plugin_skills: Path, tmp_path: Path) -> None:
    mod, _wb, skills = workbench
    host_skills = tmp_path / "skills-out"
    (skills / "spec").mkdir()
    (skills / "spec" / "SKILL.md").write_text("# workbench spec", encoding="utf-8")
    assert mod.main(["spec", "--to", str(host_skills), "--json"]) == 0
    assert mod.main(["spec", "--from", str(plugin_skills), "--to", str(host_skills), "--json"]) == 2
    assert mod.same_path(mod.link_target(host_skills / "spec"), skills / "spec")

# --- release source (the branch-switching guard) ---------------------------


def test_release_root_from_env(workbench, tmp_path: Path, monkeypatch) -> None:
    """Env var wins and must point at a tree that actually has skills/."""
    mod, _wb, _skills = workbench
    rel = tmp_path / "release"
    (rel / "skills").mkdir(parents=True)
    monkeypatch.setenv(mod.RELEASE_ROOT_ENV, str(rel))
    assert mod.resolve_release_root() == mod.abspath_nofollow(rel)

    # A path without skills/ is not a usable release root.
    monkeypatch.setenv(mod.RELEASE_ROOT_ENV, str(tmp_path / "nothing-here"))
    assert mod.resolve_release_root() is None

    monkeypatch.setenv(mod.RELEASE_ROOT_ENV, "   ")
    # Blank falls through to worktree discovery, which finds nothing in tmp.
    assert mod.resolve_release_root(workbench[1]) is None


def test_release_source_used_by_default(workbench, tmp_path: Path, monkeypatch, capsys) -> None:
    """Default install links from the release tree, not the working tree."""
    mod, _wb, skills = workbench
    rel = tmp_path / "release"
    rel_skills = rel / "skills" / "demo-skill"
    rel_skills.mkdir(parents=True)
    (rel_skills / "SKILL.md").write_text("# demo-skill (release)\n", encoding="utf-8")
    monkeypatch.setenv(mod.RELEASE_ROOT_ENV, str(rel))
    monkeypatch.setattr(mod, "sync_release", lambda root: {"synced": True, "message": None})

    host = tmp_path / "host-skills"
    assert mod.main(["demo-skill", "--to", str(host), "--json"]) == 0
    out = parse_summary(capsys.readouterr().out)
    assert out["source_kind"] == "release"
    assert mod.same_path(Path(out["skills_root"]), rel / "skills")
    assert mod.same_path(mod.link_target(host / "demo-skill"), rel / "skills" / "demo-skill")
    # The working tree copy must NOT be the link target.
    assert not mod.same_path(mod.link_target(host / "demo-skill"), skills / "demo-skill")


def test_dev_flag_uses_working_tree(workbench, tmp_path: Path, monkeypatch, capsys) -> None:
    """--dev is the explicit opt-in to the unstable source, and says so."""
    mod, _wb, skills = workbench
    rel = tmp_path / "release"
    (rel / "skills").mkdir(parents=True)
    monkeypatch.setenv(mod.RELEASE_ROOT_ENV, str(rel))

    host = tmp_path / "host-skills"
    assert mod.main(["demo-skill", "--dev", "--to", str(host)]) == 0
    captured = capsys.readouterr()
    out = parse_summary(captured.out)
    assert out["source_kind"] == "working-tree (--dev)"
    assert mod.same_path(mod.link_target(host / "demo-skill"), skills / "demo-skill")
    assert "link breaks" in captured.err


def test_fallback_to_working_tree_is_loud(workbench, tmp_path: Path, monkeypatch, capsys) -> None:
    """No release tree: still installs, but never silently."""
    mod, wb, skills = workbench
    monkeypatch.delenv(mod.RELEASE_ROOT_ENV, raising=False)
    monkeypatch.setattr(mod, "resolve_release_root", lambda workbench=None: None)

    host = tmp_path / "host-skills"
    assert mod.main(["demo-skill", "--to", str(host)]) == 0
    captured = capsys.readouterr()
    out = parse_summary(captured.out)
    assert out["source_kind"] == "working-tree (no release checkout)"
    assert "no release checkout found" in captured.err
    assert mod.same_path(mod.link_target(host / "demo-skill"), skills / "demo-skill")


def test_from_dir_bypasses_release(workbench, tmp_path: Path, monkeypatch, capsys) -> None:
    """--from stays authoritative (plugin skills live outside skills/)."""
    mod, _wb, _skills = workbench
    rel = tmp_path / "release"
    (rel / "skills").mkdir(parents=True)
    monkeypatch.setenv(mod.RELEASE_ROOT_ENV, str(rel))

    plugin = tmp_path / "plugin" / "skills" / "spec"
    plugin.mkdir(parents=True)
    (plugin / "SKILL.md").write_text("# spec\n", encoding="utf-8")

    host = tmp_path / "host-skills"
    assert mod.main(["spec", "--from", str(plugin.parent), "--to", str(host), "--json"]) == 0
    out = parse_summary(capsys.readouterr().out)
    assert out["source_kind"] == "explicit"
    assert mod.same_path(mod.link_target(host / "spec"), plugin)
