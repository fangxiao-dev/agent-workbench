# 实施包审阅与状态：单一路径，默认轻量

状态：提案，未实现。只对新包生效，旧包按原流程收尾。已和 #776 主控 session 对齐。

## 原则

- 只有一条路径，默认轻量，不再区分正式审阅和轻量审阅。
- 主控只做判断（派什么、分诊、裁决），不登记能推导的事实。
- 只守三个关键节点，其余状态从产物推导。
- 不依赖宿主 hook。hook 可以保留，只做提前提醒；没有它，结果照样正确。

## 计划里新增的字段

- ticket 的 `executor`：实现者的模型档位，例如 `sonnet`。
- ticket 的 `requiredReview.tracks`：要求的审阅轨，例如 `[code, spec, safety]`。不写时按 `riskSignals` 取默认值。
- plan 的 `packageCoverageTracks`：终审之后的提交可以由哪些轨的 PASS 覆盖，默认是终审要求的代码轨。Owner 允许"Journey 重走即可、不再代码审阅"时，把 `journey` 加进来。

## 三个关键节点

| 节点 | 判定 | 主控要做的 |
|---|---|---|
| 1. 开工派什么 | 读 `executor`；不校验实际用了哪个模型 | 按计划派 |
| 2. satisfy 时审阅是否按计划 | 票级：要求的每条轨至少有一份 PASS 报告；该轨已接受的 finding，之后都有同轨 PASS 关闭；该票每份报告里的每条 finding 都有分诊行。包级（Gate）：终审 PASS 之后，集成分支上的运行时提交，都落在 `packageCoverageTracks` 某份 PASS 报告的 `reviewed-base..reviewed-head` 内；未覆盖部分不超过阈值 | 不登记。缺哪轨就真的去审，缺哪条分诊就补判 |
| 3. 方案先于补丁 | 分诊为 plan-gap 且被接受的 finding，在报告之后必须已有改 spec、plan 或 contract 的提交 | 分诊时标类别 |

票级不追溯"哪个提交属于哪张票"。#776 的集成分支 first-parent 上有 96 个非 merge 提交，其中 46 个改了运行时代码，却不在任何票的分支上（集成复跑修复、主控直修、走查修复）；终审修复也跨票提交在同一个分支上。这些提交统一归包级，用终审同一条覆盖规则来算。

运行时提交指：排除只改 `docs/**`、`**/*.md`、`.agents/**`、`.claude/**` 的提交。阈值沿用 `retro.py` 现有的 15 个运行时文件或 400 行。超过时，派一轮增量审阅，或主控用现有的 `--override "<理由>"` 写一次理由。

## 审阅的唯一做法

1. **简报由命令生成并落成文件。** `review_brief.py review --package P --ticket T --base B --head H` 默认一次为该票 `requiredReview.tracks` 的每条轨各生成一份简报，并给出对应条数的派发消息，所以每一批改动默认所有轨都派。只有单轨续派或单轨增量审阅时，才加 `--track <轨>`。命令把完整简报写到报告目录（目标、比较点、合同来源、报告路径、返回格式），轮次号按已有文件自动加 1，并输出一条可以直接发出的消息："读 `<简报路径>` 并执行"。主控只补一段"重点看什么"。首次派发和 SendMessage 续派用同一条消息，排队的消息被截断也不丢内容。
2. **审阅者写报告文件。** 路径为 `review_home()/<仓库子目录>/<package>/<ticket>/<track>-<round>.md`，沿用现有 `review_home()`。前四行固定：

   ```text
   verdict: PASS | FAIL | UNCERTAIN
   reviewed-base: <完整 SHA>
   reviewed-head: <完整 SHA>
   review-track: <轨>
   ```

   后接 `## Findings`，每条一行 `- <slug> | <文件:行> | <级别> | <一句话>`，没有就写 `findings: none`。返回给主控只有一行：`<verdict> | <报告路径>`。
