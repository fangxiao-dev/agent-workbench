# Hidden state and business objects

**Signal:** Different pages, actions or systems talk about the same thing with different names; flags, exceptions or permitted actions are growing.

1. Identify the business object and its stable identity. Trace each affected entry to check whether it acts on that same object, a related object, or only a projection.
2. Compare representative contexts: what can the user do, what does the system actually allow, and what result does the user see? Separate lifecycle state from external conditions (such as permissions or time), derived facts and display labels. Different behavior is a clue, not proof of a new persistent state.
3. For each meaningful transition, name the trigger, before/after state, rule and state owners, and failure/recovery behavior. Look for an equivalent action handled differently across entries and for facts that must change together.

**Typical risk:** Fixing one entry leaves the others inconsistent; a display flag becomes a second owner; retry or cancellation is inferred from a label instead of the authoritative state.

**Depth:** Write a state diagram, action table or invariant only if it exposes a material transition or trade-off; otherwise keep a brief object/behavior note. Decision uses this to discover direction-changing consequences, Spec owns the formal behavior and acceptance contract, and review checks the evidence for omissions or contradictions.
