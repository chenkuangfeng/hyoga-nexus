# 会话、事件与持久化

**数据表**：

| 表 | 用途 |
|---|---|
| `users`、`tenants`、`tenant_memberships` | 身份、空间与成员角色 |
| `agents`、`agent_draft_bindings`、`agent_versions`、`agent_resource_bindings` | 智能体、草稿绑定、不可变版本、资源绑定 |
| `platform_resources`、`resource_grants` | 资源登记与空间间显式共享 |
| `sessions`、`messages`、`session_checkpoints` | 会话、消息（assistant/tool 消息带内部 Runtime 元数据）、旧版工作检查点（仅保留历史数据）。历史 Run 只回放 user 与最终 assistant 行，tool 行仅属于其所在 Run |
| `runtime_session_bindings` | 平台会话与外部 Runtime 会话 ID 的映射 |
| `runs`、`run_events`、`outbox_records` | 运行、事件（sequence 游标）、Outbox 队列（多租户派发载体） |
| `runtime_epoch`、`session_admissions` | 派发账本：进程代际、会话入队记录（queued、started、unknown、terminal） |
| `session_snapshots`（或会话表快照列） | 版本化的会话状态快照（JSON，v2）与水位 |
| `native_run_states`、`run_directives` | Native 预算累计与运行指令 |
| `run_input_requests`、`action_approvals` | 等待输入的问题与回答；单次审批 |
| `tool_invocations` | 工具调用记录（幂等键、副作用标记、结果状态） |
| `tool_outputs` | 超过 `tool_output_inline_limit` 的工具输出原文，按 Run 隔离；模型只见预览与句柄，经 `read_tool_output` 分页读取，每次读取写审计 |
| `memory_drafts`、`memory_entries`、`memory_versions`、`memory_tombstones`、`memory_fts`（仅 SQLite）、`context_summaries` | 记忆草稿、已发布条目与版本、被拒绝内容的墓碑、SQLite 关键词索引（派生，可由当前版本重建）；上下文摘要为追加式（每行 `supersedes_id` 指向被替代的行，只有切点前移才写入，原行不改写） |
| `model_profiles`、`model_profile_versions`、`model_providers`、`provider_models`、`model_defaults`、`native_preferences` | 模型配置版本、供应商、默认与偏好 |
| `provider_credentials`、`credential_references` | 加密凭据与凭据引用 |
| `audit_records` | 审计记录 |
| `action_grants`、`run_snapshots` | ActionGrant；等待审批时的版本化运行快照 |

**Watchdog 事件**：`run.watchdog_alert`（payload：`rule`、`observed`、`threshold`）与 `run.watchdog_ack`（用户选择继续等待）。`tool.started` 的 payload 含 `signature`（工具名加参数摘要，不含原始参数）。Run 响应的 `attention_required` 由事件派生：最新的告警晚于所有非 Watchdog 事件与确认事件时为 true，因此不需要额外列或迁移。确认接口为 `POST /tenants/{tenant_id}/runs/{run_id}/watchdog/acknowledge`（202，返回 Run 视图），终态 Run 上不写入确认。

**派发账本**：所有部署共用同一套规则，只有存储后端不同。
- `runtime_epoch`：每次进程启动递增，所有账本写入带当前 `owner_epoch`；过期 epoch 的写入返回 `stale_epoch`。
- `session_admissions`：状态为 `queued`、`started`、`unknown`、`terminal`。领取用条件更新 `UPDATE ... SET status='started', owner_epoch=:e WHERE id=:id AND status='queued'`，rowcount 必须为 1；按 `seq` 取队首。会话存在 `started` 或 `unknown` 记录时不领取。
- 启动恢复：`owner_epoch` 小于当前值的 `started` 与执行记录转为 `unknown`，会话阻塞，不自动重放。解除入口：`POST /tenants/{id}/runs/{run}/resolve-unknown`（Run 所有者与租户 owner / admin，幂等）、`GET /tenants/{id}/admissions/unknown`、命令行 `list-unknown` / `resolve-unknown`，均记审计；定时任务会话在启动恢复时自动解除，`[platform].auto_resolve_safe_unknown`（默认关闭）开启后无未完成副作用调用的 Run 也自动解除；会话消息接口返回 `blocked`，前端提示并提供解除按钮。
- 忙时排队：会话已有执行中的 Run 时，新提交的 Run 以 `queued` 入队，接口返回 202，`run.queued` 事件与响应带 `queue_position`（1 表示下一个执行）。每会话排队上限 32，超限返回 409 `session_queue_full`，不写入任何记录。
- 派发：worker 在 Run 开始前检查 FIFO 队首。不是队首、会话被 unknown 阻塞、或领取冲突时，释放 Outbox 租约并延后 2 秒再次投递，Run 保持 `queued`，不写失败事件。
- 默认不打断。打断与转向不是提交的默认行为；用户显式取消通过取消接口完成。取消排队中的 Run 时，其 FIFO 位置由终态写入释放，后续条目前移。全局活跃会话上限 `max_concurrent_sessions`（`configs/nexus.toml [platform]`，缺省 8）：提交一个新会话时，若已有该数量的会话持有 queued、started 或 unknown 记录，返回 503 `session_capacity_exceeded`，不写入任何记录。同一会话的后续 Run 不占新名额。多进程 PostgreSQL 下计数与插入不在同一锁内，上限可能被短暂超出，需以数据库锁或计数器补齐（随 2.9）。

