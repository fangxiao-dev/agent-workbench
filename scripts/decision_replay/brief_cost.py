"""Offline comparison of controlled handoff texts, no host access."""
from tiktoken import get_encoding

enc = get_encoding("o200k_base")
# Synthetic cases; keep identical fact phrases to detect omissions.
CASES = [
    ("T03 · implement · 修正日期", "wt3@fix/date，仅写 date.ts，禁改合同", "必读 spec.md#日期", "核对跨月边界", "偏离先停报，附改动、验证、未验、残留与清理", "T03@abc｜DONE｜已修日期", "跨月通过，未验浏览器，无残留，已清理"),
    ("F2 · fix · 修复越权", "wt4@fix/access，仅写 access.ts，禁改合同", "必读 spec.md#权限，F2 原意见与裁决见 review.md:8", "跨租户必须拒绝", "偏离先停报，按原编号附改动、验证、未验、残留与清理", "F2@abc｜BLOCKED｜缺授权", "需改合同 → 越界｜spec.md:8，未改未验，无残留，无需清理"),
    ("Q1 · investigate · 核对阻断", "wt1@main，只读", "必读 rules.py:22", "核实异常分支", "证据不足报缺口和影响，附未验、残留与清理", "Q1@abc｜INCOMPLETE｜EVIDENCE_GAP", "加载异常 → 不能初始化｜engine.py:582，未验外部调用，无残留，无需清理"),
    ("J11 · verify · 日历", "wt1@main，只读，禁写业务", "必读 journey.md#S2", "两天各六小时", "前提失效立即报，按结果包回传", "J11-S2@abc｜候选 PASS｜record.md:2、A2.png", ""),
]


def render(row):
    task, scope, source, check, reply, result, detail = row
    prose = (f"请完成任务：{task}。本次工作范围是{scope}。依据如下：{source}。"
             f"验收时请检查{check}。回报要求：{reply}。", f"本次任务的结论是：{result}。" + (f"具体情况如下：{detail}。" if detail else ""))
    compact = (f"任务 {task}\n边界 {scope}\n依据 {source}\n验收 {check}\n回传 {reply}",
               result + ("\n" + detail if detail else ""))
    generated = ("\n".join(f"{key} {value}" for key, value in zip(
        ("任务", "边界", "依据", "验收", "回传"), row[:5], strict=True)),
        "\n".join(filter(None, row[5:])))
    assert compact == generated
    return prose, compact, generated


def missing(row, pair):
    return sum(bool(value) and value not in pair[i >= 5] for i, value in enumerate(row))


if __name__ == "__main__":
    assert missing(CASES[1], (render(CASES[1])[1][0], CASES[1][5])) == 1
    for name, pairs in zip(("free", "template", "generated"), zip(*map(render, CASES)), strict=True):
        counts = [sum(len(enc.encode_ordinary(text)) for text in part) for part in zip(*pairs)]
        lost = sum(missing(row, pair) for row, pair in zip(CASES, pairs, strict=True))
        assert not lost
        print(name, *counts, sum(counts), lost)
