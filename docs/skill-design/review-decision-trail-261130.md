# 正式审阅：记录主控判断（规格 v3）

目标：主控每执行一条会改变审阅状态的命令，自动记下这一步是照 `next` 走、选了 `alternatives`，还是偏离，实际做了什么，以及理由。只记录，不改变任何审阅行为。对应 06 文档演进方向第 4 条。

## 1. 现状盘点

| 项 | 现状 | 位置 |
|---|---|---|
| 审阅命令 | `open / record / close（幂等） / triage {add,done,fixed,verify,reopen,reclassify,downgrade} / export [--apply] / status` | `do-review/scripts/review_rounds.py`、`review_commands.py` |
| 写入范围 | 多数命令写调用 ledger 的 `*.rounds.json`；`triage fixed/verify/reopen/reclassify/downgrade` 写 finding 所在的兄弟文件；`open --succeeds` 先迁移兄弟文件再存新轮；最后一轨 `record` 先存报告再在 `close_round` 二次保存，plan PASS 还改兄弟文件；`export --apply` 经子进程写包 evidence，不写 rounds | `review_commands.py:94,204,249,411`、`review_export.py:92` |
| 下一步 | `derive_next` 由状态表求值，输入为所有兄弟 ledger 的 rounds、findings、报告候选、`triageDone`，收敛时还读包 evidence 判断是否已导出；输出 `state/next/alternatives/candidates/reason/groupState`，`needs-triage` 会动态追加剩余候选的 `triage add` 到 alternatives | `review_next.py:89,304-338`、`review_export.py:43` |
| 缺省推导 | `open` 不带参数时由状态推出 group、phase、succeeds、tracks；`triage add/done` 推出 group、round | `review_commands.py:122-189,328` |
| 事件编号 | `next_seq` 只给 open、close、fixed、triageDone 编号，其余动作不编号 | `review_state.py:130` |
| 包 trail | `execution/<attempt>/trail.jsonl`，带锁、`seq`、`head`；手动 `trail append` 只接受 `dispatch / escape / fact / worker-return` | `attempt_store.py:69-160`、`state_core.py:33` |
| 现有“偏离”记录 | `escape`（`deviation` + `reason`），由主控手动追加；dev-with-track 规定偏离 `dev-loop status` 建议时使用；`situation.py` 读取时跳过 | `cmd_trail.py:283`、`dev-with-track/SKILL.md:36`、`situation.py:1349` |
| 审阅与包 | 审阅命令不写包 trail；目录推导和校验读取包当前 Attempt；`export --apply` 调用包状态 CLI | `review_ledger.py:90` |

结论：审阅层不留“主控怎么选的”痕迹；`escape` 要主控记得手写，且只记偏离。

## 2. 范围

- **记录**：`open`、`record`、`triage *`（含 reclassify）、`export --apply`，以及实际关了轮的 `close`（报告已齐、轮仍未关的恢复局面）。
- **不记录**：`status`、`export` 预览、轮已关闭时的幂等 `close`、`review_ledger.py create`、被拒绝的命令。
- **不在本次**：dev-loop 包级主线与 Ticket/Gate；包 trail 的 `escape` 保持现状。

## 3. 记录位置与写入

调用 ledger 的 `*.rounds.json` 新增顶层数组 `decisions`，数组顺序即发生顺序。

- **快照在前**：命令入口、任何写入之前，算一次完整的执行前建议（与 `status` 同一数据范围，包括兄弟 ledger 与导出判断），并完成分类。快照只在内部使用。
- **记录在后**：命令的所有状态写入成功后，追加一行判断并保存调用 ledger。
- **尽力记录**：判断与状态不保证原子；追加失败时状态照常生效，stderr 输出 `warning: 状态已更新，判断记录写入失败：<原因>`，命令退出码不变。不引入事务。
- **快照失败不影响命令**：执行前快照或分类抛错时，stderr 告警，原命令照常执行，本次不写判断行（不伪造）。
- `decisions` 不参与 `derive_next`，不占 `next_seq`。

## 4. 记录内容

```json
{
  "at": "2026-11-30T08:00:00Z",
  "state": "needs-triage",
  "group": "g1",
  "action": {"command": "triage add", "group": "g1", "round": 2, "candidate": 2},
  "choice": "deviation",
  "offeredNext": {"command": "triage add", "group": "g1", "round": 2, "candidate": 1},
  "reason": "候选 1 与已登记 finding 重复"
}
```

