# Review Topology And Closure Routing

Read this reference after atomic ReviewRun creation. It decides the applicable reviewer topology and Loop lifecycle; it does not replace `reviewer-registry.json` as the source of canonical reviewer paths.

## Safety admission

Evaluate the complete diff and the verified contract facts semantically. Safety is applicable when either source changes or relies on any of these boundaries:

- authentication, sessions, credentials, or identity;
- authorization, permissions, roles, ownership, or tenant isolation;
- data integrity, durable writes, reconciliation, money, inventory, orders, or customer state;
- concurrency, transactions, idempotency, locking, retries, or race handling;
- schema/data migration, backfill, rollback, or compatibility during transition;
- external side effects such as payments, messages, webhooks, jobs, remote storage, or third-party mutations.

In 3.7 packages, `package.yaml` `assessment.riskSignals` is the structured trigger registration for these boundaries: `permission-tenant-privacy`, `idempotency-data-integrity`, `concurrency-timing-retry-recovery`, `external-side-effect`, `migration-compatibility` each map to a Safety review boundary; the first two also require a package-level `kind: safety, scope: package` suite in `acceptance.yaml`. Keywords and declared riskSignals are discovery cues, not sufficient evidence by themselves. Record the matched boundary and the diff or contract fact that makes it applicable. Validation only checks `coverage.requiredReview` shape and riskSignal enum values; it does not decide applicability.

For `initial`, with no explicit reviewer list, start from the registry's lean `default_tracks` (Track A/C), append `safety-review` when Safety is applicable, and include Track B when Track B admission applies. Standards and maintainability review belongs to Track A (`review-code`); it is not a separate track. For `terminal-final`, with no explicit reviewer list, always start from the registry's full `terminal_tracks` (Track A/C) — independent of which tracks `initial` or any earlier phase in this ReviewRun actually selected — append `safety-review` when Safety is applicable, and include Track B when Track B admission applies. For `finding-closure`, select exactly one independent `reviewer` leaf for all named findings; do not split by source track or launch a separate Safety leaf. The single reviewer must include any Safety implication that is part of the named findings. An explicit reviewer selection for closure must still resolve to one leaf; explicit selections for full reviews run exactly as stated. If Safety is applicable but an explicit full-review list omits `safety-review`, record `omitted applicable Safety risk`; if Track B admission applies but the list omits Track B, record `omitted applicable Track B surface`; a `terminal-final` report marks coverage `INCOMPLETE`. For closure, record Safety and Track B applicability and the single reviewer's scoped coverage instead. Do not represent the single closure reviewer as a full Safety review.

Completion criterion: the ledger states whether Safety and Track B are applicable, the evidence for each decision, and whether each is selected, scoped within closure, or explicitly omitted.

## Track B admission

Evaluate the complete diff and the verified contract facts semantically. Track B (the architecture checkpoint) is applicable when either source touches any of these contract surfaces:

- pages or routes;
- external APIs or DTOs;
- persistence models or schema;
- cross-module seams or public read models;
- the orchestration layer or new modules and dependencies;
- shared components used across entry points.

Track B triggers more readily than Safety: when uncertain, treat it as applicable. A non-empty `assessment.surfaces` in `package.yaml` always makes Track B applicable. Keywords are discovery cues, not sufficient evidence by themselves. Record the matched surface and the diff or contract fact that makes it applicable.

Apply the same rule in `initial` and `terminal-final`. For `terminal-final`, the parent must record Track B applicability and its basis in the ledger and `terminal_summary`; an applicable Track B omitted from the round makes coverage `INCOMPLETE`.

## Cross-ticket topic review

