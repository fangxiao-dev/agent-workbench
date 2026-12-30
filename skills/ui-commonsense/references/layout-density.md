# Layout And Density Commonsense

Use this reference when UI feels too sparse, too cramped, visually unbalanced, or hard to scan.

## Core Principles

- Operations/admin UI should be dense but readable. Large decorative whitespace slows repeated work.
- Layout should reflect content shape. Short labels, numbers, action buttons, and free-text notes should not all receive equal-width columns.
- Keep related controls close together. The user should not have to scan across a wide blank area to understand what a button affects.
- Prefer compact rows for repeated operational items. Use cards only when each repeated item is truly independent.
- Do not stretch content vertically just because the parent has available height. Peer cards in one row are the exception: equal height, tops aligned.
- Dense operational rows should look intentional even when there is only one item; a single row should not inflate into a large card-like panel.

## Common Defects

- Equal-width grid columns where numbers and actions waste space.
- Read-only numbers that visually sit above or below nearby inputs.
- Huge empty panels used to “fill” a dashboard column.
- Summary cards with mostly blank content.
- Empty states that dominate the page more than real data would.
- A note field or secondary control taking more visual priority than the primary workflow.
- Artificial row height from fixed `min-height`, `1fr` spacer tracks, or empty filler elements used to force alignment.
- Adding broad `overflow-x-auto` or scroll containers to a shared shell to hide one page's wide table. This can break sticky headers, sidebars, overlays, focus containment, and viewport-specific verification.
- Filter/tool/action grids with fixed desktop columns that push buttons or selects outside the card at medium widths.
- Short page-level controls stacked one per row (a view switcher, then a date/period navigator in its own card, then a title) while the right side of each row stays empty.
- A page-wide filter (such as the period) placed beside the tabs, so it reads as belonging to one tab.
- Short metadata split across several lines under a title ("2 people in this store" / "data as of 01.01.2027").

## Fix Patterns

- Use explicit grid tracks, e.g. narrow supplier/action columns, medium numeric columns, flexible note/content columns.
- Align comparable values with `flex h-[input-height] items-center` or equivalent.
- For dense table rows, prefer table-cell vertical alignment, shared control heights, or explicit grid tracks over fixed row `min-height` and spacer rows.
- Convert tall cards to horizontal metric rows when users only need quick comparison.
- Remove section wrappers that do not add grouping meaning.
- Use row dividers instead of separate cards when list items belong to one continuous set.
- Scope overflow fixes to the content that is actually wide. For example, wrap a business table or row group locally instead of placing horizontal scrolling on the admin shell, page root, sticky header ancestor, or navigation container.
- Use one toolbar row with navigation (tabs, view switcher) on the left and controls on the right. Filters that apply to the whole page, such as the period navigator (‹ period › back-to-today), belong to the control side. All controls share one height, with no separate card around them; let the row wrap on narrow screens. Apply the same layout to every view mode (day/week/month).
- Join short metadata into one muted line with a separator, e.g. `2 people · data as of 01.01.2027`.
- For toolbar and filter forms, use responsive wrapping first: let inputs form 1-2 columns before wide desktop, keep action buttons `min-w-0`, and only switch to dense fixed tracks when the viewport can actually contain them.

## Entry Cards

A card that leads into a module holds its title, the main entry, and the status the user needs now.

- The title names the card; add no small category tag that repeats it.
- With no content, the card shows only what can be used: no reserved empty area, no disabled button.
- Cards in one row share height and align their content to the top. Elements with the same role (title, secondary row, tabs, input area, main button) line up across the cards: same top, same height, same left inset. A longer title, a wrapped label or a missing optional control in one card must not shift the others.
- Fix leftover whitespace by changing the layout, not by adding placeholders.
- When permissions leave only one or two cards, keep the normal card width, aligned left, instead of stretching across the page.

## Checks

- Can the user scan the important values in one horizontal pass?
- Is any short control or metadata line alone on its own row while that row is mostly empty to the right?
- Are actions close to the fields they save or affect?
- Does the layout still look intentional when only one row/item exists?
- Is any large blank region caused by flex/grid stretching rather than real content?
- Is alignment achieved by real control geometry rather than invisible spacers or arbitrary minimum heights?
- For sibling cards, do same-role elements match in top and height? Measure with `getBoundingClientRect` in every shipped language and at a narrow and a wide desktop width; a glance misses offsets of a few pixels.
- If horizontal scroll exists, is it owned by the specific table/list that needs it rather than a shared shell ancestor?
