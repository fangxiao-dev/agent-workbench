# Architecture Disciplines

Use this index from Architecture, Decision, or Spec. Match the user's named principle or an observed signal, then open only that reference. In Decision, surface implications for direction; in Spec, turn agreed behavior into the existing contract; in Architecture, use the result to compare designs or substantiate a finding.

| Principle | Read when |
| --- | --- |
| [Boundary](boundary.md) | Data, authority, or errors cross a trust boundary. |
| [Hidden state](#hidden-state) | Entry points allow different actions on what might be the same business object. |
| [Types and state](types-and-state.md) | Data shapes accept impossible combinations or leave variants unhandled. |
| [Idempotency and recovery](idempotency-and-recovery.md) | Retrying or resuming a change can duplicate effects or leave partial results. |
| [Interface migration](interface-migration.md) | A new contract replaces an interface with existing callers. |
| [Shared state](shared-state.md) | Multiple actors can write the same record, file, or other resource. |
| [Reader load](#reader-load) | Users or maintainers must reconcile competing names, paths, or implicit rules. |
| [Target-led migration](target-led-migration.md) | A new requirement calls for reshaping an existing design or planning a staged transition. |

## Hidden state

Read [Hidden state and business objects](hidden-state.md).

## Reader load

Read [Minimize reader load](reader-load.md).

These lenses inform the current task; report the concrete path or scenario, what it shows, and the implication for the design or finding. Use the calling workflow's evidence and output contract.

Methods adapted from the [pstack principles](https://github.com/cursor/plugins/tree/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/skills) ([MIT](https://github.com/cursor/plugins/blob/67f6abcbeaa4b549c30f7fd7074424b3f747dcab/pstack/LICENSE)).
