# 以外部 contributor 身份提 issue 和 PR

适用：`gh api repos/OWNER/REPO --jq '.permissions'` 只有 `pull:true`。

## 核心差别

维护者的 issue 列表是他的工作队列，不是你的工作台。往里面倒过程性条目——还没动手的待办、
边做边发现的小问题、一轮轮的数字更正——会干扰他的开发节奏，哪怕每条单独看都成立、都有证据。

| 放哪 | 什么东西 |
|---|---|
| **自己的 fork** | 过程性待办、调研笔记、draft PR、自我更正 |
| **upstream** | ① 动手前的方向性大 issue（需要他拍板的）<br>② 提 PR 时同步创建、标记这个 PR 解决了什么的 issue |

节奏：**fork 里做完一批 → 一次性提 PR + 同步建对应 issue**。不要一边做一边往 upstream 发。

**新 issue 先写在本地，和 Xiao 对齐后再统一提。** 否则他不知道提了什么，对维护者也是负担。
给他看的清单每条写：用户会遇到什么、挡不挡手头的目标、建议谁做。
例外：正在做的任务对应的那个 issue，可以直接更新。

已经发出去的**不要回头搬或批量关闭**，那会在他通知里再刷一轮。新规矩从下一批生效。

fork 默认关闭 issues，先 `gh api -X PATCH repos/ME/REPO -f has_issues=true`，
再把 upstream 的 label 同步过来，这样将来搬描述不用改。

## 权限的中间态

`permissions` 全 false 不代表什么都不能做。维护者可能给了**只认你用户名的绕行机制**：

```yaml
# .github/workflows/label-commands.yml
if: contains(fromJSON('["fangxiao-dev"]'), github.event.comment.user.login)
```

这在 `permissions` 里查不出来，必须读 `.github/workflows/`。评论 `/label bug, platform: android`
即可打标签，约 20 秒生效。

没有这种机制时，让 `.github/ISSUE_TEMPLATE/*.yml` 的 `labels:` 字段来贴——
issue form 创建时贴标签不受作者权限限制。

## 不替维护者做治理决定

label 体系、关闭权、里程碑归属都是他的。给数据和建议，不替他拍板。

## PR 正文

要能让维护者**不看代码就判断要不要合**：问题是什么（`path:line`）、改了什么、为什么是这个方案、
怎么验证的（变异验证的前后输出原文）。

**明确写出没验证的部分**——「真机未测」「备份路径未覆盖」必须自己说，不要等 reviewer 发现。
只满足了对应 issue 的部分验收条件时，写明还差什么、为什么不在这个 PR 里做。
一个诚实标注了边界的 PR 比一个声称全解决的更容易被合。
