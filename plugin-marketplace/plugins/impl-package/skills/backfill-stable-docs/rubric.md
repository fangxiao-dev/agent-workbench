# Backfill Stable Docs Rubric

## Confirmed preferences

- Audit and the verifier are read-only. Apply records exact approved item IDs, including a uniquely resolved explicit batch approval of the unchanged report. The caller may repair this apply's mechanical errors within the same authorization and verify again.
- A direct “回刷” request or explicit Knowledge Manager invocation authorizes the Manager main thread to apply non-destructive candidates audited from that named source; peer workers remain `audit-only` and cannot inherit or consume apply authority. Destructive changes or semantic conflicts still require a separate Owner decision.
- Gate and current package schema enable automatic discovery but are not prerequisites for manual audit of a user-specified completed source.
- Configuration and evidence use explicit repository-relative paths.
- Git commit IDs provide the only version boundary.
- Gate record in state keeps the current verdict; Git keeps history.
- Scripts enumerate evidence but do not decide durable truth.

## Superseded preferences

- Earlier format migration, binding and audit-only state are retired.
