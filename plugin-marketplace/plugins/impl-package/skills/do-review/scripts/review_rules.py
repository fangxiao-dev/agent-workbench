"""Declarative review workflow rules and presentation metadata."""

PLAN_WARN_ROUND = 3
CODE_ROUND_CAP = 5
GROUP_CHAIN_WARN = 3
REOPEN_ROOT_CUT = 2
PHASES = ("plan", "initial", "topic", "finding-closure", "terminal-final")
FULL_SCOPE_PHASES = ("plan", "initial", "topic", "terminal-final")
SOURCES = ("plan-gap", "impl-drift")
CLASSES = ("design", "control")
SEVERITIES = ("P0", "P1", "P2")
FINDING_STATES = ("open", "fixed", "verified", "downgraded")
VERDICTS = ("PASS", "FAIL", "UNCERTAIN", "INCOMPLETE")

TRACK_DEFAULTS = {
    "plan": ("Track C",),
    "initial": ("Track A", "Track C"),
    "initial-with-safety": ("Track A", "Track C", "Safety"),
    "topic": ("Track A",),
    "terminal-final": ("Track A", "Track C"),
    "finding-closure": ("Closure",),
}
# Tracks a phase may add on the parent's judgment; offered as alternatives, never in `next`.
TRACK_OPTIONAL = {"terminal-final": ("Safety", "Track B"), "topic": ("Track C", "Safety")}

