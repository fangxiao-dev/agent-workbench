# Do Review Parent Briefs

The three `review-track-*` agent definitions carry their own leaf-review brief. The parent supplies the common block and exactly one applicable phase brief. Add the anti-duplicate block only after round 1, and the triage-principles block whenever the receiving session triages findings; do not append another track's output or same-round summary.

## Common Context Block

```text
Review target:
- Repo/worktree:
- Target revision or PR:
- Comparison point input:
- ReviewRun ID:
- Resolved base SHA:
- Resolved head SHA:
- Diff command/range:
- Included commits:
- Scope source / package roots:
- Mode:
- Review phase: initial / topic / finding-closure / terminal-final
- Round:
- Track label / reviewer role:
- Assigned reviewer skill:
- Assigned reviewer skill path:
- Repository standards sources:
- Immutable contract sources: <repo-relative path, Git object ID, SHA-256 from ReviewRun>
- Spec discovery record / tracker-only evidence / evidence gap:
- Out of scope:
- User policy:
- User review-depth preference:
- Safety applicability / evidence / coverage:
- Canonical ledger artifact (read-only, in the Impl-Package review directory outside the package):
- Review report artifact (this leaf's exclusive writable detail file):

Known findings ledger:
<read the previous round's canonical ledger from the artifact; write "none yet" for round 1>

Return format:
- Track leaf: compact `slug | repo-relative-file:line | severity | one-sentence summary` entries only; full evidence, impact, and suggested handoff belong in the parent-supplied review report artifact.
- Closure verification: PASS/FAIL/UNCERTAIN per issue.
- Every finding needs evidence. In each index sentence give the trigger and observable impact. Preserve every candidate in report order. Put blockers or missing evidence in coverage. Return the assigned report path, not a second narrative.
- Write full evidence, impact, and recommendations to the assigned report artifact. Its first four lines must be exactly `verdict: <PASS | FAIL | UNCERTAIN>`, `reviewed-head: <the SHA you reviewed>`, `review-run: <the ReviewRun ID>` and `review-track: <the track label registered with review_rounds.py open>`; `record --report` validates verdict, review-run, reviewed-head, and review-track. After the four lines, append the same compact index under `## Findings` (`- <slug> | <file>:<line> | <severity> | <sentence>`, or `findings: none`); the parent uses its order for `triage add --candidate N`. Keep business code, issues, source Git state, data, external systems, and the parent canonical ledger unchanged.
```

## Generic Leaf Reviewer Brief

The four track agent definitions already carry this contract; do not append another copy to their prompts:

- Read and use exactly the declared skill; do not resolve a similarly named skill yourself.
- Do not invoke do-review. Do not dispatch subagents. Do not re-evaluate reviewer topology or capacity.
- Review exactly the supplied complete diff and fixed comparison point; do not inspect other tracks in the current round.
- Read immutable contract sources with `git show <resolved-head>:<path>` only; never use the working tree; do not recompute its hash.
- The canonical ledger is main-session-owned and read-only. Each round receives only parent-verified canonical context; incomplete is not PASS, and raw worker state does not become later round input.
- Surface evidence-backed cross-domain candidates, but leave attribution, deduplication, classification, convergence, and overall verdict to the parent.
- Return only the compact finding index. Put full evidence, impact, risk urgency, and handoff details in the review report artifact; do not return a complete narrative or large quotations.

## Closure Verification Brief

```text
Use the assigned reviewer skill, but run closure verification only. The parent dispatches one independent reviewer for the whole named-finding set; do not split findings by source track or add a separate Safety reviewer.

Write the closure report artifact with the same first four lines as any leaf report (`verdict:`, `reviewed-head:`, `review-run:`, `review-track:` set to the registered closure track label) so `record --report` can read the verdict, head, and track. After the four lines, append `## Findings` with one conclusion line per named finding: `- <finding id> | <PASS | FAIL | UNCERTAIN> | <one sentence>`; `review_rounds.py` uses those conclusions to verify or reopen each finding.

For each assigned issue/finding:
1. Read the issue body and acceptance criteria.
2. Inspect only code/tests needed to verify those criteria.
3. Do not report unrelated new problems.
4. Return PASS, FAIL, or UNCERTAIN.

For FAIL:
- quote the unsatisfied acceptance criterion;
- cite file:line evidence;
- state the minimal remaining work.

