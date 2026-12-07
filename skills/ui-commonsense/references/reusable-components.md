# Reusable Components Commonsense

Use this reference before adding UI that looks like a reusable control, feedback pattern, or repeated admin interaction.

## Discovery Flow

1. Check `@kaispan/ui` (`packages/ui/src/index.ts` and `packages/ui/src/styles/tokens.css`) for shared primitives and semantic Tailwind tokens.
2. Read `docs/system-knowledge/ui-component-inventory.md`.
3. Search the codebase with concrete behavior keywords and likely component names.
4. Prefer an existing component when it covers about 80% of the interaction, accessibility, and visual-state needs.
5. If reusing would require domain-specific behavior, add a small wrapper instead of duplicating the primitive.
6. If you do not reuse an existing component, record the reason in the implementation summary.

## Keyword Map

- `async submit`, `loading button`, `pending action`, `primary/secondary button` -> `Button` from `@kaispan/ui` (supports `loading` and `loadingLabel`)
- `card`, `panel`, `section container` -> `Card`, `CardHeader`, `CardContent`, `CardFooter` from `@kaispan/ui`
- `status badge`, `state pill`, `review status` -> `Badge` from `@kaispan/ui` or a thin business wrapper around it
- `class merge`, `conditional tailwind classes` -> `cn` from `@kaispan/ui`
- `file upload`, `dropzone` -> `FileDropzone` from `@kaispan/ui` or `OfficeDropZone`
- `right drawer`, `side panel` -> `SideDrawer` from `@kaispan/ui`
- `segmented tabs`, `view switch` -> `SegmentedTabs` from `@kaispan/ui`
- `toast`, `non-blocking result notice` -> `SuccessToast` from `@kaispan/ui`
- `combobox`, `suggest input` -> `SuggestInput` from `@kaispan/ui`
- `toggle`, `switch` -> `Switch` from `@kaispan/ui`
- `language switch`, `locale select` -> `LocaleSwitcher` (app-local in `apps/web` or `apps/tax-web`)
- `month picker` -> `LocalizedMonthInput` (`apps/web/components/i18n/localized-month-input.tsx`)
- `unavailable feature button` -> `UnavailableAction` (`apps/tax-web/components/ui/unavailable-action.tsx`)

## Checks

- Does a component inventory entry already describe this behavior?
- Is the behavior generic enough to reuse directly?
- Would a thin business wrapper preserve reuse while keeping domain copy and rules local?
- Are success and failure states handled consistently with existing admin surfaces?
- Does the component already solve accessibility or timing details, such as focus, loading width, auto-dismiss, or persistent errors?

## Common Defects

- Rebuilding one-off success/failure messages when `AdminInlineActionResult` already encodes success auto-dismiss and persistent failures.
- Creating custom loading button states that shift layout or hide accessible pending copy.
- Copying table, badge, dialog, or combobox markup without checking the inventory.
- Extracting a component too early when the behavior is still domain-specific and only used once.

## When The Library Lacks A Component

Bring in a mature component (for example from shadcn) when the need arises, and adapt only its styling through design tokens: color, radius, font size, control height, spacing. Its interaction and structure stay as shipped: use its existing variants, and use it in place of a hand-written substitute.
