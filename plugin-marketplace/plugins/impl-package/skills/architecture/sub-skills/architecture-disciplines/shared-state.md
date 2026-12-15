# Shared state

**Signal:** Concurrent actors write the same object or coordinate through a shared mutable store.

First ask whether they are publishing independent facts. If so, separate writes by actor or key and combine them at the read boundary. If the business invariant truly requires one joint state, name the owner, invariant and atomic write or coordination mechanism; trace conflicting writes and failed or stale attempts through it.

**Typical risk:** Independent fields in one shared record still race on read-modify-write, or processing etiquette gets mistaken for a concurrency guarantee.

**Exception:** Keep a shared target where the invariant needs it (for example, one allocation from finite stock); separation cannot replace atomic enforcement.
