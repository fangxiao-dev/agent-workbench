# Interface migration

**Signal:** An endpoint, type, or other contract is being replaced while old consumers may still use it.

List actual callers, generated clients, and independently deployed or external consumers. What compatibility was promised, and when can each caller switch? For a coordinated internal cutover, move callers and contract assertions together, then remove the obsolete path when the old references are gone.

**Typical risk:** An overlooked caller breaks, or two live implementations silently disagree after the migration.

**Exception:** When external commitments or deployment skew require overlap, state the compatibility window, how behavior stays consistent, and the evidence required before retirement.
