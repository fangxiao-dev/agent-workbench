"""自检：python scripts/test_ct_queue.py

队列与收结果逻辑。只用临时目录里的本地仓库和裸仓库当 origin，不访问网络，不调用 claude。
"""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import ct

CFG = SimpleNamespace(resume_on_fail=False, claude="claude")
BLACKLIST = "apps/api/src/a/real.spec.ts  # 读仓库外素材\n"


class RepoCase(unittest.TestCase):
    """每个用例一套独立的工作仓库、origin 和 CT_HOME。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {
            "CT_HOME": str(self.tmp / "home"), "CT_SESSION_ID": "",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        })
        env.start()
        self.addCleanup(env.stop)
        origin, self.work = self.tmp / "origin.git", self.tmp / "work"
        ct.git("init", "--bare", "--quiet", str(origin))
        ct.git("init", "--quiet", str(self.work))
        self.addCleanup(os.chdir, os.getcwd())  # 清理顺序相反：先切回，再删临时目录
        os.chdir(self.work)
        ct.git("remote", "add", "origin", str(origin))
        self.sha = self.commit({"app.sh": "true\n",
                                ".cloud-run/blacklist.txt": BLACKLIST})
        self.q = ct.queue_dir()

    def commit(self, files):
        for name, text in files.items():
            path = Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        ct.git("add", "--all")
        ct.git("commit", "--quiet", "-m", "c")
        return ct.git("rev-parse", "HEAD")

    def push_branch(self, branch, files):
        """在 origin 的分支上追加一个提交，工作区回到原处。"""
        base = ct.git("symbolic-ref", "--short", "HEAD")
        exists = subprocess.run(["git", "rev-parse", "--verify", "--quiet", branch],
                                capture_output=True).returncode == 0
        ct.git("checkout", "--quiet", *([branch] if exists else ["-b", branch]))
        self.commit(files)
        ct.git("push", "--quiet", "origin", branch)
        ct.git("checkout", "--quiet", base)

    def running(self, task_id="t1", started_ago=0, **extra):
        task = {"id": task_id, "name": "n", "sha": self.sha, "timeout_min": 30,
                "started_at": time.time() - started_ago, **extra}
        ct.save(self.q / "running" / f"{task_id}.json", task)
        return task

    def collect(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ct.collect(self.q, CFG)
        return out.getvalue()

    def state(self, task_id="t1"):
        return ct.find(self.q, task_id)


class AddTest(RepoCase):
    def add(self, **override):
        args = dict(name="n", cmd="vitest run a.spec.ts", cmd_file=None, ref="HEAD",
                    timeout=30, session="", allow_dirty=False)
        args.update(override)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ct.cmd_add(SimpleNamespace(**args))
        return out.getvalue().strip()

    def refused(self, **override):
        with self.assertRaises(SystemExit) as caught:
            self.add(**override)
        self.assertEqual(list((self.q / "pending").iterdir()), [])
        return str(caught.exception.code)

    def test_writes_pending_task(self):
        task_id = self.add(session="s1")
        task = ct.load(self.q / "pending" / f"{task_id}.json")
        self.assertEqual(task, {"id": task_id, "name": "n", "sha": self.sha,
                                "command": "vitest run a.spec.ts", "timeout_min": 30,
                                "session_id": "s1"})

    def test_refuses_dirty_worktree_unless_allowed(self):
        Path("new.txt").write_text("x", encoding="utf-8")
        self.assertIn("未提交", self.refused())
        self.assertTrue(self.add(allow_dirty=True))

    def test_refuses_blacklisted_command(self):
        message = self.refused(cmd="vitest run apps/api/src/a/real.spec.ts")
        self.assertIn("apps/api/src/a/real.spec.ts", message)
        self.assertIn("读仓库外素材", message)

    def test_blacklist_applies_to_command_file(self):
        cmd_file = self.tmp / "cmd.sh"
        cmd_file.write_text("vitest run apps/api/src/a/real.spec.ts\n", encoding="utf-8-sig")
        self.assertIn("黑名单", self.refused(cmd=None, cmd_file=str(cmd_file)))

    def test_timeout_range(self):
        for bad in (0, 56, -1):
            with self.subTest(timeout=bad):
                self.assertIn("1 到 55", self.refused(timeout=bad))
        for ok in (1, 55):
            with self.subTest(timeout=ok):
                self.assertTrue(self.add(timeout=ok))


class CollectTest(RepoCase):
    def push_result(self, sha, status="pass", task_id="t1"):
        result = {"sha": sha, "status": status, "exit_code": 0, "duration_s": 7, "model": "m"}
        self.push_branch(ct.RESULT_PREFIX + task_id,
                         {"result.json": json.dumps(result), "log.txt": "日志内容\n"})

    def test_result_branch_moves_task_to_done(self):
        self.running()
        self.push_result(self.sha)
        self.collect()
        state, task = self.state()
        self.assertEqual((state, task["status"]), ("done", "pass"))
        self.assertEqual((task["exit_code"], task["duration_s"], task["model"]), (0, 7, "m"))
        self.assertFalse((self.q / "running" / "t1.json").exists())
        log = (self.q / "logs" / "t1.log").read_text(encoding="utf-8")
        self.assertEqual(log.strip(), "日志内容")

    def test_sha_mismatch_is_error(self):
        self.running()
        self.push_result("0" * 40)
        self.collect()
        self.assertEqual(self.state()[1]["status"], "error")

    def test_unreadable_result_is_error_and_later_tasks_still_collected(self):
        good = json.dumps({"sha": self.sha, "status": "pass"})
        broken = {
            "a-no-result": {"log.txt": "x"},
            "b-no-log": {"result.json": good},
            "c-bad-json": {"result.json": "{", "log.txt": "x"},
            "d-not-object": {"result.json": "[]", "log.txt": "x"},
            "e-no-status": {"result.json": json.dumps({"sha": self.sha}), "log.txt": "x"},
        }
        base = ct.git("rev-parse", "HEAD")
        for task_id, files in broken.items():
            self.running(task_id)
            self.push_branch(ct.RESULT_PREFIX + task_id, files)
            self.assertEqual(ct.git("rev-parse", "HEAD"), base)
        self.running("z-good")  # 按文件名排在坏任务之后
        self.push_result(self.sha, task_id="z-good")
        self.collect()
        for task_id in broken:
            with self.subTest(task=task_id):
                state, task = self.state(task_id)
                self.assertEqual((state, task["status"]), ("done", "error"))
                self.assertTrue(task["error"])
        self.assertEqual(self.state("z-good")[1]["status"], "pass")

    def test_fetch_failure_leaves_task_running(self):
        self.running()
        self.push_result(self.sha)
        real = ct.git

        def flaky(*args, **kwargs):
            if args[0] == "fetch":
                raise RuntimeError("网络抖动")
            return real(*args, **kwargs)

        with mock.patch.object(ct, "git", flaky), self.assertRaises(RuntimeError):
            self.collect()
        self.assertEqual(self.state()[0], "running")

    def test_lost_only_after_timeout_plus_grace(self):
        limit = (30 + ct.LOST_GRACE_MIN) * 60
        self.running("early", started_ago=limit - 60)
        self.running("late", started_ago=limit + 60)
        self.collect()
        self.assertEqual(self.state("early")[0], "running")
        state, task = self.state("late")
        self.assertEqual((state, task["status"]), ("done", "lost"))


class CollectDevTest(RepoCase):
    branch = ct.DEV_PREFIX + "t1"
    plan = "计划\ncse_abc123\n"

    def start(self, **extra):
        self.running(kind="dev", round=1, **extra)

    def push_plan(self):
        self.push_branch(self.branch, {".cloud-run/dev/plan.md": self.plan})

    def push_report(self, first_line):
        self.push_branch(self.branch, {".cloud-run/dev/report.md": first_line + "\n正文\n"})

    def log(self):
        return (self.q / "logs" / "t1.log").read_text(encoding="utf-8")

    def test_plan_only_stays_running_and_records_session(self):
        self.start()
        self.push_plan()
        self.assertIn("[plan]", self.collect())
        state, task = self.state()
        self.assertEqual((state, task["cloud_session"]), ("running", "cse_abc123"))
        self.assertIn("计划", self.log())
        self.assertEqual(self.collect(), "")  # 分支没动，不重复提示

    def test_matching_report_finishes_with_third_word(self):
        for status in ("done", "partial", "blocked"):
            with self.subTest(status=status):
                task_id = f"dev-{status}"
                self.running(task_id, kind="dev", round=1)
                self.push_branch(ct.DEV_PREFIX + task_id, {
                    ".cloud-run/dev/plan.md": self.plan,
                    ".cloud-run/dev/report.md": f"round 1 {status}\n正文\n"})
                self.collect()
                state, task = self.state(task_id)
                self.assertEqual((state, task["status"]), ("done", status))
                self.assertEqual(task["cloud_session"], "cse_abc123")
                log = (self.q / "logs" / f"{task_id}.log").read_text(encoding="utf-8")
                self.assertIn("正文", log)
                self.assertIn("---- plan ----", log)

    def test_old_report_does_not_finish_next_round(self):
        self.start()
        self.push_plan()
        self.push_report("round 1 done")
        self.collect()
        _, task = self.state()
        # 模拟 cmd_say 续派
        task.update(round=2, started_at=time.time())
        task.pop("status")
        task.pop("finished_at")
        ct.move(task, "done", "running", self.q)

        self.collect()
        self.assertEqual(self.state()[0], "running")
        # 分支有新提交，但 report.md 还是上一轮的
        self.push_branch(self.branch, {"work.txt": "x"})
        self.collect()
        self.assertEqual(self.state()[0], "running")

        self.push_report("round 2 partial")
        self.collect()
        state, task = self.state()
        self.assertEqual((state, task["status"]), ("done", "partial"))

    def test_lost_when_branch_stops_moving(self):
        self.start(started_ago=(30 + ct.LOST_GRACE_MIN) * 60 + 60)
        self.push_plan()
        self.collect()  # 本次有新提交，只读分支
        self.assertEqual(self.state()[0], "running")
        self.collect()
        self.assertEqual(self.state()[1]["status"], "lost")


class FindDescribeTest(RepoCase):
    def put(self, state, **extra):
        task = {"id": "t1", "name": "任务", "sha": self.sha, **extra}
        ct.save(self.q / state / "t1.json", task)
        return task

    def test_find_prefers_done_then_running_then_pending(self):
        for state in ("pending", "running", "done"):
            self.put(state, mark=state)
            self.assertEqual(ct.find(self.q, "t1"), (state, ct.load(self.q / state / "t1.json")))

    def test_find_unknown_id_exits(self):
        with self.assertRaises(SystemExit) as caught:
            ct.find(self.q, "nope")
        self.assertIn("nope", str(caught.exception.code))

    def test_describe_uses_state_until_status_exists(self):
        line = ct.describe("pending", self.put("pending"), self.q)
        self.assertEqual(line.split(), ["t1", "pending", self.sha[:8], "任务"])

    def test_describe_result_and_log_path(self):
        task = self.put("done", status="fail", exit_code=1, duration_s=7)
        log = self.q / "logs" / "t1.log"
        log.write_text("x", encoding="utf-8")
        text = ct.describe("done", task, self.q)
        self.assertIn("fail", text)
        self.assertIn("exit=1 7s  model=未知", text)
        self.assertIn(f"log: {log}", text)
        task.update(status="pass", model="m")
        text = ct.describe("done", task, self.q)
        self.assertIn("model=m", text)
        self.assertIn(f"log: {log}", text)  # 通过的任务也打印日志路径


class DispatchTest(RepoCase):
    def test_collect_failure_does_not_block_launch(self):
        class Tty(io.StringIO):
            def isatty(self):
                return True

        ct.save(self.q / "pending" / "p1.json",
                {"id": "p1", "name": "n", "sha": self.sha, "timeout_min": 5})
        cfg = SimpleNamespace(drain=True, interval=0, resume_on_fail=False)
        out = Tty()
        with mock.patch.object(ct, "collect", side_effect=RuntimeError("超时")), \
                mock.patch.object(ct, "launch", lambda task, q, cfg: ct.finish(task, q, "pass", cfg)), \
                mock.patch("sys.stdin", Tty()), mock.patch("sys.stdout", out):
            ct.cmd_dispatch(cfg)
        self.assertEqual(self.state("p1")[0], "done")
        self.assertIn("超时", out.getvalue())


class ConfigDirTest(RepoCase):
    def launch(self):
        """跑一次 launch，claude 用假的；返回任务分支里的文件和发给云端的指令。"""
        real, sent = subprocess.run, []

        def fake(args, **kwargs):
            if args[0] == "git":
                return real(args, **kwargs)
            sent.append(args[2])
            return SimpleNamespace(returncode=0)

        task = {"id": "t1", "name": "n", "sha": self.sha, "command": "true", "timeout_min": 5}
        with mock.patch.object(ct.shutil, "which", return_value="claude"), \
                mock.patch.object(ct.subprocess, "run", side_effect=fake), \
                contextlib.redirect_stdout(io.StringIO()):
            ct.launch(task, self.q, CFG)
        files = ct.git("ls-tree", "-r", "--name-only", ct.TASK_PREFIX + "t1").split()
        return files, sent[0]

    def check(self, cfg_dir):
        files, prompt = self.launch()
        for name in ("run-test.sh", "task.env", "cmd.sh"):
            self.assertIn(f"{cfg_dir}/{name}", files)
        self.assertIn(f"bash {cfg_dir}/run-test.sh", prompt)

    def test_launch_timeout_leaves_task_running(self):
        real = subprocess.run

        def hang(args, **kwargs):
            if args[0] == "claude":
                raise subprocess.TimeoutExpired(args, kwargs["timeout"])
            return real(args, **kwargs)

        task = self.running(command="true")
        with mock.patch.object(ct.shutil, "which", return_value="claude"), \
                mock.patch.object(ct.subprocess, "run", side_effect=hang), \
                contextlib.redirect_stdout(io.StringIO()):
            ct.launch(task, self.q, CFG)
        self.assertEqual(self.state()[0], "running")

    def test_new_name(self):
        self.check(".cloud-run")

    def test_repo_with_legacy_dir_keeps_it(self):
        ct.git("rm", "-r", "--quiet", ".cloud-run")
        self.sha = self.commit({".cloud-test/blacklist.txt": BLACKLIST})
        self.assertEqual(ct.config_dir(self.sha), ".cloud-test")
        self.check(".cloud-test")


if __name__ == "__main__":
    unittest.main()
