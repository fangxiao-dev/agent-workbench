# [实施名称] 规格

<!-- 本文件只承载行为合同正文（§1–§6、§8）；任务触发事实写在 package.yaml，验收合同写在 acceptance.yaml，disposition 为 detailed 时精确合同写在 contract-design.yaml。历史由 Git 保存。 -->

## 1. 范围 / 权威来源 / 非目标

- 范围：
- 权威来源与优先级：
- 非目标：
- 需要确认的假设：

## 2. 术语 / 数据合同

- 领域术语：
- 输入、输出、身份与不变量：
- 数据结构、归一化、精度与 ownership 语义：
- 精确合同引用：本节 | [contract-design.yaml](contract-design.yaml) 的稳定对象 ID | 不适用
- 条件化 evidence-integrity 合同（仅当验收结论依赖权威证据、发布/消费状态、兼容投影、外部副作用或随状态变化的公共输出时填写）：主要断言与比较单元；来源权威与私有字段排除；实际范围与声明范围；完整 frozen-format admission；发布不完整后 reader 可相信的权威状态；预期 operational failure 表面与稳定公共 shape。

## 3. 行为 / 状态机 / 工作流

<!-- 触发动作模型时，每行是一个动作：`条件 / 状态` 写前提（含读取的状态），`结果 / 下一状态` 写改了哪些状态/字段及新值或效果。 -->

| Actor / 系统 | 条件 / 状态 | 动作 / 事件 | 结果 / 下一状态 |
| --- | --- | --- | --- |

## 4. 模块边界 / 依赖

- Owning 模块及其职责：
- Core 不变量与 Capability 暴露边界：
- 接口与 seam：
- 上游 / 下游依赖：
- 兼容或迁移窗口：
- 规则层落点（项目声明业务规则层时填写，否则写 `not-applicable`；填法见 plugin `references/business-rule-layer.md`）：

## 5. 错误边界 / 失败恢复

| 失败模式 | 可观察影响 | 隔离方式 | 重试 / 补偿 / 恢复 | Owner |
| --- | --- | --- | --- | --- |

## 6. 约束合同

- 禁止行为：
- Trust 与 permission 边界：
- 精度 / 归一化义务：
- 外部 provider 义务：
- 负向依赖（不得依赖）：

## 7. 验收语义 / 验证证据

见 [acceptance.yaml](acceptance.yaml)。本标题保留供章节引用与覆盖检查；本文件不复制验收内容。

## 8. 合同一致性

- 跨章节一致性：
- 接口 / seam ownership：
- 验收覆盖：
- 剩余非阻塞假设：
