# 报告模式

包内所有 Ticket 的 `coverage.requiredReview` 都写了 `tracks`（`required: false` 的票也要写）时，该包走报告模式。审阅、分诊、satisfy 与 Gate 只读计划、报告目录和 git，主控不登记审阅证据，也不使用 ledger、`review_rounds.py` 或 `review.terminal_summary`。其余包按原流程收尾。

## 计划字段

- Ticket `executor`：实现者的模型档位，开工按它派。
- Ticket `requiredReview.tracks`：`code`、`spec`、`safety`、`architecture` 中要求的轨。
- Plan `packageCoverageTracks`：终审之后的提交可由哪些轨的 PASS 覆盖，默认等于终审轨。Owner 允许"Journey 重走即可"时加入 `journey`。

## 派审阅

```bash
python <plugin>/skills/do-review/scripts/review_brief.py review --package <P> --ticket <T|package> --base <B> --head <H> [--focus "<重点>"]
```

- 默认为该票每条要求的轨各生成一份简报；`--ticket package` 取各票轨的并集，即终审。单轨续派或单轨增量审阅才加 `--track <轨>`。
- 简报写明该轨用的 skill 和审阅所在的 worktree（默认当前仓库根，`--worktree` 可改）。按输出的 `subagentType` 派对应的 review-track agent。
- 票还没有任何报告时，status 不提示派审阅；satisfy 时缺轨照样会拦。
- 输出每轨的 `message`（"读 <简报路径> 并执行"）。首派和 SendMessage 续派都直接发这条消息，主控只在 `--focus` 写重点。

## 报告格式

审阅者写到简报指定的路径 `review_home()/<仓库子目录>/<package>/<ticket>/<track>-<round>.md`，返回只有一行 `<verdict> | <报告路径>`。

```text
verdict: PASS | FAIL | UNCERTAIN
reviewed-base: <完整 SHA>
reviewed-head: <完整 SHA>
review-track: <code | spec | safety | architecture | journey | semantic>

## Findings

- <slug> | <文件:行> | <级别> | <一句话>
```

没有 finding 写 `findings: none`。Journey 走查者和业务复审者用同一格式，track 写 `journey` 或 `semantic`。

## 分诊

主控站在业务立场逐条判断，在报告末尾追加：

```text
## Triage

- <slug> | accept | reject | impl-drift | plan-gap | <业务理由>
```

理由说明业务后果、人工兜底或拒绝原因。主控自己修的小问题也先分诊。

## 派修复

```bash
python <plugin>/skills/do-review/scripts/review_brief.py fix --report <路径> [--report <路径> ...] [--package <P>]
```

- 多份报告可合成一份修复简报。accept 的条目给修复者，reject 的条目及理由带给下一轮审阅者，免得重复报。
- 有报告缺分诊，或 accept 的 plan-gap 之后还没有改 spec、plan、contract 或 tickets 的提交时，命令拒绝。plan-gap 先改方案、登记 Amendment，再派修复。

## 推导规则

- 票级：每条要求的轨至少一份 PASS；accept 的 finding 之后有同轨 PASS；每条 finding 都有分诊；某轨最新 PASS 落后于其他轨，落后部分的运行时提交超过 15 个文件或 400 行时，对该轨派增量审阅。
- 包级（Gate）：终审轨都 PASS、accept 的 finding 已关闭、分诊齐全；终审 PASS 之后到 Gate commit 的运行时提交，未被 `packageCoverageTracks` 的 PASS 范围覆盖的部分不超过阈值。超过时补审，或主控用 `--override "<理由>"` 写一次理由。
- Gate 从所有 reject 条目汇总已知项。
- 运行时提交排除只改 `docs/**`、`**/*.md`、`.agents/**`、`.claude/**` 的提交。

`dev_loop.py status` 按这些规则给出下一步和对应命令。
