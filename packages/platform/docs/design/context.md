# 上下文来源、授权与预热

## Native 主会话系统提示词

`runs/native_prompt.py` 生成基础执行规则、可选智能体角色、回复要求、可选渠道语言与按天静态日期（`## Environment`）。公共工作区（`## Workspace`）、技能（`## Skills`）和知识库（`## Knowledge`）目录排在个性化记忆之前以保护前缀缓存；常驻记忆去除 `<user_memory>` 包装标签，直接以 Markdown 列表置于沉底的 `## Memory` 章节下，外部记忆提供方快照保留 `<user_memory source="provider:...">` 围栏并按键补齐规则。仅在知识库工具组开启且具备检索权限时说明搜索动作。Native 不注入工作区 `AGENTS.md` 项目规则。原始资料保留来源、消息角色和权限依赖。Codex 独立装配。

Native 只在请求副本上追加统一的 `## Progress updates` 公开进度要求和本轮未激活的可点名工具（`## Tools on request`），已提供的工具通过定义说明用途。最后一轮省略工具发现提示。

## 对话上下文装配与来源授权

`runs/preparation.py` 的 `ContextPreparationService` 组织准备流程：`ExecutionPreparer` 在短事务读取授权、版本、水位与本地目录；外部记忆 snapshot/prefetch 在事务外、数据库线程池之外执行；最后短事务复核租约、取消、水位和来源权限后发布 `run.started`。水位变化最多重建一次，再次变化以 `context_changed` 结束。没有外部工作时，读取和最终提交共用同一个短事务，不重复开启事务和读取授权。

`runs/context_catalogs.py` 分别提供 MemoryContextProvider、SkillCatalogProvider、KnowledgeCatalogProvider，返回具名且带来源依赖的块。技能正文保持按需加载；目录只展示当前可见的绑定或私有技能（智能体显式绑定技能优先于个人私有技能），Native 采用 `## Skills` 触发与优先级原则及 `### Available skills` 列表（开启搜索且超过 5 项时内联前 5 项，仅在列表实际发生截断且开启搜索时注明已展示数量并提示用 skill 工具 search 查询其余可见技能），不重复公开工具参数调用语法；知识库目录记录用户可读依赖。`authz/resource_batch.py` 批量读取资源注册、共享授权和内置禁用事实，等价保留本空间优先、系统内置回退和共享权限规则，只在当前操作内使用。少量历史资源沿用标量查询；大量资源和初始工具目录使用分批读取，实际执行仍重新授权。

`runs.context_manifest` 保存版本、来源依赖、块摘要、工具摘要与当前请求摘要。`run_context_blocks` 仅保存没有原始消息行的 provider 贡献，保证同 Run 等待恢复复用原字节；普通消息不复制到该表。会话记忆与技能快照的 `context_schema_version` 不是 1 或 `context_dependencies` 为 NULL 时视为旧格式，在当前授权下重建。普通发布不改变冻结内容；删除、停用、过期、撤权使内容安全失效。已注入当前 Run 的来源失效时返回 `run_authorization_denied`，不试图从助手自由文本移除衍生事实；新 Run 隐藏来源失效的历史，摘要和检查点也不能绕过来源限制。

`runs/context_access.py` 在 `model.started`、真实重试的 `model.attempt` 与辅助摘要发送前复核用户、成员、Agent、模型和来源。历史来源按主体与记忆策略分组，正常路径批量检查合并后的依赖；失败时细分来源，避免误隐藏无关历史。撤权以该次数据库读取快照为边界，已经发送的请求无法撤回。权限结果不进入跨请求缓存。模型分支及 `search_conversations`/`read_conversation` 工具通过 history 引用保存原 Run 的传递来源；校验迭代展开并去重，来源删除、旧格式或跨主体/空间时拒绝沿用，避免复制消息或摘要清除资源限制。

历史查询按 Hermes 的续接机制保留摘要切点后全部授权消息，包括历史 Run 的完整工具交换；摘要覆盖区先验证全部来源再跳过。历史工具行仅作为上下文，不重新执行。无摘要的长历史分批读取，不能静默截断未覆盖消息。进程内按租户、会话和每 200 个序号分段，仅以不可变消息 ID 复用追加写入的正文。每次从数据库读取切点后的可见 ID、角色、Run 与元数据，按 400 个 ID 批量补正文，缺行拒绝发布。替换正文必须分配新 ID。LRU 上限 256 段、单段 256 KiB、总计 32 MiB（序列化大小），闲置 900 秒失效。队列过滤、来源检查与最终水位复核独立执行。

