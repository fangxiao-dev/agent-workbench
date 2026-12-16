# situation fixture 集

这组 fixture 用于 `tests/test_situation_render.py` 的 `situation.py render` 回归。每个 fixture 的 `expected.json` 是当前保留 situation 表的期望（`selected` 或 `parallel_matches` 为 primary，`other_matches` 为 secondary，`must_not_hit` 断言不得出现）。

- 历史 legacy package 的 3.2/3.4 形状已统一翻译为当前 3.6 输入；业务正文、客户/账号/金额/真实地址均为占位。
- `p0-state-missing` 是缺失 `.impl-package/state.json` 的 fail-closed fixture，故意不放 3.6 state。
- `p1-no-trail` 是没有 `execution/` 的完整 3.6 package，用作无 trail 载体（hooks、projection-drift 等测试）。
- 新 fixture 只需提供保留条目所需的 state、Ticket、trail、Gate 输入，并更新对应 `expected.json`。
