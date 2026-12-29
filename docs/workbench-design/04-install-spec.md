# 安装器规范

独立 skill 的主安装入口是 **`scripts/link_skill.py`**：把 workbench 里**单个（或全部顶层）skill 目录** link 到宿主的 `skills/<name>`。`plugin-marketplace/` 下的多-skill 套件默认使用宿主原生 marketplace/plugin 流程，不进入该脚本；唯一的特例是 `--from DIR`（见下文「从任意目录安装」）。

## Plugin 安装

独立发布根位于 `plugin-marketplace/`。其中 Codex marketplace 位于 `.agents/plugins/marketplace.json`，Claude marketplace 位于 `.claude-plugin/marketplace.json`；两者均以 `agent-workbench` 为 marketplace 名，并从 `./plugins/<plugin>` 读取同一份插件 payload。manifest 使用宿主各自支持的字段，但版本字段必须保持一致；Codex marketplace entry 本身不复制 plugin version。

插件 `impl-package` 的宿主 manifest：

- `.codex-plugin/plugin.json`：skills + hooks（`./hooks/codex-hooks.json`，apply_patch 守卫与 SessionStart capsule）
- `.claude-plugin/plugin.json`：skills + agents（4 个 review-track review agents）

Claude manifest 声明 `./hooks/claude-hooks.json`（Edit/Write/MultiEdit 状态守卫、已绑定实施包的 Agent/Task 派发声明准入与 PostToolUse 自动记 trail，以及 SessionStart capsule；`activate` 经 `CLAUDE_CODE_SESSION_ID` 按 session 绑定）。配置文件使用独立文件名而非自动发现的 `hooks/hooks.json`。

```powershell
codex plugin marketplace add D:\path\to\agent-workbench\plugin-marketplace
codex plugin add impl-package@agent-workbench

claude plugin marketplace add D:\path\to\agent-workbench\plugin-marketplace
claude plugin install impl-package@agent-workbench --scope project
```

插件目录就是安装产物，不执行 build。安装和更新会进入宿主缓存；manifest/marketplace 的版本元数据必须同步，更新后开启新会话。除下述 Codex 一次性诊断/bootstrap 外，Workbench 不包装插件生命周期命令，也不在未授权时修改用户级宿主状态。

## Plugin 生命周期：Agent 直接执行

安装、升级、重装或刷新缓存时，Agent 直接调用目标宿主的原生 CLI。仓库不提供 lifecycle Skill、其他包装脚本或机器专属配置。

执行前先读取插件的 Codex/Claude manifest 与 marketplace entry，确认名称、source 和版本一致；再用宿主的 `plugin list` 查看当前安装状态。读取状态和 `--help` 是只读操作；只有用户明确要求安装、升级、重装或刷新时才修改用户级宿主状态。

```powershell
codex plugin list
claude plugin list
```

### Codex

```powershell
# 首次登记 marketplace（已登记时跳过）
codex plugin marketplace add D:\path\to\agent-workbench\plugin-marketplace

# 安装、升级或刷新本地 cache
codex plugin add impl-package@agent-workbench

# 重装
codex plugin remove impl-package@agent-workbench
codex plugin add impl-package@agent-workbench
```

### Claude

沿用当前安装 scope（`user`、`project` 或 `local`），不要默认为另一个 scope。

```powershell
# 升级或刷新
claude plugin marketplace update agent-workbench
claude plugin update impl-package@agent-workbench --scope <scope>

# 重装
claude plugin uninstall impl-package@agent-workbench --scope <scope> --yes
claude plugin install impl-package@agent-workbench --scope <scope>
```

### Claude 安装态审计（只读）

`scripts/claude_setup.py audit` 是 Claude 宿主唯一的仓库包装入口，且只读：读取 `claude plugin marketplace list --json` 与 `claude plugin list --json`，对插件缓存目录（CLI 报告的 `installPath`）与 `plugin-marketplace/` 源树做 SHA-256 快照对比，并审计 `<claude-home>/skills` 下的 workbench skill 链接与陈旧链接。报告带审计 SHA 供前后对比；退出码 `0` 一致、`2` 有差异、`1` 运行错误。它没有 `apply`：安装、升级、重装仍按上面的原生 CLI 执行，skill 链接修复使用 `scripts/link_skill.py`。默认 home 优先 `CLAUDE_CONFIG_DIR`，否则 `~/.claude`，可用 `--claude-home` 覆盖。快照、差异、链接审计与报告渲染原语与 `codex_setup.py` 共享自 `scripts/host_setup_core.py`。

## Codex 一次性更新诊断/bootstrap

`scripts/codex_setup.py` 是唯一允许包装 Codex plugin CLI 的 lifecycle 入口。它只盘点当前仓库管理的 plugin、skills 和 agents；SHA-256 是内容一致性的唯一依据，UTF-8 文本统一换行为 LF 后计算，二进制使用原始字节，plugin version 只作说明。用户自行安装内容、`plugins/data`、staging 和宿主二进制不在范围内。

