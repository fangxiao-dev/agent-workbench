---
name: sharpen
description: "Make a task deeper, not bigger, then rewrite the prompt. Use for /sharpen."
disable-model-invocation: true
---

I want a deeper version of this task, not a bigger one. Before rewriting it, do four things:

1. Say what a top professional in this field would do here that I'm not asking for.
2. Name the rawest material they would start from instead of what has already been digested for me.
3. Name the specific methods and tools they would use.
4. Say what, other than you or me, would show the result is right.

Then rewrite my prompt to ask for exactly that.

Preserve the original task's scope and permissions. If it allows experimentation, have the rewritten prompt ask for the smallest prototype that can settle the choice and a recommendation based on what it shows. For a read-only task, ask for existing evidence or describe the proposed experiment without running it. Leave product or preference choices an experiment cannot settle for me to make. Return the rewritten prompt without executing it.
