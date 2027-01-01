# 报告模式

包内所有 Ticket 的 `coverage.requiredReview` 都写了 `tracks`（`required: false` 的票也要写）时，该包走报告模式。审阅、分诊、satisfy 与 Gate 只读计划、报告目录和 git，主控不登记审阅证据，也不使用 ledger、`review_rounds.py` 或 `review.terminal_summary`。其余包按原流程收尾。

## 计划字段

- Ticket `executor`：实现者的模型档位，开工按它派。
- Ticket `requiredReview.tracks`：`code`、`spec`、`safety`、`architecture` 中要求的轨。
- 终审轨：各票要求轨的并集（都没有要求时为 `code`、`spec`）；包的 `acceptance.yaml` 中 `journeys` 非空时再加 `semantic`。
- Plan `reviewExecutors`（报告模式必填）：各轨审阅的执行模型名（模型口径，不是严格参数），或整个字段写 `inherit` 沿用主控模型。票级取 `default`；终审先取 `terminal`，没有该轨再取 `default`。可配 `code`、`spec`、`safety`、`architecture`、`semantic`；`journey` 不要求。

  ```yaml
  reviewExecutors:
    default: {code: sol-high, spec: sol-high, safety: sol-high, architecture: sol-high, semantic: sol-high}
    terminal: {code: sol-xhigh}
  ```

- Plan `integrationBranch`：集成分支（如 `develop`），终审缺省 base 由它算。
- Plan `packageCoverageTracks`：终审之后的提交可由哪些轨的 PASS 覆盖，默认等于终审轨中除 `semantic` 外的轨。Owner 允许"Journey 重走即可"时加入 `journey`。

## 派审阅

```bash
python <plugin>/skills/do-review/scripts/review_brief.py review --package <P> --ticket <T|package> [--base <B>] --head <H> [--focus "<重点>"]
```

- 默认为该票每条要求的轨各生成一份简报；`--ticket package` 取终审轨。单轨续派或单轨增量审阅才加 `--track <轨>`。
- 票级必须给 `--base`。`--ticket package` 不给时先 fetch，再取 `git merge-base <head> origin/<integrationBranch>`（没有远端跟踪分支时用本地分支），并在 stderr 打印 base 和改动文件数；没有 `integrationBranch`，或算出的范围为空时报错。
- 简报写明该轨用的 skill、执行模型和审阅所在的 worktree（默认当前仓库根，`--worktree` 可改）。
- 缺 `reviewExecutors`，或要派的轨没有模型时命令报错。
- 每轨输出 `model` 和 `subagentType`：宿主有 `<CLAUDE_CONFIG_DIR 或 ~/.claude>/agents/magpie-<model>.md` 时为 `magpie-<model>`；没有时 `subagentType` 为 null 且 `dispatch: "cli"`，用对应 CLI 跑该模型；`inherit` 时为该轨的 review-track agent。
- `semantic` 不随批量生成：每条 Journey 走通后即单独派 `--ticket package --track semantic --screenshots <走查截图目录> --journey <编号>`（可重复；缺省为全部 Journey，未走通的须排除，否则只能 `partial`）。一份报告的旅程范围就是同名简报里列的 Journey，保留简报文件；没有列表的旧报告按整包算。它的简报按 run-acceptance 的业务复审合同写，不读代码；`--focus` 可写项目校准样例位置和已登记清单。
- 票还没有任何报告时，status 不提示派审阅；satisfy 时缺轨照样会拦。
- 简报要求一次审完整个范围；缺证据无法下结论才写 `UNCERTAIN` 并在 Findings 写明缺什么；范围大时按跨模块边界、安全面、实现细节的顺序审。
- 输出每轨的 `message`（"读 <简报路径> 并执行"）。首派和 SendMessage 续派都直接发这条消息，主控只在 `--focus` 写重点。

## 报告格式

审阅者写到简报指定的路径 `review_home()/<仓库子目录>/<package>/<ticket|package>/<track>-<round>.md`（确认组为 `<track>-confirm-<round>.md`，同轨两种文件名共用一个递增轮次），返回只有一行 `<verdict> | <报告路径>`。终审的 `semantic` 报告同样放在 `package/`。

```text
verdict: PASS | FAIL | UNCERTAIN
reviewed-base: <完整 SHA>
reviewed-head: <完整 SHA>
review-track: <code | spec | safety | architecture | journey | semantic>
coverage: <full | partial>
executor: <model | inherit>

## Findings

- <slug> | <文件:行> | <级别> | <一句话>
```

前四行顺序固定；`coverage`、`executor` 写在 `## Findings` 之前，顺序不限。

- `coverage`：没逐个看完范围内全部改动就写 `partial`。
- `executor`：照简报原样写；`journey` 报告不写。