```powershell
# 查看 pull 前后的仓库增量；默认 ORIG_HEAD..HEAD
python scripts/codex_setup.py pull-diff

# 先生成全局安装态报告和审计 SHA
python scripts/codex_setup.py audit --output codex-audit.md

# 只有当前状态仍匹配该报告 SHA 时才允许 apply
python scripts/codex_setup.py apply --expect-report <audit-sha> --output codex-apply.md

# Owner 明确批准删除报告中的旧受管 link 时
python scripts/codex_setup.py apply --expect-report <audit-sha> --prune-stale
```

`audit` 永远只读；`apply` 没有上一份报告 SHA 时不能启动。apply 前重新计算 SHA，状态变化即阻断并要求重新 audit。通过门禁后，脚本按 marketplace/plugin → skills → agents inventory → managed review roles 的顺序执行；任一步失败就停止后续写操作，最后重新只读审计并报告残余差异。普通 apply 不覆盖未受管的用户文件；首次明确接管 `agents/` inventory 中已有的顶层 TOML 时，必须追加 `--adopt-agents`。来源被删除后的受管 skill/agent link 默认保留并报告；只有 Owner 明确批准当前报告中的旧 link 时使用 `--prune-stale`。

`--prune-stale` 只处理当前已批准 audit 中 `expected_path=removed from current workbench inventory` 的 skill/agent link。删除前必须一次性预检所有目标仍位于对应 Codex `skills/` 或 `agents/` 目录、仍是 link，且仍指向本 workbench 的对应来源根；任一目标变成真实目录、用户目标、其他 link 或路径发生变化时，整批停止并要求重新 audit。删除只移除 junction/symlink 节点，不删除其目标内容。

脚本优先使用 `CODEX_HOME`，否则使用 `~/.codex`；Windows 使用 junction，macOS/其他 Unix 使用 symlink。`--codex-home` 只在用户显式指定目标或测试时使用。

## Impl-Package agent profiles

### Codex agent inventory

仓库根目录 `agents/` 是个人 Codex agent 的来源目录：子目录继续按目录 link 投影到 `$CODEX_HOME/agents/<name>`，顶层 `*.toml` 由 `codex_setup.py` 投影到 `$CODEX_HOME/agents/<name>.toml`。`frontend-worker`/`backend-worker` 采用薄壳模式：方法唯一源是 `skills/<name>/SKILL.md`（经 `link_skill.py` 链入各宿主），`.toml` 的指令只引用该 skill 并保留载体契约（并行边界与返回格式）。新增或删除 inventory 条目不需要修改 setup 脚本；audit 会自动发现变化。现有未受管目标首次接管时使用：

```powershell
python scripts/codex_setup.py apply --expect-report <audit-sha> --adopt-agents
```

`--adopt-agents` 只允许当前仓库 inventory 中的顶层 TOML 进入受管状态，仍受审计 SHA、路径安全和 post-apply audit 约束。

Claude 插件根目录的 `agents/` 由 Claude 原生扫描；`impl-package/.claude-plugin/plugin.json` 显式声明四个 Markdown agent 文件。安装后可在 `/agents` 中确认四个 `review-track-*` profile。

Codex 当前插件 manifest 不支持 `agents` 字段，不能把它加入 `.codex-plugin/plugin.json`；否则不能保证插件通过宿主校验。Codex 角色使用全局 `$CODEX_HOME/agents`（未设置时 `~/.codex/agents`），由插件内的显式投影脚本安装：

```powershell
python plugin-marketplace/plugins/impl-package/scripts/install_codex_agents.py --global
```

脚本只生成 `review-track-code.toml`、`review-track-spec.toml`、`review-track-safety.toml` 和 `review-track-architecture.toml` 四个已知文件；默认拒绝覆盖不同内容，`--force` 只更新带有本包管理标记（或本包旧格式）的这些目标，并拒绝符号链接或 Windows reparse point。四个 Codex role 与 `do-review` 的 leaf-agent 名称一致，插件升级后需重新运行脚本；项目级 `.codex/agents` 不属于本安装目标。

| Codex role | Model | Reasoning effort |
|------|------|------|
| `review-track-code` | `gpt-5.6-sol` | `high` |
| `review-track-spec` | `gpt-5.6-sol` | `medium` |
| `review-track-safety` | `gpt-5.6-sol` | `medium` |
| `review-track-architecture` | `gpt-6.1-terra` | `high` |

这些固定档位同时用于 `initial` 和 `terminal-final`；`finding-closure` 不使用这些 track role，仍由独立 `luna-worker` 处理。

| 平台 | 链接类型 |
|------|----------|
| Windows | 目录 **junction**（`mklink /J`） |
| Linux / macOS / 其它 Unix | 目录 **symlink** |

支持宿主：

