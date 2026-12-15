# Target-led migration

**Signal:** A new requirement would add another workaround, or the transition risks making an intermediate design permanent.

Describe the simplest end state that would serve the new and existing user needs if they had been designed together. Work backward to the smallest safe change or sequence of independently verifiable steps. For each intermediate step, name the existing behavior it preserves and the condition for removing anything temporary.

**Typical risk:** A temporary compatibility layer becomes a second owner, or a clean-looking end state drops behavior users already rely on.

**Exception:** A small local change can be the right target. Keep a transition stage only when a real data, deployment, or compatibility constraint requires it; link to [Interface migration](interface-migration.md) when existing consumers control the cutover.
