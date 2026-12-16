# Handoff Status and Owner Output

Read this reference when reporting a Decision/Spec result or handing an aligned package forward. Derive the exact status below first. Lead directly with scope, completed phase, remaining owner decisions, whether the package is closed, and whether implementation planning can start. Do not open with paths or revisions.

Derive one exact status from recorded Gate facts (`decision.md` 的 Decision 门、`package.yaml` 的 `specGate`、有 state 时 `state.json` 的 `attemptHistory[].gate`) and downstream closure evidence:

- `Decision blocked: investigation pending`: Decision is `BLOCKED` and the blocker is an unfinished permitted or authorization-pending investigation.
- `Decision blocked: owner decision pending`: Decision is `BLOCKED` and the blocker is an owner choice rather than investigation.
- `Decision passed / ready for Spec`: Decision is `PASSED` and Spec has not yet been created or checked against the selected direction. After a decision-only change in direction, a prior Spec PASS that covers the old direction does not make the current change ready for planning.
- `Spec blocked: contract or owner decision pending`: `package.yaml` 的 `specGate.status` 为 `blocked`; name the exact missing contract, evidence, or owner decision and do not hand off to planning.
- `ready for implementation planning`: Decision and Spec are `PASSED`, with no recorded downstream package-closure evidence gap.
- `implementation may proceed, package closure evidence pending`: Decision and Spec are `PASSED`, and downstream records explicitly name implementation, verification, backfill, or merge evidence that remains open.

仅一个 Gate 通过不足以进入 planning；每个 `BLOCKED` 结果都要带 exact gap、owner decision 或 investigation 与恢复入口。

Do not infer downstream closure pending merely because it was not checked. Decision/Spec Gate result records in `decision.md` / `package.yaml` / state must agree with each other. After writes, include topic slug, package ID/path, current file paths (`decision.md`、`spec.md`、`package.yaml`、`acceptance.yaml`、存在时的 `contract-design.yaml`)、`assessment.decision` 触发事实、`contractDesign.disposition`、gate results and evidence location, changed `execution-findings.yaml` only if appended, and remaining owner decisions. When `contract-design.yaml` exists, report it as precise contract under the same Spec contract rather than as another approved artifact. Do not require owners to read JSON. When Grill ran, name its temporary discussion record and summarize its outcomes.