没有 finding 写 `findings: none`。Journey 走查者和业务复审者用同一格式，track 写 `journey` 或 `semantic`。

### 代录报告

审阅者写不了报告文件时，最终回复返回从 `verdict:` 行起的完整报告原文，主控代录：

```bash
python <plugin>/skills/do-review/scripts/review_brief.py record --report <简报指定的报告路径> [--from <文件>] [--package <P>]
```

- 不带 `--from` 时读 stdin；原文前后的空行和代码围栏会去掉。
- 报告须有 `coverage` 行。
- 文件名和内容校验通过才落盘，目标已存在时拒绝。报错的行号从 `verdict:` 行起算。
- 输出 `next`：该票（或 package）当前的首要下一步和命令。

## 确认组

确认组是不读已有审阅报告和修复简报、独立审完整范围的全新审阅者，只适用于 `code`、`spec`、`safety`、`architecture` 轨。

```bash
python <plugin>/skills/do-review/scripts/review_brief.py review --package <P> --ticket <T|package> --base <该票最早的 reviewed-base> --head <H> --confirm
```

- 票级：有 accept 的 plan-gap 时，每条要求的轨需要一份确认组报告，其 reviewed-head 是最新一份含 accept plan-gap 报告的 reviewed-head 的后代（不含自身）。
- 包级：每条终审代码轨始终需要至少一份确认组报告；包级报告有 accept 的 plan-gap 时，同样要求 reviewed-head 在其后。
- 确认组的 finding 照常分诊、修复，由之后的同轨 PASS 关闭；`UNCERTAIN` 的确认组报告要有之后的同轨 PASS 才算数。确认组又出 accept 的 plan-gap 时，再派一组。
- 没有待处理的改方案、修复、派审阅时才提示派确认组；缺确认组时 satisfy 和 Gate 拦截。

## 分诊

主控站在业务立场逐条判断，在报告末尾追加：

```text
## Triage

- <slug> | accept|reject | impl-drift|plan-gap | new|recurs:<之前的slug> | <业务理由>
```

理由说明业务后果、人工兜底或拒绝原因。主控自己修的小问题也先分诊。

同类问题以前出现过时写 `recurs:<slug>`，否则写 `new`。`recurs` 的 slug 须来自同一报告目录里另一份更早的报告（同轨轮次更小，或其他轨 reviewed-head 更早）。

## 派修复

```bash
python <plugin>/skills/do-review/scripts/review_brief.py fix --report <路径> [--report <路径> ...] [--package <P>]
```

- 多份报告可合成一份修复简报。accept 的条目给修复者，其中复发条目单列并要求从根上收窄；reject 的条目及理由带给下一轮审阅者，免得重复报。
- 有报告缺分诊、accept 的条目缺复发栏，或 accept 的 plan-gap 之后还没有改 spec、plan、contract 或 tickets 的提交时，命令拒绝。plan-gap 先改方案、登记 Amendment，再派修复。

## 推导规则

- `coverage: partial` 的报告视同 `UNCERTAIN`：不能关闭 finding、满足轨或覆盖提交，确认组按上面的 `UNCERTAIN` 规则处理。
- plan 有 `reviewExecutors` 时，`executor` 行缺失或与该轨该层级的模型不一致的报告同样视同 `UNCERTAIN`（`journey` 除外）。
- 没有 `coverage` 行的报告按 `full`；plan 没有 `reviewExecutors` 时不检查 `executor`。
- PASS 只对它审过的范围生效。accept 的 finding 由之后的同轨 PASS 关闭：`semantic` 轨须这些 PASS 合起来覆盖它所在的 Journey（位置栏没写 Journey 时为原报告的全部范围）；reviewed-head 早于原报告的 PASS 不能关闭。续派简报列出待复核的已接受项，带此清单的 PASS 只关闭清单内的项（派审之后才接受的，重新生成简报续审）；确认组清单为空，不关闭已有项。
- `semantic` 轨要求每条 Journey 都有 PASS。
- 票级：每条要求的轨至少一份 PASS；accept 的 finding 已按上条关闭；每条 finding 都有分诊；需要时有确认组报告（见上）；某轨最新 PASS 落后于其他轨，落后部分的运行时提交超过 15 个文件或 400 行时，对该轨派增量审阅。
- 包级（Gate）：终审轨都 PASS、确认组齐全、accept 的 finding 已关闭、分诊齐全；终审 PASS 之后到 Gate commit 的运行时提交，未被 `packageCoverageTracks` 的 PASS 范围覆盖的部分不超过阈值。超过时补审，或主控用 `--override "<理由>"` 写一次理由。
- Gate 从所有 reject 条目汇总已知项。
- 运行时提交排除只改 `docs/**`、`**/*.md`、`.agents/**`、`.claude/**` 的提交。

`dev_loop.py status` 按这些规则给出下一步和对应命令。
