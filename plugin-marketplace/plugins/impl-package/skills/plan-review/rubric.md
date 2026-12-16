# Plan Review Rubric

## Confirmed preferences

- Preserve only review facts that change the verdict or next action.
- Same-session unchanged candidates need no extra persistence; cross-session reuse names the reviewed Git commit.
- Apply means edit the explicitly accepted files (`plan.yaml`, `tickets/*.yaml`, or upstream contract files) and validate them with `package check-spec` / `package validate`, with Git providing history.
- Report material findings separately from editorial suggestions.
- Escalate to the owner only for genuine product/authority choices.
- [已确认 · 2026-09-07] owning-stage 主 thread 直接应用已接受的业务文档 edits；runtime state 直接通过语义 CLI 更新，dev-with-track 的 Verify and Gate 只承接完成证据边界。

## Superseded preferences

- Earlier audit-heavy review recovery and binding records are retired by the current lightweight workflow.
