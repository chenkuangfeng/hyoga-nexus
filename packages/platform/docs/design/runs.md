# Native 状态与 Run 事务边界

## Native 状态与治理

`runs/settings.py` 持久化个人 Native 偏好及乐观版本，空间运行预算见 [空间运行配置](settings.md)。`runs/directives.py` 按 Run 所有者和幂等键保存追加指令。`runs/approvals.py` 将动作审批绑定 Run 配置哈希和原工具调用，审批后重新入队，执行点重新授权、一次性消费，已完成工具不重放。`runs/snapshots.py` 在 Run 进入 `waiting_approval` 时将当前 `RuntimeProgress` 与 `binding_hash` 以不可变、带 `snapshot_version` 的 JSON 记录写入 `run_snapshots`；恢复执行前在 `runs/preparation.py` 校验版本（未知版本拒绝、不猜测）和配置哈希一致。审批记录 `reason`（`policy` / `guard`）与 `risk`；以 `remember=session` 批准的策略审批写入 `action_grants`（ActionGrant，按会话、智能体版本、工具名），之后同会话的调用经 `grant_for_call` 跳过审批，`destructive` 工具与守卫触发的审批不能放行；放行列表与撤销接口只对会话所有者开放。自动化作用域的 ActionGrant 尚未使用。

`memory/service.py` 是平台门面，`memory/repository.py` 实现 `nexus_memory` 的存储端口；个人记忆/SOP 的草稿审核、发布、指针索引、授权读取、归档和追加版本恢复规则位于 `packages/memory`。模型只能提出草稿；发布由用户界面发起。`memory/switches.py` 读写长期记忆三级开关（空间 `memory_space_settings`、成员 `memory_capture_settings.memory_enabled`、智能体版本 `budgets.memory`），`memory_state` 供 Run 准备（索引与记忆工具）、工具授权（`memory_disabled`）和自动抓取（排队与规划）判断记忆是否可用。`memory/capture.py` 规划抓取任务时读取消息来源（`runtime_metadata.origin`、`tool_calls`）、按相关性挑选的已发布条目和最近被拒的主题，校验后的动作带主题、主体/属性/范围、重要度、用户原话证据经 `propose` 成为草稿（openspec 2026-11-06-memory-evolution 第 1 阶段）。`memory/consolidation.py` 由 worker 空闲时调度整理：后台每人每天一次（需开启自动抓取），手动经 `POST /native/memory-consolidation` 排队（每分钟一次，只需保存了抓取模型）；模型确认后生成合并草稿，所有者审核前不发布、不归档。`memory/conversations.py` 为 `search_conversations`、`read_conversation` 工具提供历史会话检索：只读调用者本人在本空间的其他会话，只含用户与助手消息，按 `histories_allowed` 隐藏无权 Run 的消息，受记忆开关控制。`memory/vectors.py` 管理语义召回：空间选择 Embedding 模型，worker 空闲时为当前版本补向量，`search_memory` 时以检索者本人的 Key 嵌入查询并与关键词结果融合，失败退回关键词；Embedding 客户端由 worker 注入。Run 准备阶段仅在 Agent 显式开启时注入 Profile 或执行逐轮自动召回（默认关闭）；模型按需使用 `search_memory` / `read_memory`。`memory.used` 区分 Profile、自动召回和主动工具读取。`memory/interests.py` 统计抓取得到的主题在多少个会话中出现，达到空间阈值时生成 `interest` 草稿。`memory/providers.py` 管理外部记忆提供方：每个空间最多选一个已注册的提供方，在创建快照、准备 Run 和 Run 结束后调用，带截止时间与失败暂停，结果作为资料注入，写入只能成为草稿。`memory/retention.py` 每小时最多一次删除 30 天前被拒的草稿和 14 天前结束的抓取任务。`sessions/fork.py` 在校验授权及空闲状态后创建模型分支，复制历史并记录来源，原会话保持原版本。

## Run 应用与事务边界

`runs/service.py`、`runs/execution.py` 保留旧函数和类的导入入口，业务逻辑分别位于：

| 模块 | 职责 |
| --- | --- |
| `submission.py` | RunSubmissionService：授权、固定配置、幂等冲突、消息/事件/Outbox 原子提交 |
| `queries.py`、`events.py` | RunQueryService/RunEventService：当前成员授权、所有者可见性与排他事件游标；重放不执行任务 |
| `leasing.py` | RunLeaseService：可用时间、过期租约、稳定排序、领取计数与兼容 无 Runtime 处理入口 |
| `cancellation.py`、`state.py` | 取消申请、队列终止与合法 Run 状态转换 |
| `preparation.py`、`context.py` | ExecutionPreparer：短事务内复核身份、授权、版本与租约，构造执行上下文 |
| `store.py` | DurableRuntimeStore：执行点租约、消息/事件、工具记录、记忆与检查点持久适配 |
| `inputs.py`、`messages.py`、`completion.py` | 输入回答幂等与重新入队、消息排序/历史授权、执行结束持久化 |

