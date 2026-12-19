# 数据库、事件通道与后台作业

## 部署数据库配置

`configuration.py` 使用标准库 tomllib 集中解析 `configs/nexus.toml`，`resolve_database_url()` 按显式 URL、文件、环境变量顺序选取并验证连接串。`DatabaseConfigurationError` 继承 RuntimeError，错误不携带秘密。数据库工厂与 API/worker/Alembic 共用；读取规则和使用方式见 [configs](../../../../configs/README.md)。不加载 dotenv，不在模块导入时读取配置。

SQLite 文件库启用 WAL，并由 `persistence/database.py` 按语句和事务边界控制写锁：隐式 Session 读取保持 DB-API autocommit，
不开启数据库事务；首次写语句以及显式 `Session.begin()` 先执行 `BEGIN IMMEDIATE`，因此写者仍按 `busy_timeout` 排队。
只读 API 或依赖需要先读后写时使用 `read_transaction(session)` 结束隐式读事务，不使用 `Session.begin()`；写入必须继续走显式
写事务。该策略避免知识库、Wiki 和 GraphRAG 状态轮询与 worker 领取/心跳争抢 SQLite 的全库写锁，不改变 PostgreSQL 的原生
事务与行锁语义。

## Run 事件通道（runs/bus）

`config.py` 读取 `[run_events]` 与 `[deployment]`；`memory.py`、`redis_backend.py`、`database.py` 实现 `nexus_core.run_events` 的端口；`factory.py` 管理进程级通道；`hook.py` 在 `after_commit` 发布持久事件并在取消请求时发控制信号；`stream.py` 是订阅管线（数据库重放、通道消费、去重、补读、`resync`）。`control.py` 为 Redis 与数据库后端的控制唤醒与活动标记。配额在 `runs/quotas.py`，按模型限流在 `runs/model_limits.py`。

模型调用轨迹独立保存在 `run_trajectory_records`，不从 `RunEventRecord` 派生。`DurableRuntimeStore` 在每次模型尝试前记录模型可见的消息与工具定义快照，完成或失败后补写响应、供应商 usage、输入估算和 Run 累计 token；唯一键 `(run_id, sequence)` 在 Run 行锁下递增。`runs/trajectory.py` 先调用标准 `get_run` 授权，再按序返回记录，API 使用独立 `RunTrajectoryRecordView`。前端将其与授权会话消息组合成用户、助手和工具活动行；工具结果 API 仅暴露 opaque `tool_call_id` 用于关联，不返回整份运行元数据。该表用于受授权的诊断检查器，不改变事件重放和消息审计职责。

Redis 后端每个（事件循环，Run）一个共享的阻塞读取器，再扇出到该进程的订阅者；每个订阅者的队列有上限（2048 个事件），读得慢的订阅者被切断并收到 `BusUnavailable`，订阅管线随即改读数据库直到 Run 结束。memory 后端的订阅者在 Run 尚无事件时也会登记唤醒。压测与故障注入见 [run-events-benchmark.md](../run-events-benchmark.md)。

## 定时任务（schedule）

`schedule/rules.py` 校验三种规则（每 N 分钟、每天、每周一天，IANA 时区），`schedule/service.py` 是唯一的业务入口，`schedule_*` 工具与 REST（`apps/api/.../http/schedules.py`）共用它：创建（工具按会话的智能体版本，REST 按智能体当前已发布版本）、更新（改规则或时区重算下次时间，改提示词重新扫描，挂起的任务仍需恢复）、暂停 / 恢复 / 删除、立即运行（不改 `next_run_at`，60 秒节流）、任务会话的运行列表、触发预览，以及到点触发 `fire_due`。他人的任务对普通成员一律是「不存在」；空间 owner / admin 可列出全部并读取、暂停，其余操作仍只限所有者。`ScheduleError` 由 API 的统一处理转成 `{error: {code, message}}`（404 / 403 / 409 / 429 / 422）。

## 模型限流持久化延迟续跑

`ALLOWED_TRANSITIONS` 允许 `RUNNING -> QUEUED` 安全转换；`DurableRuntimeStore` 声明 `supports_rate_limit_deferral = True`。当 Native 编排器在未产生输出前返回 `RuntimeOutcome('queued', defer_seconds=...)` 时，`completion._finish` 保持 Run 为非终态（清空失败字段、不写 `ended_at`、记录 `run.queued` 事件与审计），`DurableRuntimeStore.finish` 将 `OutboxRecord` 重新排期至 `available_at = now + defer_seconds` 并调用 `session_ledger.requeue_run` 将 `started` 准入归还为 `queued`（保留原 FIFO 队头且跨 Worker 重启不产生 `unknown`）。延迟等待期间仍支持随时取消。

## 统一后台作业

`jobs/` 管理 Run 之外的 `background_jobs`。`repository.py` 在同一事务内按 `dedupe_key` 合并活动 Job，领取时原子写 `running`、owner、租约和 attempts；心跳只允许当前 owner 续租，过期租约可被其他 worker 接管。`finish/retry/cancel_row` 都校验 owner 或状态，终态保留历史。`config.py` 读取 `[background]` 的各 lane 并发、租约、心跳和轮询；未设置 `knowledge_concurrency` 时只把旧 `[knowledge].index_concurrency` 作为兼容回退。

`service.py` 提供租户 owner/admin 的列表、详情和取消。列表按租户、状态、类型和 lane 过滤；详情中的 payload 对敏感键脱敏，错误摘要也移除常见 Bearer、`token=`、`password=` 与 `sk-...` 形态。取消待执行 Job 立即写 `cancelled`，运行中只写 `cancellation_requested_at`；知识库、GraphRAG、技能安装、记忆抽取及 Wiki/FAQ 索引同步领域状态，避免 producer 再次投递同一工作。迁移动态表由 `b9d0e1f2a3c4` 创建，不修改既有领域表。