STATE_TABLE = (
    {
        "row": 1, "name": "no-group", "label": "无组", "condition": "_no_group",
        "condition_text": "没有审阅轮次", "reason": "no review group yet", "prepare": None,
        "next_template": ({"pattern": "open --phase {full_phase} {rerun_tracks}"},),
        "alternatives_template": (
            {"pattern": "open --phase {full_phase} {variant_tracks}", "each": "full_variants"},
            {"pattern": 'open --phase plan --track "Track C"'},
        ),
        "edges": (
            {"target": "round-open", "label": "open（普通或终审 A/C；专题 A；或 plan）", "channel": "cross",
             "main": True, "target_phases": ("initial", "topic", "plan"), "main_target_phases": ("initial", "topic",)},
        ),
        "column": "main", "board_status": "未开始", "nodes": (), "detail": None,
    },
    {
        "row": 2, "name": "round-open", "label": "轮次进行中", "condition": "_round_is_open",
        "condition_text": "存在未关闭轮", "reason": "round still open; record every track", "prepare": None,
        "next_template": ({"pattern": "record --report <报告>"},), "alternatives_template": (),
        "edges": (
            {"target": "round-open", "label": "record（还有轨未回）", "channel": "loop"},
            {"target": "needs-triage", "label": "最后一轨 record，非 PASS", "channel": "cross", "main": True,
             "source_phases": FULL_SCOPE_PHASES, "main_source_phases": ("initial", "topic", "terminal-final")},
            {"target": "needs-verify", "label": "closure 轮关闭", "main": True,
             "source_phases": ("finding-closure",), "main_source_phases": ("finding-closure",)},
            {"target": "complete", "label": "普通或终审全范围轮 PASS，无未决 finding", "channel": "outer-right",
             "source_phases": ("initial", "terminal-final")},
            {"target": "fixing", "label": "record（接替组仍有未决 finding）", "channel": "inner-right",
             "source_phases": ("initial", "topic", "terminal-final")},
            {"target": "converged", "label": "最后一轨 record（专题完成，或接替完成组且未提出 design finding）",
             "channel": "outer-right", "source_phases": ("initial", "topic", "terminal-final", "finding-closure")},
            {"target": "plan-pass", "label": "plan 轮 PASS", "source_phases": ("plan",)},
        ),
        "column": "main", "board_status": "审阅中",
        "nodes": (
            {"name": "ro-initial", "label": "初审中", "column": "main", "phases": ("initial", "topic", "terminal-final")},
            {"name": "ro-closure", "label": "复审中", "column": "main", "phases": ("finding-closure",)},
            {"name": "ro-plan", "label": "方案审阅中", "column": "plan", "phases": ("plan",)},
        ),
        "detail": "missing",
    },
    {
        "row": 3, "name": "needs-triage", "label": "待分诊", "condition": "_needs_triage",
        "condition_text": "有未分诊的非 PASS 全范围轮，或导出链上有阻塞轮", "reason": "triage", "prepare": "triage",
        "next_template": (
            {"pattern": "triage add --group {blocked_group} --round {round} --candidate {candidate} --severity <P0|P1|P2> --class <design|control>",
             "when": "_export_gate_candidate", "when_text": "导出链阻塞且有候选"},
            {"pattern": "triage add --group {blocked_group} --round {round} --summary <summary> --severity <P?> --class <design|control>",
             "when": "_export_gate_manual", "when_text": "导出链阻塞且无候选"},
            {"pattern": "triage add --group {tail} --round {round} --candidate {candidate} --severity <P0|P1|P2> --class <design|control>",
             "when": "_pending", "when_text": "本组有候选"},
            {"pattern": "triage add --group {tail} --round {round} --summary <summary> --severity <P?> --class <design|control>",
             "when": "_manual", "when_text": "本组无待登记候选"},
        ),
        "alternatives_template": (
            {"pattern": "triage done --group {blocked_group} --round {round} --reason <原因>",
             "when": "_export_gate_blocked", "when_text": "导出链阻塞"},
            {"pattern": "triage done --group {tail} --round {round} --reason <原因>",
             "when": "_normal_triage", "when_text": "非导出链阻塞时，本组候选不成立"},
            {"pattern": "open --group {tail} --phase {phase} {rerun_tracks}",
             "when": "_normal_triage", "when_text": "非导出链阻塞且证据不足时同 phase 重跑"},
            {"pattern": "open --group {tail} --phase {phase} {variant_tracks}", "each": "track_variants",
             "when": "_normal_triage", "when_text": "同上且该阶段声明了可选附加轨（终审：Safety / Track B；专题：Track C / Safety）"},
        ),
        "edges": (
            {"target": "fixing", "label": "triage add（impl-drift）", "main": True},
            {"target": "plan-fixing", "label": "triage add（plan-gap）", "channel": "cross"},
            {"target": "complete", "label": "triage done（候选不成立，普通审阅）", "channel": "left-gap"},
            {"target": "converged", "label": "triage done（候选不成立，专题审阅）", "channel": "outer-right"},
            {"target": "round-open", "label": "证据不足，同 phase 重跑", "channel": "return-left",
             "target_phases": FULL_SCOPE_PHASES},
        ),
        "column": "main", "board_status": "修复中", "nodes": (), "detail": "triage",
    },
    {
        "row": 4, "name": "needs-verify", "label": "待核实", "condition": "_needs_verify",
        "condition_text": "fixed 的 impl-drift finding 有后续已关闭轮", "reason": "verify", "prepare": "verify",
        "next_template": (
            {"pattern": "triage verify --id {finding}", "when": "_covered_pass", "when_text": "结论 PASS"},
            {"pattern": "triage reopen --id {finding}", "when": "_no_cut", "when_text": "结论 FAIL/UNCERTAIN"},
            {"pattern": "triage reopen --id {finding} --root-cut <shrink|keep> --root-cut-reason <说明或合同依据>",
             "when": "_with_cut", "when_text": "第二次 reopen"},
            {"pattern": None, "when": "_uncovered", "when_text": "缺逐条结论"},
        ),
        "alternatives_template": (
            {"pattern": "triage verify --id {finding}", "when": "_uncovered"},
            {"pattern": "triage reopen --id {finding}", "when": "_uncovered"},
            {"pattern": 'open --phase finding-closure --track "Closure"', "when": "_uncovered"},
        ),
        "edges": (
            {"target": "complete", "label": "verify（该条 PASS，且无其他未决）", "main": True},
            {"target": "converged", "label": "verify（专题或接替组最后一条，且无其他未决）", "channel": "outer-right"},
            {"target": "fixing", "label": "reopen（该条 FAIL/UNCERTAIN）", "channel": "return"},
            {"target": "capped", "label": "reopen / verify 后已达 5 个代码轮", "channel": "cross"},
        ),
        "column": "main", "board_status": "修复中", "nodes": (), "detail": None,
    },
    {
        "row": 5, "name": "plan-fixing", "label": "方案修订中", "condition": "_has_open_plan_gap",
        "condition_text": "存在 open 的 plan-gap", "reason": "a plan gap is still open", "prepare": "open-plan-gap",
        "next_template": ({"pattern": "triage fixed --id {finding} --commit <修复提交>"},),
        "alternatives_template": ({"pattern": "triage downgrade --id {finding} --reason <原因>",
                                   "when": "_plan_gap_can_downgrade"},),
        "edges": ({"target": "plan-recheck", "label": "triage fixed --commit"},
                  {"target": "plan-pass", "label": "triage downgrade（plan-gap 全部降级）",
                   "channel": "return-left"}),
        "column": "plan", "board_status": "修复中", "nodes": (), "detail": None,
    },
    {
        "row": 6, "name": "plan-recheck", "label": "待方案复审", "condition": "_needs_plan_recheck",
        "condition_text": "plan-gap 已 fixed，或 plan 尚未通过且没有代码轮（该组 plan-gap 全部 downgraded 视同通过，不进本行）",
        "reason": "the plan must pass before code", "prepare": None,
        "next_template": ({"pattern": 'open --group {tail} --phase plan --track "Track C"'},),
        "alternatives_template": (),
        "edges": ({"target": "round-open", "label": "open --phase plan", "channel": "return-left",
                   "target_phases": ("plan",)},),
        "column": "plan", "board_status": "修复中", "nodes": (), "detail": None,
    },
    {
        "row": 7, "name": "capped", "label": "封顶", "condition": "_is_capped",
        "condition_text": "code-closed 且代码轮达到 5 轮、仍未完成", "reason": "code round cap reached",
        "prepare": None,
        "next_template": ({"pattern": "open --group {fresh_group} --phase {full_phase} {rerun_tracks} --succeeds {tail}"},),
        "alternatives_template": (
            {"pattern": "open --group {fresh_group} --phase {full_phase} {variant_tracks} --succeeds {tail}",
             "each": "full_variants"},
        ),
        "edges": ({"target": "round-open", "label": "open --succeeds（新组，未决 finding 迁入）",
                   "channel": "return-right", "target_phases": ("initial", "topic",), "badge": "封顶接替"},),
        "column": "cap", "board_status": "修复中", "nodes": (), "detail": None,
    },
    {
        "row": 8, "name": "fixing", "label": "修复中", "condition": "_has_open_finding",
        "condition_text": "存在 open finding", "reason": "an accepted finding is open", "prepare": "open-finding",
        "next_template": ({"pattern": "triage fixed --id {finding} --commit <修复提交>"},),
        "alternatives_template": (
            {"pattern": "triage fixed --id {finding} --commit <修复提交> --self-verified", "when": "_control",
             "when_text": "仅 control finding"},
            {"pattern": "triage downgrade --id {finding} --reason <原因>"},
            {"pattern": "triage add --summary <summary> --severity <P?>"},
        ),
        "edges": (
            {"target": "needs-closure", "label": "triage fixed --commit", "main": True},
            {"target": "complete", "label": "fixed --self-verified / downgrade（普通审阅最后一条）", "channel": "left-gap"},
            {"target": "converged", "label": "fixed --self-verified / downgrade（专题审阅最后一条）", "channel": "outer-right"},
        ),
        "column": "main", "board_status": "修复中", "nodes": (), "detail": None,
    },
    {
        "row": 9, "name": "needs-closure", "label": "待复审", "condition": "_has_fixed_finding",
        "condition_text": "存在 fixed finding，且没有后续已关闭轮", "reason": "verify the fixed finding in a closure round",
        "prepare": "fixed-finding",
        "next_template": ({"pattern": 'open --phase finding-closure --track "Closure"'},),
        "alternatives_template": (),
        "edges": ({"target": "round-open", "label": "open --phase finding-closure", "main": True,
                   "target_phases": ("finding-closure",), "main_target_phases": ("finding-closure",)},),
        "column": "main", "board_status": "修复中", "nodes": (), "detail": None,
    },
    {
        "row": 10, "name": "plan-pass", "label": "方案通过", "condition": "_plan_passed",
        "condition_text": "plan 已通过（或该组至少一条 plan-gap 且全部 downgraded）且尚无代码轮", "reason": "the plan passed; review the code", "prepare": None,
        "next_template": ({"pattern": "open --phase {full_phase} {rerun_tracks}"},),
        "alternatives_template": ({"pattern": "open --phase {full_phase} {variant_tracks}", "each": "full_variants"},),
        "edges": ({"target": "round-open", "label": "open（initial）", "channel": "cross",
                   "target_phases": ("initial", "topic",)},),
        "column": "plan", "board_status": "未开始", "nodes": (), "detail": None,
    },
    {
        "row": 11, "name": "complete", "label": "组完成", "condition": "_is_not_converged",
        "condition_text": "组已完成，或前述优先局面均不成立且尚未收敛", "reason": "complete", "prepare": None,
        "next_template": ({"pattern": "open --group {fresh_group} --phase {full_phase} {rerun_tracks} --succeeds {tail}"},),
        "alternatives_template": (
            {"pattern": "open --group {fresh_group} --phase {full_phase} {variant_tracks} --succeeds {tail}",
             "each": "full_variants"},
        ),
        "edges": ({"target": "round-open", "label": "open --succeeds（新组全范围确认）", "channel": "return-right",
                   "main": True, "target_phases": ("initial", "terminal-final"), "main_target_phases": ("initial",),
                   "badge": "新组确认"},),
        "column": "main", "board_status": "审阅中", "nodes": (), "detail": None,
    },
    {
        "row": 12, "name": "converged", "label": "已收敛", "condition": "_is_converged_unexported",
        "condition_text": "已收敛、导出门槛通过且尚未导出", "reason": "converged; export review evidence", "prepare": None,
        "next_template": ({"pattern": "export --apply"},),
        "alternatives_template": ({"pattern": "export"},),
        "edges": ({"target": "exported", "label": "export --apply（链上 FAIL 轮都有分诊记录）", "main": True},),
        "column": "main", "board_status": "待关闭", "nodes": (), "detail": None,
    },
    {
        "row": 13, "name": "exported", "label": "已导出", "condition": "_is_exported",
        "condition_text": "审阅证据已导出", "reason": "review evidence already exported", "prepare": None,
        "next_template": ({"pattern": None},), "alternatives_template": (), "edges": (),
        "column": "main", "board_status": "待关闭", "nodes": (), "detail": None,
    },
)