After all Ticket-level reviews and before package `terminal-final`, the controller may open a topic review for seams or shared themes: one business fact changed by multiple write paths, write entries competing for the same lock, or one Ticket's output feeding another with potentially different semantics. This is optional and adds no Gate. Create one ledger per topic with `review_ledger.py create --package P --topic "<topic>" --ticket T01 --ticket T02` and the usual base/head. Full-scope rounds use `topic`, default to Track A, and offer Track C and Safety as alternatives. Plan and finding-closure work as usual. A complete topic group is converged without a fresh confirmation group; export writes supporting review evidence for each Ticket.

## Review phase

Record one phase separately from the review mode:

- `initial`: run the complete applicable topology selected above.
- `finding-closure`: dispatch one independent `reviewer` leaf for all named findings. Use the closure brief and verify only named findings; do not split the closure into code, spec, or Safety tracks.
- `terminal-final`: resolve topology from `terminal_tracks` (Track A/C, not from whatever `initial` or any earlier phase in this ReviewRun selected), include Track B when Track B admission applies, and run the resolved applicable topology on its pinned `HEAD`. For Tracks B, C and Safety, if an earlier `HEAD` in this ReviewRun already has a PASS for that track and the delta from that PASS `HEAD` to this `HEAD` does not satisfy its admission condition, reuse that PASS and skip the track; Track C's admission range is bounded by the Ticket's section-level contract references (the contract sections and implementation surfaces). Whenever skipping, record which PASS `HEAD` is reused and the delta used for the admission decision. After terminal-final, each fix gets a delta review (`finding-closure` or one independent reviewer) appended to `review.terminal_summary.deltaReviews` with `from`, `to`, `artifact`, `verdict`, `reason`, `judgedBy`; a contiguous PASS chain from the last terminal-final `HEAD` to current `HEAD` means terminal coverage covers current `HEAD`. Restart the whole terminal-final or re-walk the Journey from step 1 only when a fix changes boundaries, contract, data model, or is broad — controller judgment; closeout principles live in dev-with-track Verify and Gate.

