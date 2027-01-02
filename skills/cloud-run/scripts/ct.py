#!/usr/bin/env python3
"""云端测试队列：登记任务、调度到 Claude 云端会话、收结果。只依赖标准库。"""
import argparse
import contextlib
import fnmatch
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

PROMPT = (
    "Run this command exactly once, using the longest timeout available: "
    "bash {dir}/run-test.sh . "
    "Do not edit any file, do not investigate failures, do not retry. "
    "Do not run any other command, read any file or log, or analyze the result. "
    "Then reply with its last output line only."
)
HERE = Path(__file__).resolve().parent
TASK_PREFIX = "claude/ct-task-"
RESULT_PREFIX = "claude/ct-result-"
LOST_GRACE_MIN = 20
# 只限访问网络的 git：本地命令（大仓库建检出目录）本来就可能超过两分钟
NET_COMMANDS = ("ls-remote", "fetch", "push")
NET_TIMEOUT_S = 120
LAUNCH_TIMEOUT_S = 300   # claude --cloud 正常不到一分钟，留时间给人确认信任提示
DEV_PREFIX = "claude/ct-dev-"
DEV_MODEL = "sonnet"
DEV_EFFORT = "medium"
DEV_PROMPT = """这是一个云端开发任务，本轮编号 round 1。先读 {dir}/dev/brief.md，仓库里有 .agents/subagent-brief.md 和 {dir}/README.md 也一起读；与通用简报冲突时以这里为准。
1. 开工前写 {dir}/dev/plan.md：你对问题的理解、打算改哪些文件、怎么验收，末尾写 echo $CLAUDE_CODE_REMOTE_SESSION_ID effort=$CLAUDE_EFFORT 的输出。提交并推送，然后直接继续，不用等确认。
2. 按任务书开发，检查只跑任务书点名的。
3. 只推送到 {branch}（git push origin HEAD:{branch}），不开 PR。提交信息末尾带 [skip ci]。
4. 结束时写 {dir}/dev/report.md，首行是 round 1 done、round 1 partial 或 round 1 blocked，接着写做完了什么、还剩什么、跑过的检查和结果。提交并推送。"""
BASH_TIMEOUT_MS = "3600000"
MODEL = "haiku"  # 云端只做机械执行，固定用 haiku，不开放参数


