# Idempotency and recovery

**Signal:** A command, background job, or external effect can be replayed, delivered twice, or interrupted between writes.

Define what makes two attempts the same business action and what result a replay gets. Trace interruption before and after each durable or external effect, especially a timeout after the effect may already have succeeded. Find the durable evidence a retry can use to recognize completion, resume safely, or reconcile leftovers. Name who cleans up and how uncertain outcomes become visible.

**Typical risk:** Duplicate state or external effects, a stranded claim/lock, or a retry that treats a partial run as complete.

**Exception:** Distinct business actions must remain distinct. Where a provider cannot confirm or deduplicate an uncertain effect, use supported reconciliation or a manual recovery path instead of promising safe blind replay.