同一准备事务共享 Agent 绑定查询和记忆当前版本读取，更新记忆使用时间后丢弃该读取结果。租户与成员改为一次连表读取，空间记忆设置同时服务开关与提供方选择；一批 `run_events` 只分配一次序号；历史来源中的本空间资源一次批量校验，共享、内置和缺失资源仍按原优先级逐项复核。外部贡献未改变块集合时复用初次组装的快照。轨迹统计不参与 assembly_id，也不进入模型输入。

`context.assembled` 记录来源摘要、大小、准备耗时和请求估算，不保存正文；`model.started`/`model.attempt` 关联 assembly_id。`context.provider_failed` 只含 provider 名与错误码。MCP 的有效 schema/风险指纹也作为来源依赖，改变风险要求或禁用服务后旧声明不能继续发送。工具 schema 在 Run 内冻结摘要，等待恢复时使用规范化 JSON 检查一致性，恢复出的不同声明以 `context_prefix_changed` 拒绝。新增上下文写事务在 SQLite 先取得写入保留锁，再读取账本和校验租约，避免与嵌入式 worker 续租并发时发生读锁升级失败；PostgreSQL 继续使用 Run 行锁。

迁移将已有执行记录的未知来源账本标为 schema_version=0，后续不回放给模型；原始消息与受授权审计仍保留。插件可用 resource 依赖声明注册资源的 UUID、版本和 read/use 权限，每次请求重新校验跨空间授权。

### 手动记忆来源

`POST /api/v1/tenants/{tenant_id}/native/memory` 经认证上下文确定空间和所有者。`create_manual` 在同一事务中筛查正文、检查重复与拒绝墓碑、创建 `origin=manual`、`scope=user:<owner UUID>` 的草稿并通过现有 `review` 执行明确发布与容量校验。手动提交没有 Run，草稿和版本的 `source_run_id` 可空，其他来源仍保留真实 Run。读取返回空来源而非伪造运行记录；归档仍使用已有所有权校验与历史保留。

### 提示缓存与动态上下文

准备阶段将会话检查点装配为完整历史后的 `user/turn_tail` 参考块，避免更新检查点改变 system 前缀；仍保留原始历史、来源依赖与每次实际模型请求前的权限复核。技能和知识库目录先于个性化常驻内容；知识库目录按稳定 ID 排序，不受展示置顶顺序影响，但名称、说明和可见性变化仍实时生效。Run 内冻结的工具及普通更新语义不变。

运行时参考块携带 `context_source`；确定性裁剪和模型摘要只将真正的用户/历史消息作为任务边界，尾部检查点、召回资料和工作锚点不能使最新用户请求被当作旧历史压缩。

local 档位的执行可用性由全局启用、部署 allow_local 与暂停状态决定，不查询隔离验收作为准入条件，也不受认证模式限制。技能脚本仍按版本、绑定、主体和工具权限检查，执行时对 local 使用 argv；档位详情不返回 local 的网络或 CPU/内存/PID 隔离保证。

### 个人对话显示偏好

`auth/preferences.py` 在既有 `users.preferences` JSON 内保存 `chat_display`，包含 `mode`（new/all/verbose/off）、`friendly_tool_labels`、`auto_collapse`。已认证用户只能更新自身偏好；局部字段合并，null 清除整块，未知字段和非法枚举或布尔值拒绝。不涉及表结构或 Runtime 行为。API 沿用 `PUT /api/v1/auth/me/preferences` 及 Cookie 写入的 CSRF 约束；缺省显示值由客户端采用 new/true/true。

### 会话准备预热

`POST /tenants/{tenant_id}/sessions/{session_id}/prepare` 刷新本人已有会话的准备缓存，`POST /tenants/{tenant_id}/agents/{agent_id}/prepare` 预热欢迎页选择的智能体。Codex 默认模式跳过资料预热，按绑定和当前权限经 MCP 访问资源。客户定制复用 Native 提供器，按授权构建上下文。缓存有效期 10 分钟，数据库按空间、成员、智能体及可选会话隔离；刷新事务原子替换缓存代次。欢迎页条目可用于首个 Run，后续优先使用会话条目。缓存仅保存静态技能目录和常驻记忆及来源依赖，读时重新校验权限；按输入搜索、外部提供方调用和执行恢复使用既有流程。准备命中与耗时记录在 `context.assembled` 和首个主模型请求轨迹。部署前执行平台 Alembic 迁移 `a1b2c3d4e5f7`。
