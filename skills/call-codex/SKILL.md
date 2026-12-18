---
name: call-codex
description: Recommend effective Codex CLI collaboration — resume continuation, streaming isolation, timely prompt adjustment, small-step discipline, fallback probing — and expose a programmatic envelope for downstream executors. This is collaboration guidance, not a thin CLI re-wrap.
---

# call-codex

本 skill 的定位是「**推荐与 codex CLI 更好的合作方式**」，不是「把 CLI 再包一遍」。协作模式全部来自 2026-08-24 fork 会话实测（见各节案例）；`scripts/call_codex.py` 仅保留给需要程序化 envelope 的一次性调用（如 discuss-ledger 的 downstream executor），协作场景一律走原生 CLI。

## 两种起法

同一个 GPT 模型有两种起法,按场合选:

| 起法 | 怎么用 | 续派 |
| --- | --- | --- |
| 原生子代理 | Agent 工具 `subagent_type: magpie-sol-high` / `magpie-sol-medium` / `magpie-terra-high` / `magpie-terra-medium` | `SendMessage` 发给原子代理;写代码的子代理接着在原 worktree 工作 |
| Codex CLI(下文各节) | `codex exec -C <worktree>`,后台进程 | `codex exec resume <session-id>`,必须同时显式传 `-m <model>` 和 `-c 'model_reasoning_effort="<effort>"'`(resume 不继承原会话的模型与强度),并沿用原会话的 cwd 与沙箱 |

## 协作模式

**每次调用都显式指定模型和推理 effort。** 原生 CLI 使用 `-m <model>` 与 `-c 'model_reasoning_effort="<effort>"'`；程序化 wrapper 使用必填参数 `--model <model>` 和 `--effort <effort>`。调用方没有提供任一值时，先询问调用方并暂停派发；不采用 Codex 配置、wrapper 或 agent profile 的默认值。

### 1. 会话模型：exec 一次性 vs resume 续接

- `codex exec <prompt>`：一次性会话。适合短任务、探针、连接验证。
- `codex exec resume <session-id> <新prompt>`：**续接已有会话**，保留 in-context 状态（不用重读全部材料）。
- `codex exec resume --last [prompt]`：恢复最近会话；**并行多个会话时不可靠**（可能恢复到错误的会话），尽量用显式 session id。

**续接边界**：resume 沿用原会话的 cwd 与沙箱，不接受 `-C`/`-s`；续接前先核对两者与本轮一致，不一致时改起新会话。停止旧执行后再续接：确认旧进程已停、检查现场与副作用，用明确 session id 续接；不重复派发，不用旧身份接管不可信状态。

**何时选 resume**：任务中断要续跑；发现方向/范围需要调整而上下文有价值（重新读材料成本高）；想在同一会话里追加指令。

### 2. 及时调整 prompt（发现不对就改，别等）

需要调整任务时按以下步骤续接。

1. watchdog 提醒后核对任务状态，静默或没有提交本身不足以中断。
2. 主控确认需要中断时停止 job，核实进程已退出、写入结果及续接授权。
3. 取 session id：job 输出头部（`session id: <uuid>`），或 `~/.codex/sessions/<yyyy>/<mm>/<dd>/rollout-<ts>-<sessionid>.jsonl`（用文件名时间或内容 prompt 标记 grep 定位）；
4. `codex exec resume <id> -m <model> -c 'model_reasoning_effort="<effort>"' "<调整后的 prompt>"`：明确「继续原任务 + 本次调整点」（如：改小步、换范围、补真实契约）。

案例 B2B：给语义契约但缺真实类型时，worker 正确拒绝猜接口——**不要让它猜**；等上游契约落地（commit）后 resume 带真实类型。

### 3. 流式与上下文隔离

- `codex exec --json`：stdout 为 **JSONL 事件流**（含 `message_delta` 增量）。
- **后台 job 运行即隔离**：输出进 job 的 stdout，主 session 只读尾部，不会污染对话上下文——**不需要为了隔离再包一层 subagent**（除非还要自动重试/解析归纳逻辑）。
- 原生 CLI 后台运行没有静默超时：长时间无新输出不等于失败，主控的 watchdog 只提醒检查，由主控判断等待、要求总结、停止或续接。

### 4. 小步合作纪律（给 worker 的 brief 要求）