For UNCERTAIN:
- state exactly what evidence is missing.
```

## Track B Architecture Brief

条件轨选择与适用范围见 [review-topology.md](review-topology.md) 的 Track B admission；track label 为 `Track B`。独立 leaf（`review-track-architecture`）读取 reviewer registry 指定的 `architecture`，选择 `review` mode 的 Package checkpoint，按 terminal checkpoint 只答 Q1–Q3。报告沿用四行头：`verdict:` 取 checkpoint 的 PASS/FAIL（证据不足时按通用 leaf 合同报告 UNCERTAIN），`review-track: Track B`；每个 fail 的问题在 `## Findings` 写一行 `- <slug> | <file>:<line> | <severity> | <sentence>`，severity 由审阅者按影响给，没有 fail 写 `findings: none`。

## Accepted Track C Source Recheck Brief

Use this brief only after the parent has accepted and classified a finding as Track C / Spec fidelity. This is one fresh independent, finding-scoped source check inside the existing ReviewRun; it is not `finding-closure` and does not search for unrelated implementation findings.

```text
Review only the supplied accepted finding and immutable design sources. Read the current `decision.md`, `spec.md`, `package.yaml`, `acceptance.yaml`, `contract-design.yaml` when `disposition = detailed` at the fixed head, and any directly referenced Ticket or cross-module authority from the resolved ReviewRun head. A package with `disposition = not-required` legitimately has no `contract-design.yaml`; absence alone is not a gap, so judge whether the available Spec contract uniquely decides the finding.

Answer one question: do those sources uniquely determine the expected behavior for this finding?

- If yes, cite the exact source sections and state that implementation/evidence may be corrected without changing the contract.
- If a source is missing, ambiguous, or conflicting, cite the exact gap and route the finding to req-align before implementation.
- If multiple product outcomes remain valid, state the owner decision required.

Do not inspect the implementation broadly, discover unrelated findings, propose a new review phase, or decide package/Ticket state. Return a concise conclusion with source citations.
```

## Caller-Assigned Leaf

When the caller names a model or `subagent_type` for a track (registered through `review_rounds.py open --track "Track A=<subagent_type>"`), that subagent replaces only the leaf. Its definition does not load the reviewer skill, so the parent adds to the common block: the verified reviewer `SKILL.md` path with "read and use exactly this skill", and the Generic Leaf Reviewer Brief above. For Track B, also include the Track B Architecture Brief so the replacement leaf uses the terminal checkpoint. Everything else (one leaf per required track, fixed ReviewRun, report artifact, wait for every track, canonical ledger) is unchanged.

## Finding Triage Principles (for the parent and for sessions it briefs)

```text
Reviewers are strict by nature. Before forwarding, accepting or acting on a finding, read it as a principal engineer would:
- Only user-visible behavior and data safety block. For a feature that is simple from the outside, cut coarsely near the root; no fine branches, copy or acceptance.
- Plan first: a plan gap is revised and passes a plan round before code is fixed; never send plan and code fixes together.
- The same kind of finding a second time (also across two groups): first ask whether the requirement can be cut near its root instead of patching again.
- P2: fix it in passing when it costs almost nothing; only the P2 that cannot be fixed in passing goes to the backlog, with a reason.
- Fix briefs state the rule behavior as the basis; test names carry the rule-case ID; the receipt ends with a rule -> test table.
- When direction changes mid-task, interrupt the session and confirm it received the change.
Pass this block on when briefing any session that triages review findings.
```

## Round-N Anti-Duplicate Addendum

```text
The supplied artifact is the prior round's canonical ledger. Do not re-report those findings.

Read the prior round from the supplied `Canonical ledger artifact` path. The parent will update that same file after all tracks finish; do not write a round-specific ledger.

Report a related finding only if it:
- breaks a different invariant;
- affects a different owner or release decision;
- changes severity/classification;
- gives narrower evidence that changes the fix.

Otherwise mark it duplicate/refinement and keep it short.
```

## Fresh-Group Addendum

A fresh group starts with new leaves and no prior sessions, but the parent always passes two fixed inputs so the group does not re-litigate settled decisions:

```text
Ruled boundaries: <behavior boundaries the parent already accepted, each with its reason, e.g. "theoretical races below the render cycle that cause no display or persistence change are out of scope">.
Root-cut classes: <issue classes already fixed at the root, each with the mechanism, e.g. "cross-identity residue: unified identity boundary resets component state, in-flight effects and org-switch cleanup">.

Review the full scope independently. A finding inside a ruled boundary is not reported. A finding in a root-cut class is reported only as a concrete gap in that mechanism, with the observable consequence; otherwise it is a duplicate.
```
