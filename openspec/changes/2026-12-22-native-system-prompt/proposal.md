# Native 系统提示词与工作区数据目录优化

统一 Native 任务执行、环境日期、工作区、回复和证据要求，按授权上下文与缓存稳定性分层装配系统提示词，将主会话与子智能体收敛为唯一的公开工具协议（移除 `public_tools_v2` / `CompactGateway` 历史兼容分支），并放开 `/workspace/data` 直接编辑与技能持久数据的自定义子目录组织。

## 变更范围

1. **系统提示词分层与统一结构**：
   - 统一 `system` 消息各段为清晰的英文 Markdown 二级标题（用户角色设定、记忆条目等业务数据保留原文），补充按天静态的 `## Environment` 日期锚点，合并重复定义的 `PUBLIC_PROGRESS_HINT` 并归入 `## Progress updates`。
   - 移除 Native 启动时的 `workspace.rules`（`## Project rules`）注入与内联确认拦截。
   - 将常驻记忆去掉冗余的 `<user_memory kind="resident">` 标签与重复中文说明，直接以 Markdown 列表合并沉底至 `system_catalog` 末尾的 `## Memory` 章节，使公共静态块与 Agent 级目录（`Workspace`、`Skills`、`Knowledge`）排在个性化记忆之前以提升前缀缓存复用。
   - 技能目录优先列出智能体显式绑定技能（其次个人私有技能），仅在列表实际发生截断时提示使用 `skill(action="search")` 查找其余技能。
2. **工作区 `/workspace/data` 与技能自定义数据目录**：
   - 将 `data` 从受管屏蔽目录 `MANAGED_DIRECTORIES` 中移出，允许文件工具、终端与工作区侧边栏直接读写和编辑 `/workspace/data` 下的文件与自定义子目录。
   - 解除 `run_skill` 强制将 `NEXUS_DATA_DIR` 拼接锁死到 `data/skills/<skill_id>` 的限制，使技能脚本可在 `data`（`/workspace/data` / `$NEXUS_DATA_DIR`）下自由组织与共享自定义目录，同步更新 `## Workspace` 与技能工具说明。
3. **单一公开工具协议收敛与运行噪音消减**：
   - 移除 `public_tools_v2`、`compact_tools` 运行状态分支与废弃过渡网关 `CompactGateway`；Native 主会话与 `SubagentRunner` 子智能体统一使用 `PublicGateway`。
   - 技能工具回执、超预算外置工具结果占位符与压缩摘要历史回查提示去除新旧双分支，统一输出公开工具调用语法（`skill(action=...)`、`read(mode="output", ...)`、`history(action="read", ...)`），防递归外置与技能裁剪保护同步识别公开工具名。
   - 工具循环守卫提醒统一为英文协议文本；`WorkingMemory` 跳过无 `<summary>` 的中间工具过渡话术复读，并按当前 Run 的实际记忆与 `ask_user` 能力裁剪周期提醒。

## 非目标

- 不改变工具与资源的实时数据库授权、审批策略及计费模型。
- 不改变默认 `PublicGateway.selection_strategy = 'dynamic'` 与末轮撤下工具协议边界。
- Codex 适配器现有的 `AGENTS.md` 项目规则发现与运行模式保持不变。
