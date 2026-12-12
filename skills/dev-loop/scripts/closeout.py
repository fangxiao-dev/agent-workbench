"""Closeout checks for `status`: Gate preflight summary, final PASS per review track, freeze drift.

都是只读；impl-package 脚本经子进程调用，失败一律静默降级为 None（status 不因此变红）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

TIMEOUT_SECONDS = 120


def _impl_package_cli() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        cli = parent / "plugin-marketplace" / "plugins" / "impl-package" / "scripts" / "impl_package_state.py"
        if cli.is_file():
            return cli
    return None


def _run_json(package: str | Path, *args: str) -> dict | None:
    cli = _impl_package_cli()
    if cli is None:
        return None
    env = {**os.environ, "IMPL_PACKAGE_NO_SITUATION": "1", "PYTHONIOENCODING": "utf-8"}
    try:
        done = subprocess.run(
            [sys.executable, str(cli), "--package", str(Path(package).expanduser().absolute()), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_SECONDS, env=env, check=False,
        )
        # preflight 有缺口时退出码为 1，但 stdout 仍是完整 JSON
        return json.loads(done.stdout.splitlines()[0]) if done.stdout.strip() else None
    except (OSError, ValueError, subprocess.TimeoutExpired, IndexError):
        return None


def preflight_summary(package: str | Path) -> dict | None:
    """`gate preflight` digest for the terminal-review stage: {ok, line, counts}; None when it cannot be computed."""
    report = _run_json(package, "gate", "preflight", "--json")
    if (not isinstance(report, dict) or not isinstance(report.get("ok"), bool)
            or not isinstance(report.get("counts"), dict) or not isinstance(report.get("gaps"), list)):
        return None
    counts = report["counts"]
    if report["ok"]:
        line = "Gate preflight: " + ("Gate 已 pass" if report.get("alreadyPassed") else "无缺口，可以 gate pass")
    else:
        line = (f"Gate preflight: {len(report['gaps'])} 个缺口（"
                + "，".join(f"{name} {count}" for name, count in counts.items())
                + "）；明细：impl_package_state.py gate preflight")
    return {"ok": bool(report["ok"]), "line": line, "counts": counts}


def freeze_alert(package: str | Path) -> dict | None:
    """Action row (important) when runtime files changed after `gate freeze`; None otherwise."""
    if not (Path(package).expanduser() / ".impl-package" / "gate-freeze.json").is_file():
        return None  # 从未冻结：不为此起子进程
    report = _run_json(package, "gate", "freeze", "--check")
    if not isinstance(report, dict) or not report.get("frozen") or not report.get("files"):
        return None
    return {"object": "冻结头之后的运行时改动", "skill": "/impl-package:dev-with-track",
            "command": "impl_package_state.py evidence add/carry-forward --freeze-reason <原因>",
            "reason": report.get("warning") or "冻结后出现运行时提交", "important": True, "kind": "freeze-drift"}


def final_pass_actions(rounds: list[dict]) -> list[dict]:
    """After a terminal-final group is closed with no open findings, every track's LAST verdict must be PASS.

    收敛后才发现某轨最后结论仍是 FAIL（问题已修但没人出 PASS）会逼出额外 closure 轮；提前提示。
    """
    actions = []
    seen: set[str] = set()
    for row in rounds:
        if not isinstance(row, dict) or str(row.get("path")) in seen:
            continue
        seen.add(str(row.get("path")))
        if not isinstance(row, dict) or not (row.get("terminal") or row.get("phase") == "terminal-final"):
            continue
        if row.get("closed") is not True or row.get("open_findings_count"):
            continue
        finals = row.get("final_track_verdicts")
        if not isinstance(finals, dict):
            continue
        bad = {track: verdict for track, verdict in finals.items() if verdict != "PASS"}
        if not bad:
            continue
        listed = "、".join(f"{track}={verdict or '未返回'}" for track, verdict in sorted(bad.items()))
        next_command = row.get("review_next") or f"review_rounds.py status --ledger {row.get('path')} 并按 next 开 closure 轮"
        actions.append({
            "object": str(row.get("path")), "skill": "/impl-package:do-review", "command": str(next_command),
            "reason": (f"【重要】终审各轨须在同一 ReviewRun 内有最终 PASS 报告：{listed}。"
                       "请让原审阅者开 closure 轮，报告带四行头（verdict: PASS / reviewed-head / review-run / review-track）；"
                       "Track A 必须在最终 HEAD。"),
            "important": True, "kind": "final-pass",
        })
    return actions