- progress-file：每完成一个 bounded 步骤**立即**追加一行（不要最后才写）；主 session 靠它判断死活；
- commit 小步：每步可独立验证即提交，避免巨型未提交变更；
- brief 必备：source_unit、成功条件、禁改路径、文件列表、一条验证命令、禁区、最终 envelope 格式；
- 缺真实接口类型时让 worker 停下报告，不要猜（见案例 B2B）。

### 5. 降级与探针

- subagent/会话卡顿 → `codex exec` 直连（本会话实测：probe 秒级响应）；
- 连接探针：极简 prompt（如 "Reply with exactly: PROBE_OK <cwd>"）验证模型后端连通，区分「连接问题」与「worker 会话问题」。

### 6. review 结果回投原 implementer 会话修复

独立 reviewer（read-only）产出 findings 后，把可归因的修复**回投给原 implementer 的 codex 会话**（它有完整实现上下文，resume 续接比重开 fresh worker 更省）：

```text
reviewer(fresh, read-only) → findings
  → 主 session 分流（哪些 finding 属于该 implementer 的原任务边界）
  → 找原 implementer 的 session id（job 输出 / rollout 文件名）
  → codex exec resume <implementer-session-id> -m <model> -c 'model_reasoning_effort="<effort>"' "<findings 摘要 + 修复要求 + 验证命令 + 禁区 + 返回格式>"
```

resume 的 cwd/沙箱核对与停止后续接边界同 §1。

**适用条件**：
- fix 范围在 implementer 原任务边界内、上下文有显著价值；
- 主 session 已分流并明确每个 finding 的修复目标，implementer 不重新裁决 finding 归属。

**边界（与独立审查纪律共存）**：
- 回投对象是 **implementer**（≠ reviewer）——不违反「reviewer 不替自己关闭 finding」；
- 需要全新视角或原实现方向有根本问题的 finding，仍走 fresh fixer；
- 修复后仍由独立 reviewer 重审（同一 scope），implementer 不得自判 closure。

### 7. 并行的独立任务用独立进程

多个互不依赖的 codex 任务（例如代码、合同、安全三轨只读审阅）**每个起一个后台进程同时跑**，不要在一个循环里依次 `codex exec`（串行会把总耗时叠成各轨之和，也失去中途单独 kill 一轨的能力）。每个进程用 `-o <文件>` 写最终答复，`*> <日志>` 记过程，主 session 只读输出文件：

```powershell
codex exec -C <repo> -s read-only -m <model> -c 'model_reasoning_effort="<effort>"' -o out\code.md "<prompt>" *> logs\code.log
```

每轨照此各起一个后台进程（`run_in_background` / `Start-Process`），日志文件分开；命令显式带上 `-m <model> -c 'model_reasoning_effort="<effort>"'`；进程结束前不重复读日志，只看各自的 `out\*.md`。

## 参数事实表（已实测，codex 0.149.0；★ 行实测于 2026-11-09，codex-cli 0.167.0-alpha.3.2）

| 用法 | 结果 |
| --- | --- |
| 原生 CLI：`-m <model> -c 'model_reasoning_effort="<effort>"'`；wrapper：`--model <model> --effort <effort>` | 显式指定模型与推理强度；每次调用都传两项 |
| `-c 'service_tier="fast"'` | fast tier 有效 |
| `--approve-for-me` | 自动批准（自带 workspace-write 沙箱）；**与 `-s <mode>` 互斥**，不能同用 |
| 默认（无 `-s`） | workspace-write 沙箱 + approval on-request/auto_review（依 `~/.codex/config.toml`） |
| `--enable subagents` / `--enable threads` | 0.149.0 未知 flag（`Unknown feature flag`）；不要依赖 CLI 内建线程，fan-out 走编排层 |
| `--json` | JSONL 事件流（流式） |
| `--skip-git-repo-check` | 跳过 git 仓库检查（只读 review 等场景可用） |
| 只读审查 | `-s read-only`（与 `--approve-for-me` 互斥，二选一） |
| ★ `codex` 的 PATH 解析 | 本机解析为 `C:\Users\Xiao\.local\bin\codex.cmd`；Git Bash 里找不到 codex，要从 PowerShell 调；不再是 Volta shim |
| ★ 模型 id | 口头说的 “sol/high” 指 sol 系列当前最新的模型加 high 强度；具体 id 以 `~/.codex/magpie-desktop-models.json` 为准，文档和 brief 里只写 sol / terra 系列名，不写死版本号 |
| ★ 长 prompt 从 stdin 传 | `Get-Content prompt.md -Raw \| codex exec ... -`（末尾 `-`） |

