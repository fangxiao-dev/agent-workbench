# Inline Feedback And Confirmation

Use this reference when a form or detail page shows validation problems, derived values, undo, confirmation dialogs, or view switches, or when a design is about to ask the user for an extra button, step, or confirmation.

## Core Principles

- Show problems where and when they happen, not only after submit.
- Tell the user only what is actually true for this object right now.
- Values the user cannot see or edit must never block them.
- Reuse controls the page already has before inventing a new one.

## Rules

- **Default safely instead of adding a step.** When the system can resolve something without hiding a real error, do it and show one non-blocking notice saying what changed (e.g. round line amounts to cents only when the original values already reconcile). Do not add a button or a step that asks the user to do it.
- **Confirm a system choice only when it is really uncertain, and finish in the dialog.** When the system cannot safely decide for the user, open a dialog with its best choice prefilled; the user can change the choice there and complete the original action without going back to the page. A choice the system is sure of needs no such dialog; an action with a real consequence is still confirmed (below).
- **Ask once.** Remember the user's choice so the same question about the same thing does not come back while the facts it rested on are unchanged.
- **Inline first, confirm on consequence.** List problems next to the action while the user edits; change the action label to reflect the state (e.g. "提交" → "带问题提交"). If the action has a consequence the user should accept, confirm once in a dialog that repeats the same list. Both, not either.
- **Derived values update on edit.** When a value follows from a simple formula (tax = net × rate), recompute it as the user types and persist on save/submit. Do not add a "recalculate" button.
- **Independent checks stay independent.** Two signals that share a location each follow their own condition. Example: "此行不平" depends only on whether amounts match; "撤回修改" depends only on whether the row differs from the source. Never gate one on the other.
- **Undo restores the original source value.** Per-row undo returns that row to the recognized/original value, not to the last save, and only that row changes.
- **Dialogs state real consequences only.** List what will actually happen to this object (e.g. "已与 1 笔流水匹配，撤回后取消匹配"); omit cases that do not apply. The data must already be on the page so the dialog opens instantly; the server re-checks on confirm and, if state changed, the dialog refreshes with a plain-language note ("这张票刚刚有变化，请看一下最新情况再确认").
- **Short, parallel copy.** Use "项目：字段 当前值 ≠ 应有值". No row numbers, no explanatory paragraphs, no fingerprints or error codes in user-facing text.
- **A view is a view.** When the user switches a filter basis (e.g. 上传时间 / 归属时间), everything on the page follows it — lists, badges, counts — with no per-category exceptions. Actions that do not make sense in that view are disabled with the reason beside the button on the same line; the reason must not push the button or shift layout.
- **Switches reuse the page's existing segmented control.** Two equal options = one outlined container, active segment filled (same style as the page's top-level tab switch). Do not use an on/off toggle for two equal options, and do not use a bordered text box as a toggle.

## Common Defects

- A button the user must click for a fix the system could safely apply itself.
- The user is asked to verify a choice the system is sure of.
- An uncertainty dialog that only says to go back and fix it on the page.
- The same question returns although the user answered it and nothing changed.
- A row still says "此行不平" after the user fixed the visible value, because a hidden derived value was locked.
- An undo link only appears when a warning is present.
- A confirmation dialog enumerates every theoretical consequence.
- A dialog waits on a network request before it can open.
- A disabled-reason line wraps under the button and pushes it up.
- An on/off switch used for "A or B", leaving it unclear which side is active.

## Checks

- Run a safely resolvable case: does it finish with no extra click and one notice?
- Run a certain system choice and an uncertain one, both without other consequences: does only the uncertain one open a dialog, and can it be corrected and completed there?
- Repeat the answered case unchanged: does the question stay away?
- Edit a value: do derived values, the inline problem list, and the action label update immediately?
- Fix the problem: do the list and the warning disappear without another click?
- Open the confirmation: does it open instantly and list only applicable consequences?
- Switch the view: do counts, badges, and disabled states all follow, with layout unchanged?
