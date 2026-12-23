# 设计

## 1. 系统提示词顺序与前缀缓存分层

沿用 GenericAgent 的系统消息与任务分离，参考 WeKnora 按能力选择段落和 DeepSeek Harness 稳定排序。按变化频率从低到高排列 `system` 块：

- `system_static`：
  - `native:core` (`order=-1`)：`## Core behavior`
  - `agent:instructions` (`order=0`)：`## Agent role`（非空时注入）
  - `native:communication` (`order=1`)：`## Communication`
  - `channel:locale` (`order=2`)：渠道语言要求（配置时注入）
  - `native:environment` (`order=3`)：`## Environment\nCurrent date: YYYY-MM-DD (UTC).`（Native 主会话准备时按天生成，同日多轮对话字节稳定）
  - `native:reference` (`order=4`)：`## Reference information`（存在记忆或可读知识库时注入）
- `system_catalog`：
  - `workspace.paths` (`order=10`)：英文 `## Workspace` 段落，描述 `/workspace`、`/workspace/data`、`/outputs`、可选 `/drafts/<name>/`、内部受管目录（`sessions`、`home`、`skills`、`tmp`）禁令及当前 `tool_access` 要求。不注入 `workspace.rules`，Native 启动不再调用 `confirmed_rules` 拦截 `AGENTS.md`。
  - `skills:catalog` (`order=20`)：`## Skills` 与 `### Available skills`。`build_skill_index` 先排列智能体显式绑定技能再排列用户私有技能；开启 `search_skills` 且总数超过 5 项时内联前 5 项并提示 `Showing 5 of N available skills. Find others with the skill tool (action "search" and a query).`，未截断时不附加部分列表后缀。
  - `knowledge:catalog` (`order=30`)：`## Knowledge` 与 `### Available knowledge bases`。
  - `native:memory` (`order=34`) + `memory:resident` (`order=35`) + `memory:external_snapshot` (`order=36`)：将 `## Memory` 规则沉底至 `system_catalog` 末端；`Snapshot.resident_text` 直接产出无 `<user_memory>` 标签、多行保持两空格缩进的 Markdown 列表项，紧接在 `## Memory` 规则下方，同时保留 `memory:resident` 独立块的来源依赖账本与 `SessionMemorySnapshotRecord.index_text` 的既有持久化格式。
- Wire-only 尾部（`ContextAssembler.view`）：
  - `## Progress updates`：统一复用 `nexus_runtimes.prompts.PUBLIC_PROGRESS_HINT`，消除双份常量定义。
  - `## Tools on request`：仅列出当前未激活但已授权的可点名场景工具。

## 2. 工作区 `/workspace/data` 与技能持久数据目录

- `nexus_core.workspace.MANAGED_DIRECTORIES` 收窄为 `{"skills", "sessions", "home", "tmp"}`：
  - `nexus_sandbox.paths.resolve` 允许 `/workspace/data` 及其任意子路径通过常规越界、非硬链与真实路径校验；
  - Docker 与 bwrap 容器不再对 `/workspace/data` 挂载只读 `--tmpfs` 遮蔽，使 `/workspace/data` 与 `/data`（`$NEXUS_DATA_DIR`）指向同一用户持久数据目录；远端沙箱打包与同步自然包含 `workspace/data`。
- `DurableRuntimeStore.exec_skill` 与 `SandboxManager.prepare_mounts` 移除将 `NEXUS_DATA_DIR` 改写为 `.../skills/<skill_id>` 及强制创建 `data/skills/<skill_id>` 的逻辑，保留 `data` 挂载根非符号链接校验（`data.resolve() == data`）与 `O_NOFOLLOW` 属主保护。技能脚本直接使用 `$NEXUS_DATA_DIR` 或 `/workspace/data` 下的自定义目录。

## 3. 单一公开工具协议收敛与运行反馈对齐

- **移除历史网关分支**：Native 主会话直接实例化 `PublicGateway`，移除 `public_tools_v2` / `compact_tools` 状态判断与废弃的 `nexus_tools.compact.CompactGateway`；`SubagentRunner` 同样改用 `PublicGateway`（设 `selection_strategy = 'stable'` 使短周期子任务首轮即可调用父智能体委派的全部公开工具与扩展工具），底层 `AuthorizedToolGateway` 继续作为执行管线基类及 Codex MCP `toolbox` 分发底座。
- **单一公开工具提示词**：`DurableRuntimeStore.project_tool_output` 与 `AuthorizedToolGateway._externalize` 统一提示 `Call read(mode="output", handle="<id>", offset=0)`；`ContextAssembler.freeze` 与 `compact` 统一输出 `use history(action="read", session_id="current", message_id="<source_id>")`；`skills.py` 的草稿与搜索回执统一提示 `skill(action=...)`；`tool_history.py` 同步保护并标记 `skill(action="load")`；`ToolProjection.fit` 识别公开读取器避免重复外置。
- **工作记忆与循环守卫**：`RunOrchestrator` 仅在无工具调用或含显式 `<summary>` 时向 `WorkingMemory` 记录文本，避免复读工具轮过渡短句；`WorkingMemory` 根据 `memory_enabled` 与 `can_ask_user` 过滤无效的周期提醒；`ToolLoopGuard` 提醒统一为英文协议文本。模型质量通过真实供应商另行验收。
