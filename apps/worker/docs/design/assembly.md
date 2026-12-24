# 上下文装配、模型路由与工具结果

## 上下文组合

`execute_native` 调用平台的 `ContextPreparationService.prepare_async`：短 DB 阶段使用数据库池，外部记忆等待使用独立线程，不持有 SQLAlchemy Session。外部同步 hook 的执行和排队共用四个容量令牌，超时后直到底层函数实际结束才释放，迟到结果不提交；snapshot/prefetch 共享八秒 deadline。外部记忆实现可用 `register(provider, generation="version")` 声明稳定版本以复用重启前快照，不指定时采用进程实例版本并安全重建。暂时暂停调用与撤销提供方权限分开，短暂故障不会让已有合法快照被误判为撤权。

Native 按本轮绑定、工具组开关与权限加入英文 `workspace.paths`（`## Workspace`），排在 `system_catalog` 前端。它说明用户在右侧栏直接可见的个人工作空间 `/workspace`（含 `/workspace/projects`、可直接读写并自定义子目录的 `/workspace/data`、`/workspace/uploads` 与根目录自定义文件）和本轮交付目录 `/outputs`，不注入工作区 `AGENTS.md` 项目规则。开放技能创作和文件工具时说明 `/workspace/skill-drafts/<name>/`。工具权限仍由网关校验。

内置处理器仍进程级共享，`ToolRegistry.fork()` 为每个 Run 创建独立注册映射，MCP 注册不修改共享 builtin 表；发给模型的 schema 深拷贝。初始目录授权支持一次批量操作，调用时再检查资源或 MCP 当前状态。MCP 使用服务绑定和当前 schema/风险指纹授权，不伪造普通工具 ResourceBindingRecord ID。

可信应用可通过 `execute_native(..., context_providers=registrations)`（同步 `run_once` 或 `run_async.execution_options` 同样支持）传入 ProviderRegistration。注册时明确 name、generation、lifetime、大小、超时与 system_allowed；会话/Run 资料按来源校验后复用，step 资料随模型 step 生成。应用停用实现时从组合入口移除该注册并调用 `unregister_plugin_generation`，其旧来源在下一请求失效；重新部署的 generation 必须显式一致才能复用。该入口不接受模型参数、上传路径或任意第三方代码。

Native 主任务和子任务网关均延迟工具结果外置：先保存公开原文，由运行时请求装配根据整请求预算判断；子任务 ChildStore 将必要外置委托给父 Run 的持久调用账本，子任务消息仍只在内存。现有分页工具和授权边界保持，普通结果不额外生成读取调用。

`model_routing.py` 维护进程级 `CooldownRegistry`，由 `run_async` 注入主模型、备用模型、子代理与上下文压缩摘要模型，并由 GraphRAG 对话和 Embedding 客户端取得同一实例；路由键优先使用 `profile:{model_profile_id}`，读取模型 Profile `options` 中的可选 `max_concurrency` 与 `min_request_interval_ms` 作为并发和请求节奏上限。Profile 未设置并发上限时使用 `[model].max_concurrency` 部署默认值（`0` 表示不设静态上限，缺省值）。因此前台 Run 与后台 GraphRAG 构建共享限流冷却、静态并发限制与 AIMD 恢复状态；后台作业线程与 worker 事件循环共同访问线程安全的注册表。该状态不跨 worker 进程。

### 会话上下文和 Runtime 切换

Worker 将平台快照和已获授权的插件贡献一并传入选定执行器。Codex 在读取绑定或复制分支文件前复核租约及上下文权限，在绑定事务和发送 Turn 前再次校验。准备时已撤权的来源不参与重建，准备完成后发生撤权则停止本次执行。已排队请求的 Runtime 与智能体当前配置不一致时禁止自动切换。新请求可通过智能体配置在 Native 和 Codex 间切换，沿用平台授权的会话历史。
