# Types and state

**Signal:** Identifiers with the same primitive are easy to swap, multiple flags encode one lifecycle, or callers guess which fields belong to which variant.

Ask which combinations are valid and which actions each variant admits. Use semantic types or a tagged shape where it prevents a real mix-up; handle closed sets exhaustively and derive a shared type from its authoritative schema when possible. Parse untrusted values before treating them as domain values.

**Typical risk:** A value is treated as valid because it satisfies a static type, while impossible combinations or an unknown variant still reach the write path.

**Exception:** Keep simple shapes where they already express the invariant. Runtime checks remain necessary for guarantees the type system cannot prove, such as a current permission or an atomic transition.