3. **Journey 走查和业务复审用同一格式。** 走查者和业务复审者也按四行头写报告，track 记为 `journey` 或 `semantic`，ticket 写 Journey 编号所属的票或 `package`。之后的分诊、修复简报和覆盖规则完全相同。
4. **分诊。** 主控站在业务立场逐条判断，在报告末尾追加：

   ```text
   ## Triage

   - <slug> | accept | reject | impl-drift | plan-gap | <业务理由>
   ```

   这是主控唯一要写的东西，内容就是原本要写进修复简报的判断。判断依据沿用 dev-loop：说明业务后果、人工兜底和拒绝理由。主控自己修的小问题也要先分诊，status 和 satisfy 会检查分诊有没有缺。
5. **修复简报由分诊生成。** `review_brief.py fix --report <路径> [--report <路径> ...]` 可以把多份报告合成一份修复简报，同样落成文件并输出续派消息。accept 的条目给修复者，reject 的条目连同理由给下一轮审阅者，免得重复报。以下情况命令报错，不生成简报：
   - 有报告没写 `## Triage`，或有 finding 缺分诊行；
   - 有 accept 的 plan-gap，但报告之后还没有改 spec、plan 或 contract 的提交。
6. **终审。** 做法相同，ticket 写 `package`，范围覆盖全包 diff。终审轨默认取所有票 `requiredReview.tracks` 的并集，保证任何一条在票级出现过的轨，在全包范围上都会再审一次。修复后的补验用包级覆盖规则，替代现在 trail 里 `review.terminal_summary` 的 `deltaReviews` 链。

## 推导出的状态

status 和 Gate 只读计划、报告目录和 git：

| 情况 | 推出的下一步 |
|---|---|
| 某票某轨没有报告 | 派审阅 |
| 报告没有 `## Triage`，或有 finding 缺分诊行 | 分诊 `<报告路径>` |
| 有 accept 的 plan-gap，报告之后没有改方案的提交 | 先改方案 |
| 有 accept 的 finding，之后没有同轨 PASS | 派修复，修完续轮 |
| 同一票某轨最新 PASS 的 `reviewed-head` 落后于其他轨，落后部分（`H旧..H新` 的运行时提交）超过阈值 | 对该轨派 `H旧..H新` 的增量审阅 |
| 终审之后未覆盖的运行时提交超过阈值 | 派增量审阅或 Journey 重走（按 `packageCoverageTracks`） |
| 所有条件满足 | 票可 satisfy / 包可进 Gate |

Gate 额外输出一份"已知项"清单：所有 reject 的条目及其理由，直接从各报告的 Triage 段汇总，不用再手写。

`ticket satisfy` 保留：审阅部分按上面的规则计算，不再导入审阅证据；套件部分维持现状。

## 删除

- 票级审阅的 `review_ledger.py create`、`review_rounds.py open/record/triage/export` 命令序列，以及 ReviewRun ledger。分诊本身保留，由报告里的 `## Triage` 段承载。增量阈值、verdict 汇总这类算法保留，改成读报告目录。
- 审阅证据的手动登记、收尾补登，以及逐票复制 `escape`。
- `impl-dispatch:` 派发声明和强制 `activate`。

## 保留

- Amendment 登记，以及"合同文件变了但没有登记 Amendment"的现有检查。措辞或入口修正这类非 plan-gap 的合同修订，也照常走 Amendment。

## 本轮不做

- 套件证据登记维持现状。
- 不追踪在途派发、票的实现进度，也不追溯每个提交属于哪张票。

## 对 #776 会话提议的取舍

第一轮提议：

| 提议 | 处理 |
|---|---|
| 审阅报告放固定目录，按计划查轨，缺轨即拒 | 采纳，即上面的做法 |
| plan-gap 未出 Amendment 时用 hook 拒绝修复派发 | 采纳目的，改成卡在修复简报的生成上，不用 hook |
| 强制 `activate`；watchdog 读 status | 不做 `activate`。status 改为从产物推导后，读它不会再给出错误的下一步 |
| 从 git 推"实现完成" | 不做，不是关键节点 |
| `ops test` 跑完自动写证据 | 不做，那是业务仓库的工具，不在本轮范围 |
| 按截图目录推导走查步骤 | 不做；改为走查者按同一四行头写报告 |
| 测试固定在快照 worktree；走查截图用主工作区相对路径并带 SHA | 已改进 dev-loop 和 run-acceptance |

