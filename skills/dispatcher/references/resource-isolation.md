# Resource Isolation

存在多个候选、共享可变资源、隔离 worktree 或一步前瞻准备时读取本页。

## Dependency

| dependency | 限制 | 可继续的工作 |
| --- | --- | --- |
| `foundation` | 会绑定未稳定语义、数据形状或材料 seam 的实现 | 与结论无关、已授权且可回收的调查或准备 |
| `acceptance` | 正式验收、evidence 采信和状态宣称 | 合同与实际前置已满足的实施或准备 |
| `resource` | 对同一不兼容 effect footprint 的同时执行 | 已隔离资源上的其他工作 |
| `authorization` | 未获授权的 mutation 或外部副作用 | 只读调查和授权范围内的准备 |

dependency 逐候选呈现；缺席候选带类型和受影响的 `subject` 或 `resource_key`。局部 barrier 不升级为全局 blocking。

## 实际资源

按当前动作声明并核验文件 write ownership、读取/观察影响、integration carrier、DB、端口、测试数据、输出目录和外部记录。两个稳定只读操作可以共享；一方会改变另一方的读取结果或验证 oracle 时隔离或排序。独立 worktree 只隔离文件，运行资源分别核验。

每个并行动作声明 `resource_keys`、整合 owner 与 cleanup owner。资源声明由派发方提供；系统不推断、不扫描，也不把业务 Ticket/Topic 当作互斥单位。优先用独立 worktree、schema 或数据库隔离；仍需独占的资源在 worker 进程启动前通过 `recovery lease acquire`，并把 `lease_id` 与 `resource_keys` 写入 dispatch。dispatch 记录或 worker 启动失败时立即 release；worker 返回后由 cleanup owner 清理进程、schema/数据库、端口和临时文件，再 release。清理或 release 失败要返回 residue 并阻止相关 acceptance。互斥只来自 lease，trail 只记录结果；残留 lease 由 owner 显式 release。无法隔离的共享可变资源使用唯一串行顺序。

主控按当前 dependency、授权、已知实际冲突和在途工作判断资源准入；相同 `resource_key` 本身不等于冲突。恢复旧 Attempt 时，只读旧 trail/候选清单以及 Execution Record、checkpoint、handoff，沿用其中仍成立的授权和资源限制，不另建 blocker fact，也不重写旧记录。

写代码的 worker（任何模型）在专属 worktree 中工作，worktree 按角色固定复用，不按任务新建（每次新建都要重装依赖、目录也会越积越多）：

- 每个写代码的角色（如修复、补测试）一个 worktree，路径 `.worktrees/<slug>`。首次派活时，brief 给出 `git worktree add .worktrees/<slug> <集成 sha> -b <分支>` 和该 worktree 的绝对路径（或主控先建好）；worker 只在分配给它的 worktree 中工作，结束时报分支与 SHA。
- 同一角色接新任务时，在原 worktree 里 `git switch -c <新分支> <集成 sha>`；切换前工作区必须干净，有未提交改动先报告，不强制清理。依赖与构建缓存随 worktree 保留。
- 只有两个写代码的 worker 需要同时改代码时，才另建 worktree；同一 worktree 里确需两个 writer 并存时，brief 要求只提交自己的路径（`git commit --only <paths>`），否则一方提交会带走另一方已暂存的文件。集成 worktree 只给主控合并用，worker 不在其中切分支。
- 不使用 Agent 工具的 `isolation: "worktree"`：它从默认分支切出，缺未推送的集成分支和实施包；worker 停下后未改动的 worktree 会被自动清理。
- 写代码的 worker 可用 SendMessage 续派，会接着在原 worktree 工作；续派前确认该 worktree 还在。CLI 起法用 `--cwd` 指向它。
- 合入后由主控只删除已合入的分支；worktree 留给原角色继续用，包收尾时再统一删除，删除前核对分支已合入、没有未提交改动。

新 worktree 承担 format、lint 或 typecheck 前，先确认能解析所需 binary、shim 和本地依赖。完成声明用 diff、mtime 或命令输出证明；carrier 失败与产物失败分别处理。

环境、fixture、权限、身份、数据或 test carrier 只有在不绑定未稳定业务语义、结果可回收且不提前充当 acceptance evidence 时，才作为独立候选。

完成标准：并行动作没有不兼容的共享 effect footprint；串行动作有唯一顺序；每项 dependency、resource key、整合与 cleanup owner 均可核对。