**多租户队列**：PostgreSQL Outbox 表作为派发载体。Run 与 Outbox 记录在同一事务提交；worker 使用 `SELECT ... FOR UPDATE SKIP LOCKED` 领取，写入带过期时间的租约。队列语义为至少一次，由账本的 CAS 领取与幂等约束阻止重复执行。租约丢失或进程崩溃后，未完成的执行转为 `unknown`，不自动重放副作用。

事件持久化、订阅与控制信号见[实时事件通道](events.md)。

**非 Run 后台作业**：`background_jobs` 的 `pending/running` 记录按 `dedupe_key` 唯一，领取时写 owner、租约、心跳和 attempts，过期租约可被其他 worker 接管；终态保留历史以支持审计和筛选。生产者扫描知识库、GraphRAG、技能安装、记忆、会话删除、投递、用量与周期维护领域状态，补齐升级前或崩溃时漏投的记录；正常触发点同时直接入队。取消待执行 Job 立即生效，取消运行中 Job 写 `cancellation_requested_at` 并由 handler 在安全检查点停止，领域状态同步避免重新入队。channel 长轮询与 sandbox supervisor 仍是常驻角色，不拆成一次性 Job。

**输入回答**：`POST .../runs/{run_id}/input` 携带 `input_request_id`、回答与 `Idempotency-Key`；重复提交返回相同结果；回答继续同一 Run，预算累计。

**运行约束**：
- 运行提交与输入回答要求 `Idempotency-Key`；同一键重复提交返回原结果。
- 长任务不在 HTTP 请求中执行；提交即返回 Run，状态通过事件与游标读取。
- 启动、迁移与配置错误必须以可读信息失败，不输出凭据。

**数据库**：
- 多租户：PostgreSQL 为事实源，SQLAlchemy 2.x 与 psycopg 3。
- 单机：SQLite 单文件为事实源，两个进程共用；写入使用 `BEGIN IMMEDIATE`，WAL 模式。普通读取在 WAL 下直接执行，不开启数据库事务，也不参与写锁排队。它是本方案的应用后端，不再只用于测试。
- 两种后端通过同一组端口（账本、快照、事件）接入，业务代码不区分后端。
- Alembic 迁移由发布或运维命令显式执行，不在 API 或 worker 启动时自动运行。API 与 worker 使用同步 Session；core 不暴露 ORM 类型。

**会话缓存**：历史消息行的缓存 key 为 `(session_id, watermark)`。水位在每次快照保存与每条消息写入时递增，同一 key 的内容不变，因此不需要失效，多个进程共用也不需要协调。缓存只保存未经授权过滤的原始消息行；每次运行都重新检查来源 Run 的资源授权，撤销即时生效。缓存不含权限结果、凭据明文和超阈值工具输出原文。工具调用的权限在每次调用时查库。容量用 LRU、空闲 TTL 与单条目字节上限约束（256 entries / 900 s / 256 KiB，为估计值）。进程重启后缓存为空。

**乐观并发**：保存快照带预期水位，不一致则以 `session_watermark_conflict` 拒绝并重新读取。消息写入只递增水位，不做比较。

**连接配置**：`configs/nexus.toml` 的 `[database].url` 为唯一来源，显式参数优先。API、worker 与 Alembic 共用解析逻辑；环境变量与 `.env` 不参与配置。

## 参考实现

队列与租约参考见[权限、授权与审批](authorization.md)。
