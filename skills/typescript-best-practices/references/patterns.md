# TypeScript 模式

按当前问题选例子。实际代码沿用仓库的 schema、生成类型、错误类型和命名约定。

## 状态与穷尽检查

当状态决定有哪些数据时，把对应字段放在各自的变体里。新增变体时，编译器会指出仍需处理的分支。

```ts
type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; content: string }
  | { kind: "failed"; message: string };

function describeLoad(state: LoadState): string {
  switch (state.kind) {
    case "loading":
      return "加载中";
    case "ready":
      return state.content;
    case "failed":
      return state.message;
    default:
      state satisfies never;
      throw new Error("Unhandled load state");
  }
}
```

此写法需要 TypeScript 4.9+。项目已有 `assertNever(state)` 时可以沿用。外部数据仍需按契约解析未知状态。

数组为空本身合法时，让签名表达结果，例如 `first<T>(items: readonly T[]): T | undefined`。若调用合同已保证首项存在，可用 `readonly [T, ...T[]]` 接收已建立该条件的值。索引 `0` 已知存在，任意索引还可能越界。稀疏数组仅凭 `length > 0` 无法证明有首项。

## 数值约束与品牌

如果要复用整个计时区间的校验结果，校验起点、长度和两者的和。把校验后的状态保存在值对象的私有字段里，避免展开对象再覆盖一个值后仍被当成已校验区间。

```ts
class TimeRange {
  readonly #startMs: number;
  readonly #endMs: number;

  constructor(startMs: number, durationMs: number) {
    if (!Number.isSafeInteger(startMs) || startMs < 0) {
      throw new RangeError("Expected a non-negative integer start in milliseconds");
    }
    if (!Number.isSafeInteger(durationMs) || durationMs < 0) {
      throw new RangeError("Expected a non-negative integer duration in milliseconds");
    }
    const endMs = startMs + durationMs;
    if (!Number.isSafeInteger(endMs)) {
      throw new RangeError("Time range end exceeds safe integer precision");
    }
    this.#startMs = startMs;
    this.#endMs = endMs;
  }

  get startMs(): number { return this.#startMs; }
  get endMs(): number { return this.#endMs; }
}
```

`Number.isSafeInteger` 检查数值和精度，单位来自输入合同。品牌用在调用方确实需要区分单位或避免误传时。ID 也是同理。若两类 ID 都采用 UUID，通用 UUID 检查只能复用为格式校验。要返回某类领域 ID，按现有合同从可信来源取得它，或验证该领域能区分的条件。实体查询和权限检查各自保留在对应入口。

## 边界校验与类型所有权

这个例子处理从 JSON 解码出来的单字段对象。示例约定 `label` 为必填字符串，额外字段可忽略，失败由调用方映射为接口错误。这里用到 TypeScript 4.9+ 的 `in` 窄化。

```ts
function parseLabel(input: unknown): { label: string } | undefined {
  if (typeof input !== "object" || input === null || Array.isArray(input)) {
    return undefined;
  }
  if (!Object.prototype.hasOwnProperty.call(input, "label") || !("label" in input)) {
    return undefined;
  }
  const { label } = input;
  return typeof label === "string" ? { label } : undefined;
}
```

若仓库已经为该对象定义运行时 schema，使用原 schema 的解析入口并推导输出类型，例如 Zod 的 `z.infer<typeof LabelSchema>`。若 OpenAPI 等权威合同生成了 `LabelResponse`，直接导入该类型。只有需要同一语义的子集时才用 `Pick<LabelResponse, "label">`。调用该接口时沿用已有的运行时校验策略。

## 静态配置与 `satisfies`

```ts
type ViewConfig = { theme: "light" | "dark"; columns: number };
const view = { theme: "dark", columns: 3 } satisfies ViewConfig;
```

编译器在此检查键和值的兼容性。`view.theme` 推断为 `"dark"`，`view.columns` 推断为 `number`。如果配置来自外部输入，由该输入的运行时 schema 或解析器验证。