def git(*args, cwd=None, check=True):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    limit = NET_TIMEOUT_S if args[0] in NET_COMMANDS else None
    p = subprocess.Popen(["git", *args], cwd=cwd, env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", start_new_session=True)
    try:
        out, err = p.communicate(timeout=limit)
    except BaseException as e:   # 超时或 Ctrl+C
        kill_tree(p)
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.communicate(timeout=10)
        if isinstance(e, subprocess.TimeoutExpired):
            raise RuntimeError(f"git {' '.join(args)} 超过 {limit} 秒没有结束") from None
        raise
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败:\n{err.strip()}")
    return out.strip()


def kill_tree(p):
    """连子进程一起结束：只杀 git 的话，git-remote-https 还握着输出管道，会一直等下去。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGKILL)


def repo_root():
    return Path(git("rev-parse", "--show-toplevel"))


def config_dir(sha):
    """仓库配置目录。已经在用旧名的仓库沿用，它自己的脚本认这个路径。"""
    has = lambda d: git("rev-parse", "--verify", "--quiet", f"{sha}:{d}", check=False)
    return ".cloud-test" if has(".cloud-test") and not has(".cloud-run") else ".cloud-run"


def queue_dir():
    """按仓库区分；同一仓库的多个 worktree 共用一个队列。"""
    common = Path(git("rev-parse", "--git-common-dir")).resolve()
    key = hashlib.sha1(str(common).encode()).hexdigest()[:8]
    base = Path(os.environ.get("CT_HOME", Path.home() / ".cloud-test"))
    q = base / f"{common.parent.name}-{key}"
    for d in ("pending", "running", "done", "logs"):
        (q / d).mkdir(parents=True, exist_ok=True)
    return q


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def move(task, src, dst, q):
    save(q / dst / f"{task['id']}.json", task)
    (q / src / f"{task['id']}.json").unlink(missing_ok=True)


def find(q, task_id):
    for state in ("done", "running", "pending"):
        p = q / state / f"{task_id}.json"
        if p.exists():
            return state, load(p)
    sys.exit(f"找不到任务 {task_id}")


# ---------- 登记 ----------

def blacklisted(command, rules):
    """命令里写出的测试路径命中黑名单时返回 (路径, 原因)。整包命令和过滤词认不出来，靠调用者对照。"""
    tokens = [t.removeprefix("./") for t in re.findall(r"[^\s'\"=;&|()<>]+", command)]
    for line in rules.splitlines():
        pattern, _, reason = (x.strip() for x in line.partition("#"))
        if not pattern:
            continue
        for t in tokens:
            if (fnmatch.fnmatchcase(t, pattern)
                    or fnmatch.fnmatchcase(t, pattern.replace("**/", ""))
                    or ("/" in t and pattern.endswith("/" + t))):  # pnpm --filter 下的包内相对路径
                return t, reason
    return None


def cmd_add(a):
    q = queue_dir()
    if git("status", "--porcelain") and not a.allow_dirty:
        sys.exit("工作区有未提交的改动。请先提交；确认只测已提交内容可加 --allow-dirty。")
    sha = git("rev-parse", "--verify", f"{a.ref}^{{commit}}")
    command = Path(a.cmd_file).read_text(encoding="utf-8-sig") if a.cmd_file else a.cmd
    hit = blacklisted(command, git("show", f"{sha}:{config_dir(sha)}/blacklist.txt", check=False))
    if hit:
        sys.exit(f"{hit[0]} 在云端黑名单里，请在本机跑。原因：{hit[1] or '未写'}")
    if not 1 <= a.timeout <= 55:
        sys.exit("--timeout 取 1 到 55 分钟；更长的测试请拆分。")
    task = {
        "id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2),
        "name": a.name, "sha": sha, "command": command, "timeout_min": a.timeout,
        "session_id": a.session or os.environ.get("CT_SESSION_ID", ""),
    }
    save(q / "pending" / f"{task['id']}.json", task)
    print(task["id"])


def cmd_add_dev(a):
    q = queue_dir()
    sha = git("rev-parse", "--verify", f"{a.ref}^{{commit}}")
    task = {
        "id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2),
        "kind": "dev", "name": a.name, "sha": sha, "round": 1,
        "brief": Path(a.brief).read_text(encoding="utf-8-sig"),
        "checkpoint_min": a.checkpoint, "timeout_min": 60,
    }
    save(q / "pending" / f"{task['id']}.json", task)
    print(task["id"])


def prepare_dev(task, wt, data, cfg_dir):
    """开发任务的任务书和会话设置，只进任务分支。"""
    branch = DEV_PREFIX + task["id"]
    d = wt / cfg_dir / "dev"
    d.mkdir(parents=True, exist_ok=True)
    (d / "brief.md").write_text(task["brief"], encoding="utf-8")
    name, email = git("config", "user.name"), git("config", "user.email")
    data["model"], data["effortLevel"] = DEV_MODEL, DEV_EFFORT
    data["attribution"] = {"commit": "", "pr": ""}
    data["env"].update(CLAUDE_CODE_EFFORT_LEVEL=DEV_EFFORT, CT_DEV_BRANCH=branch, CT_DEV_CHECKPOINT_MIN=str(task["checkpoint_min"]),
                       GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email,
                       GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)
    hook = {"type": "command", "command": f'python3 "$CLAUDE_PROJECT_DIR/{cfg_dir}/dev_hook.py"'}
    hooks = data.setdefault("hooks", {})
    for event, matcher in (("UserPromptSubmit", None), ("PreToolUse", "Bash"), ("PostToolUse", "*")):
        entry = {"hooks": [hook]} if matcher is None else {"matcher": matcher, "hooks": [hook]}
        hooks.setdefault(event, []).append(entry)
    return DEV_PROMPT.replace("{branch}", branch).replace("{dir}", cfg_dir)


# ---------- 调度 ----------

def hold_lock(path):
    """独占锁随进程退出自动释放，关终端不会留下死锁。拿不到返回 None。"""
    f = open(path, "a")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f

def launch(task, q, cfg):
    root = repo_root()
    wt = q / "launch"   # 固定目录：信任提示只需确认一次
    if not (wt / ".git").exists():
        git("worktree", "prune", cwd=root)
        git("worktree", "add", "--detach", str(wt), task["sha"], cwd=root)
    branch = TASK_PREFIX + task["id"]
    git("checkout", "--force", "-B", branch, task["sha"], cwd=wt)
    cfg_dir = config_dir(task["sha"])
    d = wt / cfg_dir
    d.mkdir(exist_ok=True)
    dev = task.get("kind") == "dev"
    # 云端只看得到任务分支里的内容：执行脚本随任务带过去，仓库不用各存一份
    script = "dev_hook.py" if dev else "run-test.sh"
    (d / script).write_bytes((HERE / script).read_bytes().replace(b"\r\n", b"\n"))
    if not dev:
        body = task["command"].replace("\r\n", "\n").rstrip() + "\n"
        (d / "cmd.sh").write_bytes(("set -eo pipefail\n" + body).encode("utf-8"))
        (d / "task.env").write_bytes(
            f"CT_ID={task['id']}\nCT_SHA={task['sha']}\n"
            f"CT_TIMEOUT_MIN={task['timeout_min']}\n".encode())
    # 云端单条命令默认限时 2 分钟、最多 10 分钟；放宽值只进任务分支，不用去环境页面配
    settings = wt / ".claude" / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8-sig")) if settings.exists() else {}
    data["model"] = MODEL
    data.setdefault("env", {}).update(
        BASH_DEFAULT_TIMEOUT_MS=BASH_TIMEOUT_MS, BASH_MAX_TIMEOUT_MS=BASH_TIMEOUT_MS)
    prompt, model = (prepare_dev(task, wt, data, cfg_dir), DEV_MODEL) if dev else (PROMPT.format(dir=cfg_dir), MODEL)
    settings.parent.mkdir(exist_ok=True)
    save(settings, data)
    git("add", "--force", cfg_dir, ".claude/settings.json", cwd=wt)
    git("commit", "--no-verify", "-m", f"cloud-run {task['id']} [skip ci]", cwd=wt)
    git("push", "--no-verify", "origin", f"{branch}:{branch}", cwd=wt)

    exe = shutil.which(cfg.claude)
    if not exe:
        raise RuntimeError(f"找不到命令 {cfg.claude}")
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    print(f"\n>>> 启动 {task['id']} ({task['name']})", flush=True)
    # 不能捕获或重定向输出：claude --cloud 要求真实终端
    try:
        rc = subprocess.run([exe, "--cloud", prompt, "--model", model],
                            cwd=wt, env=env, timeout=LAUNCH_TIMEOUT_S).returncode
    except subprocess.TimeoutExpired:
        # 会话可能已经建好：任务留在 running 等结果，没建成的最后记 lost
        print(f"警告: claude --cloud 超过 {LAUNCH_TIMEOUT_S} 秒没有结束，已结束它；"
              "看上面的输出确认会话是否建好", flush=True)
        return
    if rc != 0:
        raise RuntimeError(f"claude --cloud 退出码 {rc}")


def finish(task, q, status, cfg, **extra):
    task.update(status=status, finished_at=time.time(), **extra)
    move(task, "running", "done", q)
    print(f"[{status}] {task['id']} {task['name']}", flush=True)
    if status in ("fail", "timeout", "killed") and cfg.resume_on_fail and task.get("session_id"):
        resume(task, q, cfg)


def resume(task, q, cfg):
    msg = (f"云端测试 {task['name']} 结果为 {task['status']}（提交 {task['sha'][:8]}）。"
           f"日志在 {q / 'logs' / (task['id'] + '.log')}，请只看末尾部分并处理。")
    exe = shutil.which(cfg.claude)
    rules = ["git add:*", "git commit:*", f"python {Path(__file__).as_posix()}:*"]
    allowed = [f"{tool}({r})" for tool in ("Bash", "PowerShell") for r in rules]
    env = dict(os.environ, CT_SESSION_ID=task["session_id"])
    env.pop("ANTHROPIC_API_KEY", None)
    subprocess.run([exe, "-p", msg, "--resume", task["session_id"],
                    "--permission-mode", "acceptEdits", "--allowedTools", *allowed],
                   cwd=repo_root(), env=env)


def collect_dev(t, q, cfg, tip):
    ref = f"refs/remotes/origin/{DEV_PREFIX}{t['id']}"
    git("fetch", "--quiet", "origin", f"+refs/heads/{DEV_PREFIX}{t['id']}:{ref}")
    cfg_dir = config_dir(t["sha"])
    plan = git("show", f"{ref}:{cfg_dir}/dev/plan.md", check=False)
    report = git("show", f"{ref}:{cfg_dir}/dev/report.md", check=False)
    found = re.search(r"\b(?:cse|session)_\w+", plan)
    if found:
        t["cloud_session"] = found.group()
    log = q / "logs" / f"{t['id']}.log"
    first = report.split("\n", 1)[0].split()
    if first[:2] == ["round", str(t["round"])]:
        log.write_text(f"{report}\n\n---- plan ----\n{plan}\n", encoding="utf-8")
        finish(t, q, first[2] if len(first) > 2 else "done", cfg)
        return
    if plan and not t.get("planned"):
        t["planned"] = True
        log.write_text(plan, encoding="utf-8")
        print(f"[plan] {t['id']} {t['name']}: {log}", flush=True)
    t["tip"] = tip
    save(q / "running" / f"{t['id']}.json", t)


def collect(q, cfg):
    tasks = [load(p) for p in sorted((q / "running").glob("*.json"))]
    if not tasks:
        return
    heads = git("ls-remote", "--heads", "origin",
                f"refs/heads/{RESULT_PREFIX}*", f"refs/heads/{DEV_PREFIX}*")
    tips = {line.split("refs/heads/")[1]: line.split()[0] for line in heads.splitlines()}
    for t in tasks:
        dev = t.get("kind") == "dev"
        branch = (DEV_PREFIX if dev else RESULT_PREFIX) + t["id"]
        if dev and branch in tips and tips[branch] != t.get("tip"):
            collect_dev(t, q, cfg, tips[branch])
        elif not dev and branch in tips:
            ref = f"refs/remotes/origin/{branch}"
            git("fetch", "--quiet", "origin", f"+refs/heads/{branch}:{ref}")
            # 分支内容坏了重试也不会变，记 error 收掉；上面的 fetch 失败仍留到下一轮
            try:
                res = json.loads(git("show", f"{ref}:result.json"))
                if not (isinstance(res, dict) and isinstance(res.get("status"), str)):
                    raise ValueError("result.json 缺少字符串字段 status")
                log = git("show", f"{ref}:log.txt")
            except (RuntimeError, ValueError) as e:
                finish(t, q, "error", cfg, error=str(e))
                continue
            (q / "logs" / f"{t['id']}.log").write_text(log, encoding="utf-8")
            status = res["status"] if res.get("sha") == t["sha"] else "error"
            finish(t, q, status, cfg, exit_code=res.get("exit_code"),
                   duration_s=res.get("duration_s"), model=res.get("model"))
        elif time.time() - t["started_at"] > (t["timeout_min"] + LOST_GRACE_MIN) * 60:
            finish(t, q, "lost", cfg)


def cmd_dispatch(cfg):
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("dispatch 必须在真实终端里运行（PowerShell 或 Windows Terminal）。")
    q = queue_dir()
    lock = hold_lock(q / "dispatch.lock")
    if not lock:
        sys.exit("已有调度进程在运行，登记的任务会由它接走。")
    print(f"队列目录: {q}\n按 Ctrl+C 退出；运行中的任务下次启动时继续跟踪。", flush=True)
    try:
        while True:
            try:
                try:
                    collect(q, cfg)
                except Exception as e:   # 结果下一轮再收，排队的任务照常开
                    print(f"警告: {e}", flush=True)
                pending = sorted((q / "pending").glob("*.json"))
                if pending:
                    task = load(pending[0])
                    task["started_at"] = time.time()
                    move(task, "pending", "running", q)
                    try:
                        launch(task, q, cfg)
                    except Exception as e:
                        finish(task, q, "launch_failed", cfg, error=str(e))
                        print(e, flush=True)
                    continue
                if cfg.drain and not any((q / "running").glob("*.json")):
                    return
            except Exception as e:   # 网络抖动等，下一轮再试
                print(f"警告: {e}", flush=True)
            time.sleep(cfg.interval)
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        lock.close()


# ---------- 查看 ----------

def describe(state, t, q):
    status = t.get("status", state)
    line = f"{t['id']}  {status:<13} {t['sha'][:8]}  {t['name']}"
    if t.get("exit_code") is not None:
        line += f"  exit={t['exit_code']} {t['duration_s']}s  model={t.get('model') or '未知'}"
    log = q / "logs" / f"{t['id']}.log"
    return line + (f"\n    log: {log}" if log.exists() else "")


def cmd_status(a):
    q = queue_dir()
    rows = []
    for state in ("pending", "running", "done"):
        rows += [(state, load(p)) for p in (q / state).glob("*.json")]
    for state, t in sorted(rows, key=lambda r: r[1]["id"])[-a.last:]:
        print(describe(state, t, q))


def cmd_wait(a):
    q = queue_dir()
    end = time.time() + a.max_min * 60
    while True:
        state, t = find(q, a.id)
        if state == "done" or time.time() >= end:
            print(describe(state, t, q))
            sys.exit(0 if t.get("status") in ("pass", "done") else 2 if state != "done" else 1)
        time.sleep(10)


def cmd_say(a):
    """给做完一轮的开发会话续派；需要 claude.ai 登录。"""
    q = queue_dir()
    state, t = find(q, a.id)
    if state != "done" or not t.get("cloud_session"):
        sys.exit("只能续派已经交过一轮、且记下了会话 ID 的开发任务。")
    t["round"] += 1
    text = Path(a.message_file).read_text(encoding="utf-8-sig")
    message = (f"本轮编号 round {t['round']}。{text}\n"
               f"规则同第一轮；report.md 首行改用 round {t['round']}。")
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    rc = subprocess.run([shutil.which("claude"), "-p", "--cloud", t["cloud_session"]],
                        input=message, text=True, encoding="utf-8", env=env).returncode
    if rc != 0:
        sys.exit(f"发送失败，claude 退出码 {rc}")
    for key in ("status", "finished_at"):
        t.pop(key, None)
    t["started_at"] = time.time()
    move(t, "done", "running", q)
    print(f"已续派 round {t['round']}，用 dispatch --drain 收结果。")


def cmd_clean(a):
    """删除已完成任务留下的远程分支和本地分支。"""
    q = queue_dir()
    remote = git("ls-remote", "--heads", "origin", "refs/heads/claude/ct-*")
    existing = {line.split("refs/heads/")[1] for line in remote.splitlines()}
    lock = hold_lock(q / "dispatch.lock")   # 调度在跑时不能动它的检出目录
    if lock and (q / "launch" / ".git").exists():
        git("checkout", "--force", "--detach", cwd=q / "launch")
    for p in (q / "done").glob("*.json"):
        tid = load(p)["id"]
        for branch in (TASK_PREFIX + tid, RESULT_PREFIX + tid):
            if branch in existing:
                git("push", "--no-verify", "origin", "--delete", branch)
                print("删除", branch)
        git("branch", "-D", TASK_PREFIX + tid, check=False)


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="action", required=True)

    p = sub.add_parser("add", help="登记一个测试任务")
    p.add_argument("--name", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--cmd")
    g.add_argument("--cmd-file")
    p.add_argument("--ref", default="HEAD")
    p.add_argument("--timeout", type=int, default=30, help="分钟，1-55")
    p.add_argument("--session", default="", help="失败时要唤起的会话 ID")
    p.add_argument("--allow-dirty", action="store_true")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("add-dev", help="登记一个开发任务")
    p.add_argument("--name", required=True)
    p.add_argument("--brief", required=True, help="任务书文件")
    p.add_argument("--ref", default="HEAD")
    p.add_argument("--checkpoint", type=float, default=25, help="检查点（分钟）")
    p.set_defaults(fn=cmd_add_dev)

    p = sub.add_parser("say", help="给开发会话续派（需在终端里运行）")
    p.add_argument("id")
    p.add_argument("--message-file", required=True)
    p.set_defaults(fn=cmd_say)

    p = sub.add_parser("dispatch", help="常驻调度（需在终端里运行）")
    p.add_argument("--interval", type=int, default=30)
    p.add_argument("--claude", default=os.environ.get("CT_CLAUDE", "claude"))
    p.add_argument("--resume-on-fail", action="store_true")
    p.add_argument("--drain", action="store_true", help="队列清空后退出")
    p.set_defaults(fn=cmd_dispatch)

    p = sub.add_parser("status")
    p.add_argument("--last", type=int, default=20)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("wait", help="阻塞等待结果，期间不消耗模型额度")
    p.add_argument("id")
    p.add_argument("--max-min", type=float, default=9)
    p.set_defaults(fn=cmd_wait)

    sub.add_parser("clean").set_defaults(fn=cmd_clean)

    a = ap.parse_args()
    try:
        a.fn(a)
    except RuntimeError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