对齐时的反馈：

| 反馈 | 处理 |
|---|---|
| 票分支前缀对不上：46 个运行时提交没有票前缀，终审修复跨票提交在同一分支上（已核实：96 个 first-parent 非 merge 提交，其中 46 个改了运行时代码） | 采纳，并进一步去掉 `branchPrefix`。票级只看各轨 PASS 和 finding 是否关闭，终审之后的提交归包级覆盖 |
| 修复多是 SendMessage 续派，简报要能直接当续派消息 | 采纳：简报落成文件，命令输出"读 `<路径>`"的消息 |
| 主控自修时没人逼着分诊 | 采纳目的，不加新命令：报告存在而缺分诊时，status 和 satisfy 会拦住 |
| Journey 和业务复审的发现没有 Triage 段 | 采纳：同一四行头，track 记为 journey/semantic |
| 去掉 `branchPrefix` 的代价要写明 | 写明：票级不再按分支判断批次归属。"某批次漏派某轨"改由下面的落后检查在票级发现。所有轨都没审的那一批，由终审兜底：终审覆盖全包 diff，轨取各票轨的并集，只是发现得晚。主控直接提交、没有审阅报告的修复（例如 dcf7efb75），终审前由终审覆盖，终审后由包级阈值覆盖 |
| 票级防漏轨（Owner 经 #776 session 提议）：简报命令一次出全部轨；status 比较各轨审到的提交，提示落后的轨 | 采纳。落后检查同样只算运行时提交并套用阈值，避免把"某轨早已收敛、其他轨还在修小问题"误报成漏审。回放 #776：TKT-01 的 safety 停在 `362fb3491`，code 和 spec 已审到后面的 harness 批次，落后 443 行，能在票级被抓到。仍然盖不住的是"某一批所有轨都没审"：各轨审到的提交一样，看不出谁落后，只能靠终审全包覆盖兜底，#776 没出现过这种情况 |
| 一份修复简报合并多份报告 | 采纳：`--report` 可重复 |
| "Journey 重走即可"的授权会一直超阈值 | 采纳：plan 的 `packageCoverageTracks` 可以加入 `journey` |
| Gate 汇总已知项 | 采纳：从 reject 条目自动汇总 |
| 保留"改了合同却没登记 Amendment"的检查 | 采纳 |

## 依据（#776 现场）

- 143 次派发，模型选择都合理；trail 里的派发记录为 0，ledger 命令调用为 0。
- 审阅简报每次手写约 30 行，返回是自由文本，写法有十几种，读不出结论。返回会进入主控上下文，这是 token 的主要开销。
- 每票每轨 3 到 22 轮，一张票会分几批、开几个分支；近半数运行时提交不在任何票分支上。
- 收尾时用 6 条相同的 `escape` 让 Gate 放行。
- `triage` 命令调用 0 次，但主控确实做了业务分诊，结论写在修复和续审消息里（"拒绝"84 处、"接受"36 处、"不修"35 处），只是散落各处，没法检查是否每条都判过、哪条属于 plan-gap。

## 实测结果

- **审阅子代理写 review-home**：用 `impl-package:review-track-code` 代理在本机 review-home 下写四行头报告，成功。#776 的 session 以 bypass 模式运行，同样不受限。
- **阈值校准**：15 个文件或 400 行，按最后一次 PASS 之后的运行时增量统计。
  - 抓到了 TKT-01 harness 那一批没派 safety 轨，之后 443 行未覆盖。这是真实的缺口。
  - 增量很小的轨（0 到 4 行）都在阈值内，没有误报。
  - 另有两处超阈值，是我用正则从自由文本里猜结论时误判造成的。有了固定的 verdict 行，这类误判就不存在。

## 待验证

- 在下一个新包上试跑，看 status 推出的下一步是否和主控实际做的一致，并统计主控的 token 是否下降。

## 候选（未排期）

- 实际执行模型核对：报告的 `executor` 行是审阅者照简报写的，只能核对声明与 plan 一致。要做实，需派发回执带上宿主返回的实际模型，再与 plan 比对。来源：合同接入对账包，2026-12-20。
