# 实时事件通道与 SSE

**事件**：持久序号 `sequence` 作为 SSE 的 `id` 与 `Last-Event-ID` 游标；JSON 响应保留独立 `event_id`。先提交事件再投递。每页最多 500 条；SSE 名称为 `run.event`。等待或终态结束当前连接；浏览器重连不创建新 Run。

**实时事件通道**：数据库是 Run 与持久事件的唯一事实源；通道只携带一份实时副本，加上不入库的临时事件（`message.delta`）。通道丢失、断档或不可用只影响实时性，不影响最终状态。

| 后端 | 配置 | 说明 |
| --- | --- | --- |
| `database`（默认） | `[run_events].backend` | 无额外服务。每个 API 进程、每个活跃 Run 一个共享轮询器向所有订阅者扇出，间隔在 `poll_min_ms` 到 `poll_max_ms` 间自适应；`message.delta` 仍写库 |
| `redis` | 需 `uv sync --extra redis` | Redis Streams：`XADD MAXLEN ~`、阻塞 `XREAD`、断档返回 `StreamGap`、生产者令牌围栏（Lua 比较后写入）、取消唤醒；`message.delta` 不写库 |
| `memory` | 仅 `embedded` | 进程内有界日志，条件变量唤醒 |

- 事件分级：持久事件（除 `message.delta` 外）同事务写库，提交后由 `Session` 的 `after_commit` 钩子发布到通道（事件统一经 `SqlAlchemyRunEventRepository.append`，回滚则丢弃，通道不会出现库里没有的事件）；临时事件只发布到通道，不带 SSE `id`，`Last-Event-ID` 永远指向持久序号。每个回合结束时与助手消息同事务写入持久事件 `message.completed {turn, text}`，已完成 Run 的历史时间线只靠持久事件重建。
- 订阅顺序：先从数据库重放 `after_sequence` 之后的持久事件，再读通道；持久事件按 `sequence` 去重，序号跳跃则从数据库补读（也修复通道漏发）；已被 `message.completed` 覆盖的回合的临时文本丢弃；断档、结束标记、生产者租约过期各自补读数据库后再收尾。续连（游标大于 0）先发 `stream.resync`，客户端丢弃未入库文本后再收到通道回放。
- SSE 为异步生成器：连接内不持有数据库会话与线程，授权与重放使用短会话；空闲时按 `heartbeat_seconds` 发心跳注释。
- 控制与标记：取消请求同时写库并向 Run 的控制键发信号，worker 的监视循环阻塞等待该信号，数据库租约与取消检查降为每 `lease_check_seconds` 一次；信号丢失只退化为该间隔。会话的活动 Run 标记（`GET /sessions/{id}/live-run`）随执行续期、终态清除。
- 并发：一个 worker 进程在一个事件循环里以协程并发执行最多 `[worker].max_concurrent_runs` 个 Run（默认 32；同一会话仍先进先出一次一个，实际并发还受 `max_concurrent_sessions` 限制），同步数据库调用走专用线程池（`db_threads`，引擎连接池为其加 4），模型连接池由所有 Run 共享；SQLite 单写者，有效并发固定为 4，文件库引擎使用 WAL、忙等待超时与 `BEGIN IMMEDIATE` 使并发写入排队而不是报错。普通 SELECT 不开启 SQLite 事务、不等待写锁，因此 API 轮询不会阻塞 worker 领取或续租；只有显式 `Session.begin()` 和首次写语句取得写锁。`embedded` 是 API 进程内的一个 worker 线程，线程里同样是一个事件循环，使用独立的数据库引擎。要用多核就多开 worker 进程。准入在全局活动会话上限之外支持 `max_concurrent_sessions_per_tenant` / `_per_user`（默认不限，超限 429 `session_limit_reached`），后台模型调用可按模型限流（`[model_limits]`，不影响交互式 Run）。
