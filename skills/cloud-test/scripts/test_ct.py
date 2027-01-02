"""自检：python scripts/test_ct.py"""
import tempfile
import unittest
from pathlib import Path

from ct import blacklisted, hold_lock
from dev_hook import handle

RULES = """# 注释行
apps/api/src/a/real-fixture*.spec.ts  # 读仓库外素材
**/*.win.spec.ts  # 依赖 Windows
"""


class BlacklistTest(unittest.TestCase):
    def test_hits(self):
        for cmd in (
            "bash x.sh --spec apps/api/src/a/real-fixture-1.spec.ts",
            'pnpm exec vitest run "./apps/api/src/a/real-fixture.spec.ts"',
            "pnpm exec vitest run x.win.spec.ts",
        ):
            self.assertIsNotNone(blacklisted(cmd, RULES), cmd)
        self.assertEqual(blacklisted("vitest run packages/b/c.win.spec.ts", RULES)[1], "依赖 Windows")

    def test_package_relative_literal_path(self):
        self.assertIsNotNone(blacklisted("vitest run src/a/x.spec.ts", "apps/api/src/a/x.spec.ts"))

    def test_passes(self):
        self.assertIsNone(blacklisted("pnpm install && vitest run apps/api/src/a/other.spec.ts", RULES))
        self.assertIsNone(blacklisted("pnpm test:integration", RULES))
        self.assertIsNone(blacklisted("vitest run a.spec.ts", ""))


class LockTest(unittest.TestCase):
    def test_exclusive_until_closed(self):
        with tempfile.TemporaryDirectory() as d:
            first = hold_lock(Path(d) / "l")
            self.assertIsNone(hold_lock(Path(d) / "l"))
            first.close()
            hold_lock(Path(d) / "l").close()


class DevHookTest(unittest.TestCase):
    def test_checkpoint_once_per_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "s"
            run = lambda name, now: handle({"hook_event_name": name}, state, 2, "b", now)
            run("UserPromptSubmit", 0)
            self.assertIsNone(run("PostToolUse", 60))
            self.assertIn("additionalContext", run("PostToolUse", 130)["hookSpecificOutput"])
            self.assertIsNone(run("PostToolUse", 200))
            run("UserPromptSubmit", 300)
            self.assertIsNone(run("PostToolUse", 360))
            self.assertIsNotNone(run("PostToolUse", 430))

    def test_push_guard(self):
        def denied(command):
            event = {"hook_event_name": "PreToolUse", "tool_input": {"command": command}}
            return handle(event, Path("unused"), 2, "b", 0) is not None
        for bad in ("git push origin develop", "git push origin HEAD:main",
                    "cd x && git push -f origin +HEAD:refs/heads/develop"):
            self.assertTrue(denied(bad), bad)
        for ok in ("git push origin HEAD:claude/ct-dev-1", "git push origin fix/main-menu",
                   "git fetch origin develop", "git log origin/develop"):
            self.assertFalse(denied(ok), ok)


if __name__ == "__main__":
    unittest.main()
