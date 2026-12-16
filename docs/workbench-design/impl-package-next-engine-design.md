# 阶段三：合并"下一步"引擎设计

本设计把 dev-loop 的 `status`/`view` 与 situation 合成一个下一步引擎，并把派发准入、Gate 共享事实这类硬边界从 situation 中移出。前置条件：阶段二（3.7 结构化格式，L0–L6）已全部落地，所有包内事实经 `impl_package_runtime/package_model.load()` 读取。

## 1. 合并后的形态

### 2.1 一个引擎、一个入口

- 引擎放进插件：`scripts/impl_package_runtime/next_engine/`（包），由 `impl_package_state.py status --package <pkg> [--json]` 暴露。插件自包含，hooks 不依赖仓库里独立 skill 的路径。
- `skills/dev-loop/scripts/dev_loop.py` 保留 `status`、`view`、`diagram` 三个命令，`status` 和 `view` 改为调用插件引擎（与现在 `facts.py` 定位插件的方式相同），不再自己推导。dev-loop 的模式一（普通任务）与 SKILL 入口不变。
- 删除 `situation.py render/check/print-table` CLI。

### 2.2 输出结构（`status --json`）

```json
{
  "formatVersion": "3.7",
  "package": "<repo-relative>",
  "attempt": "<id>",
  "head": "<sha>",
  "blocking": [{"id": "state-missing|terminal-frozen", "reason": "...", "fix": "<command>"}],
  "stages": [{"id": "intake|tickets|final-review|final-verify|gate|closeout", "status": "done|active|pending|blocked|attention", "reason": "..."}],
  "next": {"id": "...", "subject": "...", "command": "...", "skill": "...", "important": true, "reason": "..."},
  "alternatives": [{"id": "...", "subject": "...", "command": "...", "reason": "..."}],
  "reminders": [{"id": "walking-skeleton-overdue|...", "subject": "...", "text": "..."}],
  "tickets": [...], "inFlight": [...], "agents": [...], "reviews": [...], "warnings": [...]
}
```

- `blocking` 非空时 `next` 只能是解除阻断的命令，`alternatives` 为空。
- `stages`、`tickets`、`inFlight`、`agents`、`reviews` 沿用 dev-loop 现有字段语义，看板 `board.html` 只需按新键名改读取路径。
- 读取失败一律失败关闭：对应阶段 `attention` 并写原因（沿用阶段一 dev-loop 的修复口径）。

### 2.3 剩余 5 条处境写成代码规则

`situations.yaml`、`protocols.json`、表加载与校验（`situation_runtime/table.py`）、`WHEN_PARSERS` 机制全部删除。理由：只剩 5 条规则，表驱动的优先级、覆盖合并、`check` 校验与文档生成的维护成本高于直接读代码；规则本身各有 3–10 行判断。

| 规则 | 归属 | 输出 |
| --- | --- | --- |
| `state-missing` | 全局阻断 | `blocking`，`fix` 为 `package validate` / `package init` |
| `terminal-frozen` | 全局阻断 | `blocking`，提示 Attempt 已冻结、新工作走 patch Attempt |
| `multiple-ready-tickets` | 动作 | `next` 为派发首个 ready Ticket，其余 ready Ticket 入 `alternatives` |
| `no-carrier` | 动作 | PENDING Ticket 无调查载体时给 `dispatch-investigate` |
| `walking-skeleton-overdue` | 提醒 | `reminders`，并在 Gate 汇总中列出 |

规则集中在 `next_engine/rules.py`，每条一个函数加一条测试。

## 2. 硬边界的归属

硬边界不属于"下一步建议"，移进 runtime，由写命令和 hook 直接调用：

| 新模块 | 迁入内容（来源） | 调用方 |
| --- | --- | --- |
| `impl_package_runtime/admission.py` | `dispatch_admission`、`RETIRED_ACTION_MODES`、`_dispatch_is_running`、`FACT_KEYS`、`LEGACY_FACT_KEYS`、`REVIEW_PHASES`、`REVIEW_TRACKS` 及其 `*_VALUES`、`describe_unknown_fact_keys`、`ValidationResult`（来自 `situation_runtime/projection.py`、`config.py`、`events.py`、`models.py`） | `cmd_trail`（`trail append` 的 dispatch 准入）、`hooks/dispatch_guard.py`（PreToolUse）、`dispatch_audit.py`、`next_engine`（判断哪些候选可派） |
| `impl_package_runtime/evidence_facts.py` | `evidence_record_valid`、`evidence_revision_coverage`、`runtime_changed_files`、`evidence_artifact_base`、`review_home_relative`、`carried_forward_error`（来自 `situation_runtime/evidence.py`） | `acceptance`、`journey_evidence`、`cmd_evidence`、`cmd_freeze`、`evidence_batch`、`impact`、`walkthrough`、`engine` |
| `impl_package_runtime/gate_facts.py` | `terminal_coverage_fact`（含 `architectureApplicable` 条件轨）、`live_package_reference_fact`（来自 `situation_runtime/facts.py`、`package.py`） | `cmd_gate`（gate pass/preflight）、`engine`、`next_engine` |

迁移后 runtime 不再 import `situation`，循环依赖消失。准入、Gate 拒绝条件、evidence 硬校验的逻辑原样搬迁，强度不变，测试随函数迁移。

## 3. 兼容面

| 使用方 | 处理 |
| --- | --- |
| hooks SessionStart（`impl_package_hooks.py` 的 `_render_situation`、capsule 文案） | 改为子进程调 `impl_package_state.py status --package <pkg> --json`，capsule 取 `blocking`、`next`、`stages` 摘要；`projection-complete` 提示的完整读取命令同步改为 `status --json` |
| hooks PreToolUse（`dispatch_guard.py`） | import 改为 `impl_package_runtime.admission`，permit 流程不变 |
| `dispatch_audit.py` | import 改为 `admission` |
| `cmd_trail`、`cmd_gate`、`command_groups`（`situation.main(["render", …])` 的调用改为引擎函数） | import 改为三个新模块 |
| do-review `review_next.review_workflow()` | 引擎直接 import 消费，行为不变 |
| 看板 `view.py` / `board.html` | 数据来自 `status --json`；`view.py` 只负责把 JSON 嵌入模板，键名按 2.2 调整 |
| Codex hooks（`codex-hooks.json`） | SessionStart 同 Claude 改法；Codex 的 PreToolUse 只拦 state 直改，不受影响 |
| skill 文档 | `dev-with-track` 的 Restore 与 Runtime Protocol、`dev-loop/SKILL.md` 模式二、`impl-package/SKILL.md` 中提到 `situation.py render` 的位置改为 `status` |
