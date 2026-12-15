# Minimize reader load

**Signal:** To finish a task or explain one value, a user has to learn multiple labels, entries or implicit rules, or a maintainer has to reconstruct state across callers.

Walk one representative task from the user's side: where would they start, what do they need to remember, and can they predict what happens next? Then trace where a caller gets the result and where a maintainer looks to learn why it can change. Identify concrete detours and facts that must be held in mind. Prefer one vocabulary, one owner per rule or state, and an interface that answers the caller's question without requiring it to reconstruct the result.

**Typical risk:** Identical work looks different across roles or surfaces; a pass-through layer hides the owner; copied flags drift while each caller thinks its copy is authoritative.

**Exception:** Keep boundaries that make permissions, responsibilities, security or recovery explicit. Cut the avoidable detour or duplicate state, not the boundary that protects the behavior.