| 字段 | 含义 |
|---|---|
| `state` / `group` | 执行前快照的局面与组 |
| `action` | 本次的实际动作签名（§5），即主控实际做了什么 |
| `choice` | `next` / `alternative` / `deviation` |
| `offeredNext` | 执行前 `next` 的动作签名；`next` 为空时为 `null` |
| `reason` | 见 §6；没有则不写 |

不存完整命令行、绝对路径、报告路径或提交值。

## 5. 动作签名与比对

**签名字段**：子命令（含 triage 动作）+ `group`、`phase`、`round`、`id`、`candidate`、`succeeds`、轨名集合，以及改变动作含义的开关 `self-verified`、`apply`。不含理由、报告路径、提交值、`--root-cut` 文本等调用者独有内容。

**规范化（两边同一规则）**：给出的命令和实际的命令都经同一个解析函数，在同一个执行前局面上按执行器自己的缺省规则（`open` 的 group/phase/succeeds/tracks，`triage` 的 group/round，布尔开关缺省为 false）补全有效参数，`Track A=<leaf>` 拆成轨名，再生成签名。占位参数不进签名。

**给出的命令**：`derive_next` 在生成每条命令时同时产出结构化动作，包括状态表模板生成的命令和动态追加的候选 `triage add`，再经上述规范化得到签名。

**实际的命令**：取本次参数，经上述规范化得到签名。不用建议值填空。

**分类**：与 `next` 签名相同 → `next`；与任一 alternative 相同 → `alternative`；否则 → `deviation`。轨名按集合比较。`next` 为空时只与 alternatives 比较。

## 6. 理由

- 新增通用可选参数 `--why <一句话>`，所有会记录的命令都接受，需在执行时一并给出。
- `reason` 取值：命令自带的 `--reason`（`triage done`、`downgrade`）优先，否则 `--why`，都没有则不写。
- `deviation` 且无理由时照常执行，输出提示：`本步偏离建议；以后偏离时可加 --why 说明`。不拒绝，不新增必填参数，不提供事后补录命令。
- `next`、`alternative` 不需要理由。

## 7. CLI 输出

会记录的命令在现有输出中多一个字段：

```json
"decision": {"choice": "deviation", "state": "complete", "hint": "本步偏离建议；以后偏离时可加 --why 说明"}
```

`hint` 仅在偏离且无理由时出现。`status` 输出不变。

## 8. 看板

抽屉的审阅部分在“下一步”下方显示该票 ledger 最近 5 条判断：局面、实际动作、选择、理由；偏离时一并显示当时建议的 `next`。`deviation` 标红，`alternative` 标黄。卡片不变。

## 9. 不做

- 不把判断写进状态机，不因偏离拒绝命令。
- 不镜像到包 trail，不改 `escape`。
- 不做统计命令；需要时按 `action.command` 过滤 `decisions`（`record` 多为机械步骤，统计判断质量时应排除）。
- 不保证跨文件原子，不记录被拒绝的命令，不做事后补录。

## 10. 验收

在现有端到端驱动器上加断言，不新增路径：

1. 路径 1（初审 PASS → 新组 PASS）：所有记录都是 `next`，包括不带参数的 `open`（缺省推出新组与 succeeds）。
2. 路径 2 中 reopen 走 alternatives：该步为 `alternative`，`action` 带正确的 `id`。
3. 路径 3 的同 phase 重跑：为 `alternative`。
4. 路径 7（control 自验）：`triage fixed --self-verified` 为 `alternative`，不是 `next`。
5. 单测：`open` 只带 `--track "Track A"` → `deviation`、无 `reason`、输出带 `hint`；加 `--why` 后写入 `reason` 且无 `hint`。
6. 单测：建议 candidate 1，登记 candidate 2 → `action.candidate == 2`，按是否在动态 alternatives 中判 `alternative` 或 `deviation`。
7. 单测：`triage done --reason X` → `alternative`，`reason == X`。
8. 单测：被拒绝的命令不新增 `decisions` 行；判断写入失败（模拟）时状态已更新、stderr 有告警、退出码为 0；快照失败（模拟）时命令照常成功、无判断行、stderr 有告警。
9. 单测：无参数 `open`（无组局面）与不带 `--group` 的 `triage fixed --id F1` 均判 `next`；恢复局面下实际关轮的 `close` 有记录，幂等 `close` 无记录。
10. `status` 输出与改动前逐字一致；驱动器双向边校验、两处 `--check` 照常通过。
11. 看板：fixture 增加一条偏离记录，抽屉显示实际动作与当时建议，且标红。
