# Do Review Output Templates

Use the smallest template that matches the run. Keep source attribution and per-selected-reviewer verdicts visible; the parent report is not an owner-approval gate.

## Leaf Return Contract

The four `review-track-*` agents return a compact index. Each leaf writes full evidence, impact, recommendations, handoff, and quotations to its exclusively assigned report artifact; do not ask a leaf to repeat them in its response.

```text
verdict: PASS | FAIL | UNCERTAIN
coverage: <one compact line or report pointer>
findings:
- <slug> | <repo-relative-file>:<line> | <severity> | <one sentence>
report: <review report artifact path>
```

Use `findings: none` when no candidate exists. Each finding line must contain the slug, file and line, severity, and one sentence; leaf output is candidate evidence, not a ledger decision. Track C adds a `rule-coverage:` line after `coverage:` (3.7 packages report traced rules from `acceptance.yaml` and gaps, other targets `n/a`); a missing line from a 3.7 package Track C leaf makes that track incomplete.

Impl-Package 的 leaf report 存在 parent 指定的包外审阅目录（ledger 同目录）独占路径，完整正文前写明以下四行；`record --report` 在这里当场读取并校验 verdict、review-run、reviewed-head、review-track，Gate 对 `review-home:` 只做语法校验：

```text
verdict: PASS | FAIL | UNCERTAIN
reviewed-head: <实际审阅 SHA>
review-run: <本次 ReviewRun ID>
review-track: <track label: Track A/B/C/D, a custom reviewer, or the closure reviewer>
```

After those four lines the report artifact repeats the compact index under `## Findings`; `record --report` reads it and `triage add --candidate N` uses its order:

```text
## Findings

- <slug> | <repo-relative-file>:<line> | <severity> | <one sentence>
```

Use `## Findings` with `findings: none` when no candidate exists. A `finding-closure` report lists the named findings as conclusions instead:

```text
## Findings

- <finding id> | <PASS | FAIL | UNCERTAIN> | <one sentence>
```

## Terminal coverage record

terminal-final 的 canonical ledger 更新且所需结果已返回后，parent 用 `trail append` 落盘下列 `review.terminal_summary` fact。它复用已有 trail，不创建第二份 ledger。新审阅的 artifact、reuseEvidence 与 delta review artifact 写成 `review-home:<相对审阅根的路径>`（旧包内相对路径继续有效）；Gate 对 `review-home:` 只做语法校验（相对、无 `..`），不要求文件存在。report 前四行必须含上面的真实 verdict、review-run、reviewed-head、review-track，各 track 使用独占 artifact。A/C required；Safety 适用时追加 Track D；Track B 按 Track B admission 适用时追加；ledger 与 `terminal_summary` 都要记录 Safety 和 Track B 是否适用及依据，适用的 Track B 未列入时 coverage 为 `INCOMPLETE`；旧 trail 的 Track B 结果仍可读。B/C/Safety 可在同一 ReviewRun 内按 admission 复用旧 PASS，parent 在 reuseEvidence 中记录旧/新 SHA、该轨输入的 delta 与不受影响的依据。所有 results（含复用）报告前四行的 `review-run` 都必须等于 summary 的 `reviewRunId`：修复后不要为最终 HEAD 新建 ledger/ReviewRun，把最终轮作为原 ReviewRun 的下一轮记录。修复后的补验以 delta review 链为准：每次修复的 delta review（`finding-closure` 或独立 reviewer）追加到 summary 的 `deltaReviews`，字段为 `from`、`to`、`artifact`、`verdict`、`reason`、`judgedBy`；只要有一条从上次终审 HEAD 连到当前 HEAD 且都 PASS 的 `deltaReviews` 链，Gate 即认为终审已覆盖当前 HEAD。只有修复改动边界、合同、数据模型或涉及面很广时，才由主控判断重启整包终审或从第 1 步重走 Journey（原则见 dev-with-track Verify and Gate）。`trail append` 被拒时按报错信息处理。

```json
{
  "kind": "fact",
  "subject": "attempt",
  "key": "review.terminal_summary",
  "value": {
    "reviewRunId": "<ReviewRun ID>",
    "comparisonHead": "<最终 implementation HEAD>",
    "safetyApplicable": false,
    "architectureApplicable": false,
    "results": [
      {"track": "Track A", "verdict": "PASS", "reviewedHead": "<终审 HEAD>", "artifact": "execution/initial/review-a.md"},
      {"track": "Track C", "verdict": "PASS", "reviewedHead": "<旧 PASS HEAD>", "artifact": "execution/initial/review-c.md", "reused": true, "reuseEvidence": "execution/initial/review-reuse.md"}
    ],
    "deltaReviews": [
      {"from": "<上次终审 HEAD>", "to": "<修复后 HEAD>", "artifact": "review-home:<相对路径>", "verdict": "PASS", "reason": "<本次修复范围>", "judgedBy": "<finding-closure 或独立 reviewer>"}
    ]
  }
}
```

新结果、comparison HEAD 或 Safety / Architecture applicability 变化后记录完整新 summary；单独的 dispatch 或旧布尔 coverage 声明不证明终审结果。terminal metadata commit 后如行为与合同未变，parent 复核 metadata delta，沿用实际 implementation HEAD 的结论时仍须更新相应的完成声明依据。

## Canonical ledger and classification