`terminal-final` applies the Track B admission rule above to the Track B architecture checkpoint ([Track B Architecture Brief](subagent-briefs.md#track-b-architecture-brief)); the ledger and `terminal_summary` record whether it applies and the basis.

A finding-closure result closes only its named findings. It cannot stand in for the terminal-final review. If a closure fix changes the diff or contract facts, refresh the single closure review brief before dispatch. The terminal verdict uses the latest terminal-final result plus its PASS `deltaReviews` chain to the current `HEAD`.

Completion criterion: every dispatch records its phase and resolved reviewer leaf; terminal completion has one complete applicable-topology result plus a PASS `deltaReviews` chain from that `HEAD` to current `HEAD` (closeout principles in dev-with-track Verify and Gate).

## Parallel terminal entry

For `terminal-final`, Tracks A/C/D (and Track B when admitted) can run in parallel through `python <plugin-root>/scripts/review/codex_round.py --package <package> --run <id> --base <commit> --prompt-file <f> (--new | --sessions A,C,D) --model <m> --effort <e>`. In `<f>`, write the common part first, then one section per track headed by a line `## Track A` / `## Track C` / `## Track D` (add `## Track B` when selected); each session receives only the common part plus its own section. The script rejects missing sections before launch, validates the four-line report headers, writes each report into the current Attempt's package-external review directory, and prints a `review.terminal_summary` fact ready for `trail append` (artifact as `review-home:<relative path>`). Raw codex output is saved as `<run>-track-<x>.raw.md`; `--new` also prints `sessions: A=<id>,C=<id>,...` and writes `<run>-sessions.json` for a later `--sessions`.

## Review group continuation

A review group owns the findings it raises and keeps reviewing until the same group has verified each fix. In ordinary and terminal reviews a fresh group then confirms; a complete topic group converges without a fresh confirmation group. The ordered state table in `plugin-marketplace/plugins/impl-package/skills/impl-package/references/review-workflow-state-table.md` is the single source for the next step: `review_rounds.py status` prints `state`, the unique `next` command, and `alternatives` for choices the parent owns. `open`, `record`, `triage` and `export` print the same fields; failures state `<state>: <reason>` and `改正：<command>`.

Principles (everything else is the tables):

- Only user-visible behavior and data safety block. Reviewers are strict by nature: the parent reads each finding as a principal engineer would, and for a feature that is simple from the outside it cuts coarsely near the root instead of adding fine branches, copy or acceptance.
- The same kind of finding a second time: decide whether the requirement can be cut near its root. The second reopen requires `--root-cut shrink` or `--root-cut keep --root-cut-reason "<contract basis>"`; free text is not a decision. A shrink turns the finding into a plan-gap. Pin a Plan-only commit that changes the current Attempt's plan with `triage fixed --commit`, then pass a plan round whose every track reports that exact commit as `reviewed-head`. Only then may the affected Ticket's implementation or fix be dispatched and the finding return to code fixing. The plan commit must descend from the HEAD recorded at shrink; the working plan must match it when the round closes. The PASS remains usable while both HEAD and the working Plan contain the reviewed Plan blob; unrelated source commits are allowed. If the Plan changes while the finding is open, run `triage reopen --id <finding> --root-cut shrink`, pin a new Plan-only commit and pass a new plan round. This reuses the previous reviewed Plan as the baseline, so the new Plan may already have been committed. Dispatch uses the finding's tickets first, then the ReviewRun's tickets; if neither scope is reliable, code dispatch waits within this Attempt only. A legacy free-text declaration must be re-declared as `shrink` or `keep`. A code fix is accepted only with a commit descended from, and different from, the HEAD observed when the matching plan round closed. The same kind of leak across groups still needs the controller's judgment.
- The plan comes before code. A plan gap is never dispatched together with code fixes: revise the plan, pass a plan round, then fix code.
- When direction changes mid-flight, interrupt the running session and confirm it received the change before going on.

### Group states

| State | Holds when | Event → action / command |
| --- | --- | --- |
| `plan-open` | a plan round is open, or no plan round has passed yet, or a plan-gap is not yet verified | `open --phase plan --track …`, `record` each track (the last record closes the round; `close` stays idempotent). PASS → `plan-pass`, and the close verifies `fixed` plan-gaps recorded before the round opened. For a shrink, only the matching PASS returns the finding to `open` code fixing; a mismatched report leaves the plan-gap `fixed` for another plan round. Not PASS → `triage add`, revise the plan, `triage fixed --commit <plan commit>` before the next plan round opens. Each `open` from the third plan round since the last PASS warns (no block): check for local detail and for a root cut |
| `plan-pass` | a plan round passed, no code round yet, no open plan-gap | `open --phase initial …` → `code-open`. A group without a plan starts here |
| `code-open` | a code round is open | `record --report …` each track (the report header supplies verdict/track; optional `--verdict`/`--track` must agree); the last record closes the round → `code-closed` |
| `code-closed` | the latest round is closed and the group is not converged | `triage add --candidate N --severity …` for each accepted candidate from the report `## Findings` index (no index → manual `--summary`), or one `triage done --reason …` for candidates that do not hold; `--source plan-gap` → `plan-open`; `impl-drift` → the implementer fixes, `triage fixed --commit`. Next round `只核实关闭`: `triage verify` or `triage reopen`. **Group complete** = every finding verified or downgraded and the latest round raised no new design-type finding → `open --group <new> --succeeds <this>` for a fresh group |
| `converged` | the group is complete, follows a complete group, and raised no design-type finding itself | stop |

Once the group's code round is closed, Ticket review evidence comes from the round record, not from hand-written fields: `export --ledger <ledger> --apply` writes the chain-tail group's records through the existing `evidence add` batch (artifact `review-home:<relative>`, `reviewGroup`/`reviewRound`/revision identify one export, so repeating it is idempotent); `export --ledger <ledger>` only previews `records`. It succeeds once the group is `converged` — including the fresh-group confirmation, so a complete first group is not enough — and every closed non-PASS full-scope code round on the chain has a triage record (a finding, a `triage done --reason`, or a later same-phase PASS). Before that it refuses with the reason and the correcting command. External report artifacts are registered as `review-home:<relative>`; state never stores an absolute path. A group name belongs to one ledger in one review directory: `open` refuses a name used by another ledger there; continue in the original ledger. `--succeeds` accepts only a group of the same ledger. `open --succeeds` refuses while the replaced group still has an untriaged FAIL round.

A group runs at most 5 code rounds: once it has used them and is still incomplete, `status` prints `capReached`, `open` refuses, and `open --group <new> --succeeds <this>` moves the unresolved findings to the new group. A complete group is not proof. The fresh group (new leaves, no prior sessions, full scope) either raises nothing important and converges, or raises design-type findings, owns them, completes, and is followed by another fresh group. There is no total round cap across groups; three fresh groups in a row without convergence make `open` warn: cut the requirement near its root, or ask the Owner.

### Finding states

| State | Set by | Next |
| --- | --- | --- |
| `open` | `triage add --candidate N --severity P0\|P1\|P2` (source and track come from the round and report header; a plan round defaults `plan-gap`), or a manual `triage add --summary … --severity … [--source …] [--class …] [--track …] [--ticket <id>]`, or `triage reopen`. A wrong source/class/severity/track is corrected with `triage reclassify --id <id> --source …\|--class …\|--severity …\|--track …`, not by editing `rounds.json` | the original implementer fixes, resumed: `triage fixed --commit`. The parent fixes control-type findings itself with `--self-verified` (→ `verified`). Candidates the parent rejects are closed with one `triage done --reason …` |
| `fixed` | `triage fixed` | the same group's next round: `triage verify` (round defaults to the group's latest closed round), or `triage reopen` back to `open` (the second reopen needs `--root-cut shrink` or `--root-cut keep --root-cut-reason "<contract basis>"`) |
| `verified` | `triage verify`, `--self-verified`, or a passing plan round for a plan-gap | closed |
| `downgraded` | `triage downgrade --reason "<why>"`, parent only | backlog; no longer blocks. P2 is not downgraded by default: fix it in passing when it costs almost nothing, downgrade only the P2 that cannot be fixed in passing |

### Dispatch rules

- **Plan round**: only the relevant tracks. A rule-wording plan goes to Track C alone; add Safety when it touches permissions, concurrency or data ownership.
- **Verification round**: tracks follow the fix scope. A narrow fix opens only the track that raised the finding; the other tracks keep their previous PASS (note it in the ledger).
- **Round brief**: the first line says `重新分析` (review the fixed input again) or `只核实关闭` (only check that the findings marked `fixed` are closed), and lists fixed items and registered backlog so they are not reported again. A `只核实关闭` PASS is not convergence.
- **Fix**: the original implementer fixes, resumed. The brief names the rule behavior as the basis; test names carry the rule-case ID; the receipt ends with a rule → test table. Design-type fixes change the plan document first.
- **Class**: design-type (behavior, data, permissions, pay calculation, contract) or control-type (commands, gate order, evidence registration, wording); the parent judges severity and class and does not copy the reviewer's rating.
- **Fresh group brief**: always carries the ruled boundaries and root-cut classes ([Fresh-Group Addendum](subagent-briefs.md#fresh-group-addendum)).
- **Fresh group on a large diff**: reports P0/P1 and the P2 that cost almost nothing to fix; the remaining P2 go to the backlog and the journey walkthrough covers them.

Completion criterion: the ledger explains every group completion, fresh-group handover and downgrade, and the evidence/classification that caused it. Incomplete, timeout, `PARTIAL`, `UNCERTAIN`, or an evidence gap never counts toward completion. `N rounds` and `Closure verification` run their fixed rounds and do not track convergence.
