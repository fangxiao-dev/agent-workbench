---
name: kickoff
description: "用户输入 /kickoff 或说“按老流程启动一个新需求”时，先复述等 Owner 确认，再编排需求探索、设计与计划审查至可开工。"
---

# Kickoff

主控把需求推进到可开工。`python <skill-dir>/scripts/kickoff.py` 按 `pipeline.json` 校验输入与阶段门禁，维护角色和轮次。`<skill-dir>` 取本文件所在目录。
按 `advance`、`status` 输出调用阶段 Skill，执行硬原则。可选工具按场景用，插件缺失走声明的 `fallback`，不卡门禁。
「下一步」由 `next_command` 推导。主控先核实工作完成、授权和占位参数，再执行建议命令。阶段 Skill 负责产物关系与内容，`advance --artifact <path>` 只查路径存在并登记。

## 启动与恢复

1. 新需求用 `init --slug <slug> --research <path|none> --prototype <path|none>`。
   调研可重复传 `--research`，目标与文档用 `--goal`、`--docs`，探索和计划默认开启，可分别设 `--discover off`、`--plan off`。
2. 向 Owner 复述目标、输入、开关与代理分工，区分已有答案和待确认项。等明确同意才执行 `confirm`，这是唯一必停点。
3. 暂存用 `--state output/kickoff/<slug>.json`。
   进 align 前用 `bind-pkg --state <path> --pkg <dir>` 迁入 `<dir>/kickoff-state.json`。
   已有包可用 `init --pkg <dir>` 代替 `--slug`，绑定后用 `--pkg <dir>` 定位。

恢复先用 `status` 核对阶段、确认、绑定包、审阅者与分诊轮次。重读当前阶段及动作相关的 Decision / Spec / Plan、后续更正与 Owner 授权原文。
即使状态未变，撤权或改向也要停止旧动作。证据不全只暂停受影响动作，笔记不能授权。仅实际获准豁免审阅门禁时用 `advance --override "理由"`。

## 主链

- `discover` 用 `req-discover` 查材料、原型与未知项，交出冲突和缺口依据。此阶段不建包、不写合同。关闭时确认并绑定包后直接进 align。
- `align` 用 `/impl-package:req-align` 先做 `/impl-package:decision` 再做 `/impl-package:spec`，确定方向与行为合同。
  两份定稿后同轮送审，`register` 登记并续用同一 `reviewer`，遇替换警告先核实身份。
- `plan` 用 `/impl-package:impl-planning` 拆实施顺序与验证，
  `package check-spec` 清零后按 `/impl-package:plan-review` 登记至少一名独立 `plan-reviewer`。
  多轨可并行追加，用 `--label` 区分，复审沿用。
- 两阶段审阅者独立只读，挑全漏洞。主控每轮先分诊再改。
  按当前阶段 `round --stage align|plan` 如实填往下钻 `--added`、根部裁剪加人工兜底 `--cut`、交 Owner `--owner`、驳回 `--rejected`。
  历史补录才加 `--backfill`。
- 方向与合同决定当场写进 Decision / Spec，标明替代关系。分诊理由进 `round --summary`。记录结论、理由、否决原因、授权出处、必要证据与未决项，复用既有记录。
- 同阶段连续两轮新增分支就停下回看原型，判断能否从根部裁剪。第 4 轮起确认确在收尾。
  计划回改上游合同加 `--touched-upstream`，重跑确定性校验与受影响合同复验。
- 每个启用的审阅阶段至少一轮，默认 `open`，修订后聚焦复验清零才记 `--verdict clean`。按 `advance` 列出的缺口逐项补齐。关闭 plan 时 align 收敛后直接进 ready。
- 确认后仅业务取舍、范围扩大、外部写入（push、PR、Staging/生产）需停下找 Owner。
  到 `ready` 用人话汇报范围、关键决定与 Owner 拍板项、计划顺序、待决建议和能否开工。实施与收口交 `dev-loop`。

改 `pipeline.json` 后用同一脚本 `diagram --sync-md <skill-dir>/SKILL.md` 同步下图，加 `--check` 只校验。

<!-- BEGIN:PIPELINE_DIAGRAM -->
```mermaid
flowchart TD
    init["init<br/>(唯一必停点: confirm)"]
    discover["discover<br/>(可选, 默认 on)"]
    align["align"]
    plan["plan<br/>(可选, 默认 on)"]
    ready(["ready"])

    init -->|"discover=on<br/>owner_confirmed"| discover
    init -.->|"discover=off<br/>owner_confirmed & pkg_bound"| align
    discover -->|"discover=on<br/>pkg_bound"| align
    align -->|"plan=on<br/>reviewer & rounds>=1 & last=clean"| plan
    align -.->|"plan=off<br/>rounds>=1 & last=clean"| ready
    plan -->|"plan=on<br/>plan-reviewer & rounds>=1 & last=clean"| ready

    align -->|"round (连续2轮 added>0 警告)"| align
    plan -->|"round (连续2轮 added>0 警告)"| plan
```
<!-- END:PIPELINE_DIAGRAM -->
