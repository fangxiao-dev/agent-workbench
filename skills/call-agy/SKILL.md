---
name: call-agy
description: 用官方 agy（Antigravity CLI）把一件完整的任务派给 Gemini Neon 等模型，走 Antigravity 订阅额度。用户说“让 Neon / Gemini / agy 看一下”，或需要 Gemini 给第二意见、审阅代码或方案、查资料，以及用 Helium 走查网页或安卓界面时使用。
---

# call-agy

用官方 `agy` 命令行派活。适合第二意见、代码或方案审阅、查资料、界面走查、边界清楚的小改动。

不适合零碎小问题：每次启动固定吃掉约 1.7 万输入 token，几个小问题要合成一次问。

## 步骤

1. **写任务文件**，放在宿主的临时目录，不放进目标仓库。agy 看不到当前对话，所以要写全：目标、背景、相关文件的绝对路径、输出格式、能不能改文件。长材料也只给路径，不要贴进命令行。
2. **只读任务**在任务文件里写明「不要修改任何文件，不要执行有副作用的命令」。在 git 仓库里跑的，先记下 `git status --short`。
3. **执行**，工作目录设为目标项目：

   ```bash
   agy --model gemini-4-neon-medium --output-format json -p "Read <任务文件绝对路径> and do what it says."
   ```

   Windows 上路径写成 `D:/dir/task.md` 这种形式。审阅类任务可能要跑几分钟，放后台执行。
4. **看结果**：`status` 为 `SUCCESS` 才算跑完，正文在 `response`。SUCCESS 只代表跑完，不代表结论对，关键结论自己核对后再报给用户。
5. **再跑一次 `git status --short`**，确认没有计划外的改动。
6. 删掉任务文件。汇报时写明用的是哪个模型。

## 选模型

- 默认 `gemini-4-neon-medium`；难的审阅或推理用 `gemini-4-neon-high`；简单活用 `gemini-4-neon-low`。
- 界面走查用 `gemini-helium-high`。
- 用户点名别的模型就用用户说的。ID 以 `agy models` 为准，不凭记忆写。
- 额度用 `agy usage` 查。

## 界面走查

直接操作界面，不现写脚本。两个 MCP 已全局装好，默认放行：

- **网页**：`playwright`，无界面 Chrome。
- **安卓模拟器**：`mobile`，先把模拟器开好。

任务文件写明：用哪个 MCP、入口地址、视口宽度、要走的步骤、截图要自己看、MCP 用不了就直说，不改写脚本。截图默认存到 `D:/hermes/cache/agy-walk/`，要留作证据的拷到项目自己的证据目录。

网址默认只放行 `localhost` 和 `127.0.0.1`。走查别的地址，用 `--settings` 给这一次加 `execute_url(<域名>)`。

## 追问

用返回的 `conversation_id` 接着问，它记得上文：

```bash
agy --conversation <id> --model gemini-4-neon-medium --output-format json -p "追问内容"
```

## 坑

- **默认就有完整权限**：不加任何参数，它也会直接改文件、跑命令、读工作目录以外的文件，不会弹确认。所以只读要求必须写进任务，事后必须查改动。
- **MCP 和打开网址例外**：没放行的会被自动拒绝，`status` 仍是 `SUCCESS`，但 `response` 为空。规则在 `~/.gemini/antigravity-cli/settings.json` 的 `permissions`。
- **`-p` 后面必须紧跟提示词**，其他参数都放在 `-p` 前面，否则下一个参数会被当成提示词。
- **不要用 `--mode plan` 当只读模式**：它会去写一份计划等确认，不回答问题。
- 不需要 `--dangerously-skip-permissions`。

以上行为在 agy 1.5.25 和 1.6.7（Windows）上实测过；升级后对不上时以 `agy --help` 为准。

## 使用边界

Google 条款（2026-12-01 版）允许把原版 agy 当工具或子代理调用，禁止把它当成别的 agent 的纯模型后端。所以只派完整任务，不做转发代理，不轮换账号。

遇到 403 且提示违反服务条款时，立刻停用并告诉用户，不要重试。
