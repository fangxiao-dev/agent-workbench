---
name: review-architecture
description: "Design architecture for a change, review a design or implementation (foundation/large PR, system audit, or package checkpoint), or examine a named architecture principle."
metadata:
  tags: architecture, layered-audit, platform-foundation, saas, tenant-isolation, PR-review, production-readiness
  platforms: Claude, Codex, Gemini
---

# Architecture

Choose the mode by the requested result:

| Mode | Result | Read |
| --- | --- | --- |
| `design` | Propose the shape of a change and explain the trade-offs | [Design](references/design.md) |
| `review` | Judge an existing design, implementation, or system against evidence | [Review](references/review.md) |

A **package design checkpoint** reviews an existing proposal: select `review`, not `design`. An assigned terminal Track B also selects `review`, with the parent-supplied scope and leaf report contract.

For a **named principle** (e.g. `/impl-package:review-architecture review hidden-state`) or when a concrete design/audit question needs a lens, open the [architecture-disciplines index](sub-skills/architecture-disciplines/SUB-SKILL.md) and read only the matching principle. For a standalone principle check, keep the answer scoped to that lens; a principle is not a new gate and never substitutes for an assigned review contract.