SqlAlchemyUnitOfWork 接受 API 借用会话或 worker 的 sessionmaker；前者不关闭会话，后者总是关闭。成功提交，异常回滚，不允许悄悄嵌套事务。所有绑定仓储共享这一事务中的会话。SQLite sqlite3 legacy 模式下，UnitOfWork 在首次保存点前确保真实 BEGIN；已由驱动或 Engine 建立事务时不重复 BEGIN。PostgreSQL 使用 SQLAlchemy 原生事务控制。

`runs/ports.py` 定义查询与事务协议，`command_ports.py` 定义写入端口。`repository.py` 实现 Run 可见性、所有者锁、幂等保存点和显式保存；`event_repository.py`、`queue_repository.py` 分别处理事件顺序和 Outbox 领取/投递；`identity/repository.py`、`submission_access.py` 在同一事务内复核用户、成员、模型和资源权限。事件写仓储只 flush，不自行 commit；调用者持有父 Run 锁（新建 Run 时依靠事务内尚不可见的新行），保持 sequence 唯一。共享实体唯一 Base 位于 `persistence/base.py`，模型包仅重新导出，Alembic 继续装配同一 metadata。

`domain.py` 的 Run、PendingInput 与 `configuration.py` 的配置值对象独立于 SQLAlchemy。仓储复制字段和 JSON，应用更改必须显式调用 save/consume 等写入端口才会持久化。`configuration_repository.py` 读取已锁定 Session 和固定发布版本；消息、输入和审计各有事务适配器。提交先复核当前权限再允许幂等重放；取消和输入只用 tenant+principal 的所有者锁，不沿用较宽的读取可见性。已消费相同回答先于 Run 当前等待状态判断，保留推进或取消后的合法重放；实际回答 key 不做 trim。

`compatibility.py` 将原函数调用装配到应用服务，返回本次仓储已跟踪的 RunRecord；不在提交后重新 SELECT，不开启另一事务。`service.py`、`execution.py` 和先前的职责模块入口继续保留。应用服务返回独立 Run 对象，直接导入提交、取消、输入和租约应用服务不会加载 SQLAlchemy。事件 writer 不自行提交；写入消息、输入、审计或队列的后续失败使此前 flush 的内容一起回滚。

执行点资源授权、ExecutionPreparer 和 DurableRuntimeStore 仍有直接 ORM 使用，尚未完成全部服务隔离。

RunLeaseService 的兼容 process 路径按原顺序锁 Delivery、校验 lease owner、锁 Run；已开始或曾尝试的执行标记 interrupted，取消优先于重试，首次执行在无 Runtime 时记录 started/failed。只有常规处理完成才清理租约字段；已终态的早退路径保留既有租约值并完成投递。该入口保留历史兼容，Native worker 仍由 ExecutionPreparer 和 DurableRuntimeStore 驱动。Delivery 是独立数据对象，后台按投递锁读取 Run 的内部端口不能用作用户可见性回退。

## 渠道输入

IM ask_user 由 channels/questions.py 在所有文字适配器共用的收发链路中处理。RunInputService 的 respond_in_work 与 SqlAlchemyRunInputWork 支持显式调用方事务，渠道可将输入消费、Inbox 去重与回复上下文原子提交，Web 原有自持事务接口保持不变。以 channel.input_prompted 事件区分连续问题；细节与边界见 [IM 渠道说明](../im-channels.md#im-内回答-ask_user)。

## 终态错误与输入回答

运行终态的 `error_details` 使用独立 JSON 列保存白名单 `reason`、有限非负 `used`/`limit`；由 `nexus_core.runtime.failures` 过滤，`error_message` 只由平台控制的文本模板生成。`_finish` 在同事务更新 Run、终态事件及审计；租约回收路径也保存明确原因。RunView 追加诊断字段；旧记录迁移后为 `{}`，不改写历史原因或快照。界面依错误码和受控详情本地化，忽略历史自由文本。API 与存储的时长仍为秒，代码缺省 600 秒，UI 在读写边界转换分钟；已有显式值不重写。

输入回答的事务同时消费 InputRequest、保存用户答案与 input.received、将 waiting_input 切为 queued 并重新投递执行任务。重复同幂等键/同答案复用结果，不重复入队；已发布消息与恢复状态同事务可见，SSE 订阅不再因残留等待状态提前结束。
