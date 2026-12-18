---
name: dispatcher
description: 当任务需要 subagent、异步或并行调研/实现/修复/验证，或需要消费 worker 返回并继续安排工作时使用；统一定义执行范围、候选选择、委派合同、资源隔离、receipt、独立审查与 idle。
---

# Dispatcher

主控按调用方的目标、授权与依赖选择可交付的工作，跟到返回与独立审查。Topic 只帮助续接上下文，无需建队列。

## 执行原则

形成第一份 brief 前先看这四条。

- **角色 ≠ 载体。** `investigate | implement | fix | verify | review` 是角色，`frontend-worker | backend-worker | luna-worker` 是 profile，都可以同时有多个实例。并行数取决于独立验收和写集。
- **载体可以有自己的 worktree。** 实现或修复能分工但文件重叠时分树再集成。会改变对方读取结果或验证基准的资源也要隔离或排序。
- **先 foundation/seam 再 fan-out。** 先固定共享契约、数据形状和前置条件并 checkpoint，再并行依赖它们的工作。等待期间可继续调查。
- **Ticket ready 是验收粒度的依赖，不是执行 dependency。** `implementation` 边只挡绑定未稳定语义的实现。只读调查、child-local 测试、无依赖工作可先行，有 worker 在途也不是等待理由。

## 执行循环

1. **明确交付范围。** 从目标、限制、授权和事实中区分局部结果与整体交付，保留尚未完成的工作。
2. **主动发现可推进工作。** 启动、返回、审阅、修复、等待或受阻时按价值、依赖、隔离与整合成本扫描剩余候选。实施包先用现有状态核对在途与未消费回执。
3. **选择执行者并委派。** 每份 [brief](references/delegation.md) 到一个可验证结果或需要主控判断的边界。多候选时写明各自写集、成功条件、自证和独立审查要求。
   同一结果的调查、实现、定向测试、lint/format、重跑和清理一起交付。长输出或反复轮询默认包给 worker，主控消费摘要并核实证据。
   多候选、共享资源或隔离工作树时先读 [Resource Isolation](references/resource-isolation.md)，需选择模型时查 [Model Routing](references/model-routing.md)。
4. **核实返回并及时审查。** 宿主 receipt 明确成功后派发才成立。按来源核对 diff、验证、未完成项、残留和清理。纯调查与无代码重跑核验证据。
   返回新增实现代码时，同次消费固定 `code_delta={base,head}` 并安排独立审查。按正式要求派审，否则由一名独立 reviewer 查固定增量及直接影响路径。
   已有正式审查覆盖同一增量且输入与归属可核验时直接复用。无法立即派审时按 return 记录待派审欠项，后续扫描继续处理。
5. **限定阻塞范围并继续安排。** 审阅跟不上时暂停依赖未审假设的实现链，其他工作继续。无可推进候选才等待或返回，idle 不能判定业务完成。

完成标准：派发均有真实 receipt，返回均按来源消费，代码增量有独立审查回执或明确待派审事实，已复扫独立候选。整体收口归业务 owner。

## Implementer executor

`implementer` 保留为逻辑角色。前端用 `frontend-worker`，后端用 `backend-worker`。跨端沿共享契约按可独立验收的候选和 write ownership 拆分 brief，同一 profile 可并行派发多次。
两端把 Decision、Spec、API/schema 等共享契约视为只读输入，只改本侧代码、测试及 fixture。缺失、矛盾或不可实现时返回 `CONTRACT_CHANGE_REQUEST`，继续无关工作。
主控裁决契约问题，可委派对应 owner 调查或解决，不要求主控亲自完成所有动作。没有前后端归属的实现候选与 `investigate | fix | verify` 按上下文和资源选人。

## Reviewer executor

独立只读审查由调用方选择并启动执行者，默认使用 `luna-worker`，提供 [reviewer](../reviewer/SKILL.md) 和 brief。审阅者直接执行回报，始终独立于实现。
正式审查的选人、拓扑、覆盖和 `finding-closure` 由所属流程决定。同范围复核续用可信的独立审阅者，每次核对新固定输入。

## 候选、归因与返回

- `investigate | implement | fix | verify` 的 worker 回 `DONE | BLOCKED | INCOMPLETE`，调查附 `EVIDENCE_SUFFICIENT | EVIDENCE_GAP`，已有必需审查标 `PENDING_REVIEW | PASSED`。局部状态不代替 Ticket、验收或 Gate。
- 主控核实调查或审查结论再转交。短意见随消息传，长材料或共同修订用用户临时目录，消费后清理，不进仓库、Git、业务状态或长期文档。
- 实施包用 `candidate_id` 标识工作及可信续接。已绑定包的 Claude 原生派发按 dev-with-track 的 Runtime Protocol 声明。声明不能代替接单。
- 独占资源先取得 lease 再启动。dispatch 记录 `dispatch_id/candidate_id/subject/mode/chosen/lease_id/resource_keys/receipt`。return 以 `of` 指回 dispatch，带唯一 `return_id`。
- 代码返回和审查共用 `code_delta` 与 `consumption_id`。旧轨迹只读，缺字段不得归到同票其他派发。

## 并行、复用与恢复

- `foundation`、`acceptance`、`resource`、`authorization` 按候选限制动作。仅包自行声明的实现依赖，经核实下游能独立实现和局部验证后可降为 `acceptance`，记 judgment Execution Record。升级及 Owner 明示依赖与授权归 Owner。
- 恢复沿用 Execution Record、checkpoint、handoff 和 trail，不另建阻塞记录。同主题实现和修复续用原人，写集或范围变化时重核。不可用、上下文失信或需独立审查时另选。
- `running` 时等原 worker，需收敛则请其停止扩展并总结。超时只调轮询，不因 Topic、固定等待时间或 `INCOMPLETE` 次数换人或重派。
- 仅用户取消、确认越权或危险写入、不可恢复的资源冲突、载体或工具明确失败时中断。边界可信的工具故障仍由原人恢复。
