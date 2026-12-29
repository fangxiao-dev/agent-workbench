# Boundary

**Signal:** Input or authority enters from another process, tenant, adapter, or caller with a different trust level.

Trace the first point that can check each fact. Where is raw input parsed into a domain value? Where are identity, authorization, scope and domain invariants enforced? What does the caller get on failure? Keep transport-specific data in the adapter; pass validated, meaningful values to the rule owner.

**Typical risk:** A UI check gets mistaken for enforcement, a worker trusts a caller-supplied scope, or consumers repeat parsing with different failure behavior.

**When to keep another check:** Internal types can carry validated shape, but mutable permissions, concurrent state and invariants at a write boundary may need fresh enforcement. Omit a repeated check only when its guarantee demonstrably still holds at use.
