---
name: cloud-run
description: 把测试、类型检查、构建等命令，或中小开发任务，派到 Claude 云端会话执行，不占本机内存和 CI 额度。要跑集成测试、E2E 或预计超过 5 分钟的命令，本机内存或并行数不够，或要把边界清楚的小需求、小修复交给云端时使用。
---

# 云端执行

本机登记任务，Claude 云端虚拟机（Linux）执行，结果经 GitHub 分支带回。跑什么、跑多大范围、怎么审阅合入，仍按所在仓库的规则。

按云端做什么选一份读：

| 场景 | 云端做什么 | 读 |
|---|---|---|
| 跑命令：测试、类型检查、构建 | Haiku 只执行、回传结果，判断原因是调用者的事 | [run.md](run.md) |
| 开发：小需求、小修复（试用） | Sonnet medium 改代码、推分支，本机审阅合入 | [dev.md](dev.md) |

只是命令占资源时，开发留本机、按 run.md 把命令发上云。

## 两个场景都适用

下文 `CT` 指本 skill 目录下的 `scripts/ct.py`；命令都在目标仓库根目录执行。

**仓库配置目录** `.cloud-run/`（下文 `CFG`）：`README.md` 写该仓库的命令和注意事项，有就先读；`blacklist.txt` 见 run.md。已经在用旧名 `.cloud-test/` 的仓库继续用旧目录，脚本自动识别。

**前提**：仓库在 GitHub 并装了 Claude GitHub App，本机终端里 `claude` 用 claude.ai 账号登录。仓库不用复制任何脚本，执行脚本随任务带到云端。

**调度**：`python CT dispatch --drain`。它要真实终端和 claude.ai 登录，Claude Desktop 里用终端面板工具（`run_in_terminal`），没有这类工具就请用户开窗口。队列按仓库共用：提示“已有调度进程在运行”时任务由它接走；调度进程可能在跑别的会话的任务，关它之前看 `python CT status` 没有 `running`。终端工具报命令没起来时，先读终端和 `status` 再决定是否重发。任务一直 `pending` 说明没有调度进程。

**清理**：看完结果跑 `python CT clean`，删掉队列里所有已完成任务的远程临时分支（含别的会话的，它们的结果和日志已在本机，不受影响）。

终端里问是否上传整个本地仓库，说明 Claude GitHub App 没装到这个仓库，由用户决定。命令、日志和任务书会推到 GitHub 分支，里面不放密钥。

## 不支持的类型

- 依赖 Windows：PowerShell 脚本、盘符路径、大小写不敏感的文件名。
- 依赖本机才有的东西：仓库外的文件或真实素材、本机 `.env` 里的密钥、本机常驻服务或数据、已登录的账号态。
- 依赖真实外部服务凭据。
- 依赖实体设备、模拟器或需要人看画面的走查。
- 单个任务超过 55 分钟且拆不开。

## 改本 skill 的脚本时

    python scripts/test_ct.py
    python scripts/test_ct_queue.py