- `agents` → `~/.agents/skills`（跨宿主共享的 Agent Skills 约定目录，非单一宿主）
- `claude` → `~/.claude/skills`
- `codex` → `~/.codex/skills`
- `hermes` → `$HERMES_HOME/skills/workbench`（`HERMES_HOME` 未设置或为空时 `~/.hermes/skills/workbench`）

Hermes 宿主有两点与其它宿主不同，均由 `link_skill.py` 的 `HOST_HOME_ENV` / `HOST_SKILLS_SUBPATH` 表驱动：

- **宿主根来自环境变量**：Hermes 的 home 由 `HERMES_HOME` 指定（Windows 上常见为 `D:\hermes`），它本身就是 home，不再拼 `.hermes`。`--home`（测试覆盖）优先级高于环境变量。
- **链接落在 `skills/workbench/` 子目录**：Hermes 按目录给 skill 分类，workbench 来源的 skill 因此聚成独立的 `workbench` 分类，便于审计和整批卸载；Hermes 的 skill 名取自 frontmatter `name`，与目录层级无关。Hermes 的 skill 扫描使用 `os.walk(followlinks=True)` 并带环路保护，junction/symlink 可被正常发现。

Hermes 另有原生的 `skills.external_dirs` 配置项，可直接挂载整个 `skills/` 目录；本仓库不走这条路，因为它会把全部 skill 一次性塞进每个会话的 skill 索引，失去按需安装的粒度。

## 调用方式

```bash
# 单个 skill → 一个或多个宿主
python3 /path/to/agent-workbench/scripts/link_skill.py git-commit --host claude
python3 /path/to/agent-workbench/scripts/link_skill.py git-commit --host claude codex
python3 /path/to/agent-workbench/scripts/link_skill.py git-commit --host hermes

# 全部顶层 skills/*
python3 /path/to/agent-workbench/scripts/link_skill.py --all --host claude

# 自定义目标 skills 目录
python3 /path/to/agent-workbench/scripts/link_skill.py git-commit --to /path/to/skills

# 只拆整树 link、建真实目录，不装 skill
python3 /path/to/agent-workbench/scripts/link_skill.py --migrate-only --host claude

# 卸载宿主侧 link（不删除 workbench skills/ 源头）
python3 /path/to/agent-workbench/scripts/link_skill.py git-commit --unlink --host claude
python3 /path/to/agent-workbench/scripts/link_skill.py git-commit --uninstall --host claude codex
```

stdout 末行是 JSON summary（含 `platform`、`link_kind`、各 host 的 `linked|skipped|conflict`）。
`--json` 时只打印该对象（仍不混入其它噪音）。

退出码：`0` 成功/仅 skip；`2` 有 conflict；`1` 参数错误或拒绝操作。

## 安装粒度

| 来源 | 目标 | 机制 |
|------|------|------|
| `skills/<name>/` 或顶层 bundle 目录 | `<host>/skills/<name>` | Win junction / Unix symlink |
| `--all` | 每个**有效**顶层 `skills/*` 目录一项 | 同上 |

- **有效目标**：目录树内递归存在至少一个 `SKILL.md`（可在子目录；根目录可以没有）。无 `SKILL.md` 的空壳目录不链接、`--all` 会跳过。
- Bundle（如 `skills/lark-skills/`）按**顶层目录**链一次，内部子 skill 随目录暴露。
- 多公开 skill 套件应迁入 `plugin-marketplace/plugins/`；`impl-package` 不通过本表的 junction/symlink 暴露。
- **不**再把整个 `skills/` 挂成一个 junction。
- v1 **不**安装 `agents/`、`commands/`，不改项目 `.gitignore`。

## 整树迁移

若 `<host>/skills` 本身是指向**本 workbench `skills/` 根**的 junction/symlink：

1. 删除该 reparse/symlink 节点（不删 workbench 内容）
2. 创建真实目录
3. 再写入 per-skill link

若 link 指向**其它**路径：拒绝修改并报错。

## 冲突策略

非破坏：

- 目标不存在：创建 link
- 目标已是指向同一源的 link：`skipped`
- 目标存在且不同：`conflict`，不覆盖（无 `--force`）

## 独立 MCP 注册脚本

`discuss-ledger` MCP 仍用独立脚本，与 `link_skill.py` 无关：

```bash
bash /path/to/agent-workbench/scripts/install-discuss-ledger-mcp.sh /path/to/project codex claude
```

```powershell
powershell -ExecutionPolicy Bypass -File D:\path\to\agent-workbench\scripts\install-discuss-ledger-mcp.ps1 D:\path\to\project codex claude
```

## 维护要求

新增宿主时同步更新：

- `scripts/link_skill.py` 的 `HOST_NAMES` / `host_skills_dir`（宿主 home 由环境变量决定时加 `HOST_HOME_ENV`，链接需落在子目录时加 `HOST_SKILLS_SUBPATH`）
- `tests/test_link_skill.py`
- `README.md`
- 本文件
