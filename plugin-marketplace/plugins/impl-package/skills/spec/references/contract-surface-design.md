# Contract Surface Design

当 Spec Design Preflight 在 `package.yaml` 的 `assessment.surfaces` 中识别出至少一个 API operation、persistence model、cross-module seam 或 public read model 时读取。以下是按信号使用的完成下限，不是每项必填的 checklist：只冻结会改变可观察行为、跨模块兼容或正确性的维度，不为不适用的迁移、恢复、分页等事项制造合同。`detailed` 时把结论写入 `contract-design.yaml` 对应数组的 typed 字段（字段名见模板与 `references/schemas/3.7/contract-design.schema.json`）；行为、状态、权限、不变量与恢复语义仍写在 `spec.md`。各字段写清适用维度即可，不适用的维度在字段内写明不适用，不为凑字段虚构合同。Gate 判断规范语义是否闭合。

## 共用完成判据

两个独立实施者只读取当前 Spec contract ensemble，可以选择不同文件、类、库与物理实现，但不得因此产生不同的 API、data identity、permission result、concurrency result、recovery behavior 或 public shape。若仍有两种合理且可观察结果，Spec 必须先选择其一。

Plan 只拥有实现位置、代码组织、library/provider、migration SQL、普通性能索引、执行顺序与验证策略。正确性依赖的 uniqueness、atomicity、compatibility、backfill/reject/read-only behavior 仍属于 Spec。

## Contract coherence

Contract surface 非空时，在现有 Spec contract ensemble 中完成以下一致性检查；使用 table、schema、typed pseudocode 或 prose 均可，不要求新增 artifact 或固定矩阵。

- **Interaction closure：**调用方提交的每个 required input 都必须来自前序 response、调用方可访问的 read model、调用方天然拥有的稳定输入，或范围内明确存在的外部 authority。来源不可取得、只存在于 server/private state 或依赖未声明旁路时，交互不闭合。
- **Operation semantics：**operation 存在副作用、并发或重试风险时，逐项定义适用的 operation identity、CAS/idempotency boundary、exact retry、同 identity 不同 payload、stale request、成功后响应丢失与恢复结果。机制按 operation 风险选择；统一声明所有 mutation 使用某机制，不能替代逐项语义。命中 Spec Design Preflight 动作模型触发条件的部分，按该处用 §3 动作行与 §2 不变量表达，逐项语义之外还要满足：安全不变量在交错执行后成立，且从任一可达状态都有前提成立的动作走到完成或已定义结果的恢复终点，清理或恢复动作不被它要清理的状态阻断。
- **Authority and realizability：**每个影响可观察行为的 request、response、event 与 public projection 字段，以及行为/状态机/工作流表与错误边界表中每一个用户可见结果，都有唯一 authority、承载它的 read-model 字段、实际 producer 和消费目的。多个来源表达同一事实时必须确定优先级或消除重复；无法从已声明 state/seam 产生的输出不是 implementation-ready contract。

任一项不成立时返回设计阶段关闭缺口；需要 owner 或外部输入才能选择时，Spec Gate `BLOCKED`。

## API operation（`apiOperations[]`）

每个 operation 按适用性冻结：

- caller、业务动作与成功结果；
- delivery path；HTTP 场景的 method/route；
- authentication、permission 与 resource scope；
- request/response DTO 的字段名、类型、required/nullability、enum 与 validation boundary；
- idempotency key、optimistic concurrency token/CAS 与重复/stale 请求结果；
- stable error code、safe details 与需要稳定时的 HTTP/status mapping。

Controller/service 名称、framework decorator、mapper 组织与文件布局属于 Plan。

## Persistence model（`persistenceModels[]`，字段 `identity/fields/nullability/relations/uniqueness/lifecycle/retention`）

每个 aggregate/entity/value object 按适用性冻结：

- stable identity、tenant/ownership key 与业务唯一性；
- normative fields、types、required/nullability、enum、default 与 normalization；
- relationship、cardinality、lineage、组合约束与跨 owner 引用边界；
- lifecycle、mutable/immutable boundary、revision/CAS 与状态转换；
- correctness 所需的 atomic boundary、delete/retention、legacy compatibility、backfill/reject/read-only semantics；
- hash 的用途、canonical input coverage 与 version，以及重建该 hash 的 consumer 与其必须原样保留的字段；algorithm 只有在 interoperability/security contract 需要时才冻结。

Prisma/model code、table/column physical naming、migration SQL、repository class 与非语义性能索引属于 Plan。

## Cross-module seam（`crossModuleSeams[]`，字段 `producer/consumer/payload/delivery/ordering/failureRecovery`）

每个 seam 按适用性冻结：

- owner、producer、consumer 与允许调用的 operation；
- typed input/output/event payload、authority 与 private-field exclusion；
- sync/async、ordering、deduplication/idempotency 与 delivery guarantee；
- version/compatibility admission、caller/callee failure surface、retry/compensation/recovery owner；
- permission、tenant、trust 与 external side-effect boundary。

SDK、adapter class、queue/provider 与内部 serialization implementation 属于 Plan，除非它们本身是外部兼容合同。

## Public read model（`publicReadModels[]`，字段 `fields/visibility/freshness`）

每个 projection 按适用性冻结：

- consumer、查询/订阅入口与 authoritative source；
- state variants、field presence/nullability、enum 与 discriminant；
- visibility、permission scope、sensitive-field exclusion 与 safe diagnostics；
- ordering、pagination/cursor、freshness/staleness 与 compatibility behavior；
- stable blocking/error shape，以及 partial/unknown state 时 consumer 可以相信什么。

Query、mapper、cache、component 与 internal aggregation strategy 属于 Plan。