The parent owns one Markdown ledger for the whole ReviewRun. Impl-Package runs keep it in the package-external review directory derived from `IMPL_PACKAGE_REVIEW_HOME`; pass the returned `ledgerPath` (or its `review-home:` ref) to `write` and `show`. When rewriting the ledger, keep its `- Package:` and `- Tickets:` header lines (and `- Terminal:` on a terminal ledger); the review commands read them. Leaf results are candidates, not accepted findings. After every round, wait for every required track, then deduplicate, verify, classify, and atomically rewrite that same ledger with verdicts, evidence, lifecycle transitions, and convergence. Never create a later-round ledger; a leaf result is not authoritative before this update.

Use source labels `Track A (review-code)`, `Track C (review-code-by-spec)`, additional selected labels, `fused`, and `main-session` as applicable. Deduplicate by broken invariant or observable failure, not path or reviewer; retain every contributor for a shared issue.

Before reporting a P1, P2, or blocker, verify cited target-revision evidence against the fixed ReviewRun and record whether the failure is in the diff, triggered by changed behavior, or pre-existing/baseline. Insufficient evidence becomes disputed, downgraded, out of scope, or `UNCERTAIN`, never a verified blocker.

Default classification: blocker risks business data, money, inventory, order/customer state, security, or runtime-visible product data; follow-up is real but non-blocking; backlog is non-urgent cleanup or optional hardening; no issue is duplicate, fixed, out of scope, or unsupported. Preserve disputed and out-of-scope candidates for closure without treating them as merge gates.

The ledger context must preserve the broken invariant/failure mode, best evidence, parent decision/status, and covered/open boundary. Large detail may live in a readable artifact without changing the canonical ledger owner.

## Normal Review Report

```markdown
## Review Summary

| Field | Value |
| --- | --- |
| Target |  |
| Base / Head |  |
| Mode |  |
| Review phase | initial / topic / finding-closure / terminal-final |
| Safety applicability / coverage | not applicable / selected / omitted applicable risk |
| Architecture applicability / coverage | not applicable / selected / omitted applicable risk |
| Rounds |  |
| Audit record | retained internally |
| Stop reason |  |
| Overall verdict | PASS / FAIL / UNCERTAIN |

## Track Verdicts

| Track | Verdict | Coverage / note |
| --- | --- | --- |
| Track A (review-code) | PASS / FAIL / UNCERTAIN |  |
| Track C (review-code-by-spec) | PASS / FAIL / UNCERTAIN |  |

## Findings

| Classification | ID | Title | Source | Evidence | Decision |
| --- | --- | --- | --- | --- | --- |
| blocker / follow-up / backlog |  |  |  |  |  |

## Source Coverage

| Source | Count | Notes |
| --- | --- | --- |
| Track A (review-code) |  |  |
| Track C (review-code-by-spec) |  |  |
| fused |  |  |
| main-session |  |  |

## Recommended Next Actions
1.
2.
3.
```

For a custom full-review selection, replace the rows with exactly the selected Track label/skill pairs; retain one verdict row per selected reviewer and the same fail-closed aggregation rule. For `finding-closure`, use one `Independent closure reviewer` row covering all named findings; report any relevant Safety implication as scoped closure coverage, not as a separate track. When conditional Safety is selected for a full review, append its assigned track row. When applicable Safety or Track B is omitted from an explicit full-review list, keep the list exact and record the omitted boundary in the summary; a `terminal-final` report marks coverage `INCOMPLETE`.

当 `Mode` 为 `Loop` 时，在 `Track Verdicts` 后补充每个审阅组的 `review_rounds.py status --group` 结果：

```markdown
## Review Groups

| Group | Final state | Code rounds | Succeeds | Findings verified / downgraded / open |
| --- | --- | --- | --- | --- |
```

## Closure Verification Report

```markdown
## Closure Verification Summary

| Field | Value |
| --- | --- |
| Review phase | finding-closure |
| Safety applicability / coverage | not applicable / selected / omitted applicable risk |
| Architecture applicability / coverage | not applicable / selected / omitted applicable risk |

| Reviewer | Verdict | Coverage / note |
| --- | --- | --- |
| Independent closure reviewer | PASS / FAIL / UNCERTAIN |  |

| Issue | Verdict | Disposition | Reason / evidence | Suggested action |
| --- | --- | --- | --- | --- |
|  | PASS / FAIL / UNCERTAIN | reopen / stay closed / open / out of scope |  |  |
```

## Finding Record

```markdown
### F-XXX: Short Title

Severity: P0 / P1 / P2 / P3
Classification: blocker / follow-up / backlog / no issue
Source: Track <label> (<skill>) / fused / main-session
Contributing sources:
Status: candidate / new / duplicate / refined / disputed / accepted / downgraded / out of scope / fixed-verified
Evidence:
- `path/to/file.ts:123` - concise evidence summary.
Impact:
Suggested handoff:
Recommended action:
Design-source recheck: not applicable / current sources sufficient / req-align required / owner decision required
Main-session decision:
```

## Round Ledger

```markdown
## Review Rounds

| Round | Track A (<skill>) | Track C (<skill>) | New accepted | Convergence note |
| --- | --- | --- | --- | --- |

## Review Groups

| Group | State (`status --group`) | Code rounds | Succeeds | Open findings |
| --- | --- | --- | --- | --- |

## Known Findings Ledger

| ID | Title | Classification | Source | Status | Duplicate key |
| --- | --- | --- | --- | --- | --- |
```
