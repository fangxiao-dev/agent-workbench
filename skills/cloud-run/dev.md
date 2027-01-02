# 云端开发（试用）

Sonnet medium 在云端开发，审阅和合入在本机。适合改动三五个文件以内、验收一句话能说清、中途不用人拍板的任务。目前只在小型脚本任务上试过，放量前逐个看结果。

    python CT add-dev --name "<简短名称>" --brief <任务书文件>
    python CT dispatch --drain

任务书放仓库外，写目标、范围、验收和点名要跑的检查，再加一节“云端额外指导”：主控的全局 skill 和记忆带不上云端，本次用得到的规矩写在这里。

- 开工后它先推理解和打算（`[plan]` 行给出文件路径），看一眼，理解错了在会话页停掉。
- 25 分钟有一次检查点提醒，提交半成品后停下。任务书里不写时限，免得它赶工。
- 结果 `done` / `partial` / `blocked`，代码在分支 `claude/ct-dev-<ID>`。取改动审阅后再应用：

      git diff <基线> origin/claude/ct-dev-<ID> -- . ':!CFG' ':!.claude/settings.json'

  `CFG` 换成仓库实际的配置目录。任务本身要改这两处的不适合走这条路。
- 续派：`python CT say <ID> --message-file <文件>`（要真实终端），再 `dispatch --drain`。虚拟机可能被回收，只有推上去的改动算数。
- 合入后删掉 `claude/ct-dev-<ID>`，`clean` 不删它。
- 拒绝推 `develop`、`main`、`master` 的 hook 只防误推，仓库能开分支保护就开。
