# Codex 编排、审批与跨 Runtime 会话

## Codex 运行时平台编排、在线审批与临时 MCP 令牌

- **部署配置与智能体校验（`configuration.py`、`agents/service.py`）**：`codex_settings()` 解析 `[codex]` 配置段（`enabled`、`codex_bin`、`auth_mode`、`codex_home`、`mcp_base_url`、`network_access`、`startup_timeout_seconds`）。`agents` 创建/更新及 `sessions/preparation.py`、`runs/submission.py` 统一支持 `native` 与 `codex` 两类 `runtime_type`；Codex 智能体校验绑定工具必须属于无状态只读白名单 `READ_ONLY_TOOL_NAMES`，并校验绑定技能声明的 `required_capabilities` 在 Codex 静态能力矩阵中均为 `supported`。
- **受控 `CODEX_HOME` 与会话绑定（`sessions/codex_bindings.py`）**：每个 Codex 会话的 `CODEX_HOME` 置于 `<workspace_root>/.codex_homes/<tenant_id>/<session_id>`（位于会话可写 `workspace/` 与 `outputs/` 之外，目录隔离不保证宿主读取隔离）。`runtime_session_bindings` 记录 `(session_id, runtime_type='codex', runtime_scope='app_server') -> thread_id`；`sessions/actions.py` 与 `sessions/fork.py` 在完整尾部消息分支时写入 `pending_fork_from_thread_id`，`copy_session_codex_home` 在分支首轮启动前仅复制父会话绑定线程的 rollout 文件；消息回退清除旧绑定以从截断后历史开启新线程；`sessions/deletion.py` 永久删除会话时一并清理 `.codex_homes` 目录。
- **在线驻留审批（`runs/approvals.py`、`runs/store.py`）**：在保留 Native 离线快照挂起恢复（释放租约、批准后重投 Outbox）的同时，新增 `begin_inline` 与 `poll_or_consume_inline`。当 `RunRecord` 仍持有未过期 `lease_owner` 时，进入 `waiting_approval` 不断开 Worker 租约；`approvals.resolve` 检测到活跃租约时仅将审批置为 `approved` / `rejected`、支持 `remember='session'` 写入 `ActionGrantRecord` 并经 `publish_signal` 唤醒驻留协程，由 `poll_or_consume_inline` 原子消费决策并将 Run 切回 `running`。
- **Run 作用域临时 MCP 令牌（`mcp/run_tokens.py`、`mcp/http.py`）**：不新增数据库表，在 `NativeRunStateRecord.progress["_mcp_bridge"]` 中存储单次 Run 的 `nxr_` 随机令牌 SHA-256 哈希、只读工具白名单交集、绑定知识库 ID 与过期时间。`/mcp/{id}` 的 `_EndpointAuthMiddleware` 识别 `nxr_` 前缀后校验路径 `{id} == run_id`、Run 处于活跃状态（`running` / `waiting_approval`）、未请求取消且哈希常量时间匹配，随后构造 `EndpointScope` 复用现有无状态只读工具分发层；Worker `finally` 与终态推进双重撤销令牌。
- **线程替换事务**：Worker 保存加载时的绑定 ID、更新时间与线程 ID。平台在活动租约下锁定会话并核对绑定，竞争失败时中断，成功替换与重建事件一起提交。仅恢复原线程时也复核版本。认证、过载及 ID 不一致时保留原绑定。

#### 跨 Runtime 会话

编辑智能体的 Runtime 后，新提交使用新配置。启动和模型调用前校验提交时的 Runtime，防止旧任务误用新执行器。准备历史排除后续排队请求。会话在 Run 开始时记录实际 Runtime。Codex 绑定使用 recovery_capabilities 保存待确认 Run 或已确认消息序号、授权消息标识摘要与配置摘要。事务在发送前撤销旧确认，在成功完成且授权和版本仍有效时发布确认。关联来源改变、分支父线程已推进、旧绑定无确认时使用授权历史重建。启动阶段临时故障保留原绑定。

轨迹读取在同一事务检查 Run 可见性与当前依赖授权。来源失效时仅查询状态和计量等非正文列。包含来源依赖的记录对非执行主体隐藏快照。来源分类通过固定名称映射，不公开插件键。事件仓储仅对含来源信息的页追加授权检查。SQLite 事件、轨迹、进度与终态写入在首次读取前预占写锁，避免与并发轮询争用时发生读写锁升级失败。

### Codex 技能兼容性

技能目录和智能体发布共用 `skills.codex.unsupported_codex_capability`。按声明顺序检查当前版本的 `required_capabilities`，返回首个未验证或不支持的能力。目录提示不会授予执行权限。发布按实际绑定版本重新检查本地执行、能力矩阵与工具依赖。

临时 MCP 按令牌摘要、租约和运行主体恢复智能体，每次复核工具绑定、上下文来源与技能版本，正文和附件复用技能服务。长期端点不继承运行身份。`tools/list` 按端点白名单返回原名。`tools/call` 先校验入口授权，再按 `ENDPOINT_ACTIONS` 匹配只读动作并校验对应参数，沿用原主体和知识库范围。旧操作名继续独立鉴权，无需迁移数据库。进度快照保留令牌摘要与写入回执。

`runs.codex_skills.SkillOperation` 在审批前读取草稿及基线，提交事务内复核绑定、资源授权、版本与草稿摘要。按运行、线程、回合和调用标识去重，参数不一致时拒绝，结果仅持久化最小回执。平台个人草稿的创建、扫描、保存、回滚仍由原技能服务负责。