注：`--enable <feature>` 的合法 feature 名随版本变化，用前先验证；未在本表的行为以 `codex exec --help` 为准。

## 程序化 envelope 用法（保留，供 downstream executor）

`scripts/call_codex.py` 为需要**统一 JSON envelope**（`ok/status/text/usage/exit_code/error`）的一次性调用提供服务（discuss-ledger orchestrator 等下游 executor 依赖该契约）。它是 **ephemeral 一次性通道**（永不 resume）——**协作模式走原生 CLI，不要用 wrapper 包 resume/流式**。

```powershell
python "<repo>\skills\call-codex\scripts\call_codex.py" `
  --cwd "<target-repo>" `
  --prompt-file "<prompt-file>" `
  --timeout-s 1800 `
  --model "<model-id>" `
  --effort "<effort>" `
  --config 'service_tier="fast"' `
  --sandbox read-only `
  --ephemeral `
  --output-schema "<schema.json>"
```

Pass exactly one of `--prompt` or `--prompt-file`. Always provide `--model` and `--effort` explicitly; if either is missing, stop and ask the caller instead of relying on a configured or wrapper default. Repeat `--config` for additional Codex `-c` settings; use `--effort` for reasoning strength.

**Do not pass `--executable` unless you have a specific reason.** Discovery already picks
the right CLI, in this order: `CODEX_EXECUTABLE` (repository-local `.env` or process
environment) -> a PATH `codex.cmd` / `codex` that is not the non-executable WindowsApps
package resource -> the newest per-user Desktop binary under
`%LOCALAPPDATA%\OpenAI\Codex\bin\`, including its hashed subdirs. On this machine PATH
resolves `codex` to `C:\Users\Xiao\.local\bin\codex.cmd` (no longer a Volta shim), which
is what you want; Git Bash does not find `codex`, so call it from PowerShell.

In particular, never hardcode `%LOCALAPPDATA%\OpenAI\Codex\bin\codex.exe`. That top-level
file is a stale leftover; the desktop app self-updates its real binary inside a hashed
subdir. Pinning the stale one produces misleading failures that all look like config
errors: a valid `~/.codex/config.toml` gets rejected key by key
(`model_reasoning_effort`, `service_tier`, `[agents]`), and newer models fail with HTTP
400 `"requires a newer version of Codex"`. If a config value is rejected, suspect the
binary version before editing the user's config. The wrapper emits exactly one JSON envelope on stdout; diagnostics go to stderr. Each invocation launches a new Codex process and never resumes or shares a session. `--timeout-s` is an overall process timeout (default 1800 seconds, kills the process), not a silence detector; controller-managed long jobs use native CLI background execution.

## Background launch guardrail

When launching the wrapper with PowerShell `Start-Process`, the wrapper script
must be the first item in `-ArgumentList`. Do not pass wrapper flags directly to
`python`; that starts Python itself and produces errors such as `unknown option
--prompt` without invoking this skill.

```powershell
$pythonExe = (Get-Command python -ErrorAction Stop).Source
$wrapper = Join-Path $repo 'skills\call-codex\scripts\call_codex.py'
if (-not (Test-Path -LiteralPath $wrapper -PathType Leaf)) { throw "Missing wrapper: $wrapper" }

$wrapperArgs = @(
  $wrapper,
  '--cwd', $targetRepo,
  '--prompt-file', $promptFile,
  '--timeout-s', '1800'
)
if ($wrapperArgs[0] -ne $wrapper) { throw 'Wrapper path must be the first Python argument' }

Start-Process -FilePath $pythonExe -ArgumentList $wrapperArgs -WindowStyle Hidden -PassThru
```

Prefer `--prompt-file` for background calls so PowerShell quoting and multiline
prompt content cannot change the argument vector. Check the returned envelope
and process exit code before treating the task as dispatched or completed.

## 变更说明

- 2026-08-24：定位从「CLI 包装」重定位为「Codex 协作模式推荐」（resume 续接、流式隔离、及时调整 prompt、小步纪律、降级探针；全部来自 fork 会话实测）。wrapper 与 envelope 契约零改动，仍服务 discuss-ledger 等 downstream executor。
