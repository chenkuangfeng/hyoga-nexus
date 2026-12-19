# 平台设计

`models/provider_settings.py` 提供模型设置应用服务；持久化按领域组织于 `persistence/models/`，通过原 `nexus_platform.persistence.models` 路径导出。`model_providers` 表保存空间与可选用户归属，`provider_models` 关联既有不可变模型版本，`model_defaults` 按空间和用户/空间范围保存默认。

`provider_credentials` 保存与凭据引用和供应商绑定的认证密文；密文内绑定凭据 ID，防止跨引用替换。部署端在 `configs/nexus.toml` 的 `[security].credential_encryption_key` 配置主密钥，不存入数据库。worker 使用 StoredCredentialResolver，部署凭据（`[model_credentials]`）继续走原解析器。

修改 API 地址必须提供新 Key，产生新的凭据引用与模型版本；旧版本保留原地址和原凭据。同一地址替换 Key 属于轮换，已有版本下一次解析使用新值；已经取得凭据并发出的请求不会被撤回。停用在下一次授权/模型回合生效，不声称能终止供应商已经接收的请求。

系统租户与内置资源（提案 2026-11-07-skill-evolution）：`nexus_platform/system.py` 在 API 与 worker 启动时幂等创建保留的系统租户（`kind = 'system'`，固定 id，保留用户不可登录）并把 `BUILTIN_TOOL_NAMES` 登记其名下；内置技能由平台管理员导入同一租户。`authorize_resource` 对 `skill` 与 `tool` 且源租户为系统租户的资源放行（校验登记行存在、生效、本空间未停用），不要求授权行；调用未指明来源、本空间也没有自己的登记时同样回落到系统租户。智能体草稿绑定在本空间没有自己的登记时把来源归一为系统租户（外键要求绑定指向已登记资源），本空间自己的登记优先并保持来源。`tenant_builtin_disabled` 记录空间对内置资源的停用，目录、发布校验与调用授权三处读取；已发布的智能体版本的绑定保留，但调用被授权拒绝。系统租户不出现在租户列表、成员、平台汇总与空间选择中（没有成员即不可选，平台管理员列表与计数显式排除）。

权限在设置查询/修改、Agent 创建与发布、Session/Run 创建、worker 准备与每次模型回合检查。模型设置之外的旧模型编辑接口拒绝操作受管理模型或引用其加密凭据，避免旁路。

新接入的企业服务商及首个模型在同一 `models:manage` 授权事务内保存。失败时一并回滚服务商、加密凭据、模型档案及审计。

追加模型版本时沿用上一版本的模型选项。模型设置界面为对话模型提供思考强度选择；显式提交空字符串思考强度会清除该选项，使用服务商默认设置。

企业模型编辑接入与追加版本在同一事务执行。地址变化要求替换 Key。新接入只关联当前模型，旧接入及凭据继续供引用历史版本的执行解析。企业模型目录的删除操作先检查智能体、知识库与记忆设置的当前引用，只返回分类计数。

企业模型复制从当前版本读取模型类型、上游模型 ID 和选项，在同一服务商锁内创建新档案及第一个版本，并记录 `provider.model_copied`。副本共享服务商凭据引用，默认值和已发布智能体维持原有绑定。展示名保存在版本选项中，历史档案用上游模型 ID 作为展示名。

数据库迁移 `c8d240ab1701` 创建四张附加表，保留既有数据。PostgreSQL 并发专项最后执行；SQLite 回归不能替代目标环境验收。加密和网络决策见 [总体架构 2.13 节](../../../docs/architecture.md)。

## Native 状态与治理

`runs/settings.py` 持久化个人 Native 默认值及乐观版本；只有之后创建的 AgentVersion 使用这些默认值。`runs/directives.py` 按 Run 所有者和幂等键保存追加指令。`runs/approvals.py` 将动作审批绑定 Run 配置哈希和原工具调用，审批后重新入队，执行点重新授权、一次性消费，已完成工具不重放。`runs/snapshots.py` 在 Run 进入 `waiting_approval` 时将当前 `RuntimeProgress` 与 `binding_hash` 以不可变、带 `snapshot_version` 的 JSON 记录写入 `run_snapshots`；恢复执行前在 `runs/preparation.py` 校验版本（未知版本拒绝、不猜测）和配置哈希一致。审批记录 `reason`（`policy` / `guard`）与 `risk`；以 `remember=session` 批准的策略审批写入 `action_grants`（ActionGrant，按会话、智能体版本、工具名），之后同会话的调用经 `grant_for_call` 跳过审批，`destructive` 工具与守卫触发的审批不能放行；放行列表与撤销接口只对会话所有者开放（提案 2026-11-06-tool-call-hardening E）。自动化作用域的 ActionGrant 尚未使用。

`memory/service.py` 是平台门面，`memory/repository.py` 实现 `nexus_memory` 的存储端口；个人记忆/SOP 的草稿审核、发布、指针索引、授权读取、归档和追加版本恢复规则位于 `packages/memory`。模型只能提出草稿；发布由用户界面发起。`memory/switches.py` 读写长期记忆三级开关（空间 `memory_space_settings`、成员 `memory_capture_settings.memory_enabled`、智能体版本 `budgets.memory`），`memory_state` 供 Run 准备（索引与记忆工具）、工具授权（`memory_disabled`）和自动抓取（排队与规划）判断记忆是否可用。`memory/capture.py` 规划抓取任务时读取消息来源（`runtime_metadata.origin`、`tool_calls`）、按相关性挑选的已发布条目和最近被拒的主题，校验后的动作带主题、主体/属性/范围、重要度、用户原话证据经 `propose` 成为草稿（openspec 2026-11-06-memory-evolution 第 1 阶段）。`memory/consolidation.py` 由 worker 空闲时调度整理：后台每人每天一次（需开启自动抓取），手动经 `POST /native/memory-consolidation` 排队（每分钟一次，只需保存了抓取模型）；模型确认后生成合并草稿，所有者审核前不发布、不归档。`memory/conversations.py` 为 `search_conversations`、`read_conversation` 工具提供历史会话检索：只读调用者本人在本空间的其他会话，只含用户与助手消息，按 `histories_allowed` 隐藏无权 Run 的消息，受记忆开关控制。`memory/vectors.py` 管理语义召回：空间选择 Embedding 模型，worker 空闲时为当前版本补向量，`search_memory` 时以检索者本人的 Key 嵌入查询并与关键词结果融合，失败退回关键词；Embedding 客户端由 worker 注入。Run 准备阶段仅在 Agent 显式开启时注入 Profile 或执行逐轮自动召回（默认关闭）；模型按需使用 `search_memory` / `read_memory`。`memory.used` 区分 Profile、自动召回和主动工具读取。`memory/interests.py` 统计抓取得到的主题在多少个会话中出现，达到空间阈值时生成 `interest` 草稿。`memory/providers.py` 管理外部记忆提供方：每个空间最多选一个已注册的提供方，在创建快照、准备 Run 和 Run 结束后调用，带截止时间与失败暂停，结果作为资料注入，写入只能成为草稿。`memory/retention.py` 每小时最多一次删除 30 天前被拒的草稿和 14 天前结束的抓取任务。`sessions/fork.py` 在校验授权及空闲状态后创建模型分支，复制历史并记录来源，原会话保持原版本。

迁移 `d9e351bc2802` 新增 Native 设置、动作审批、指令、摘要和记忆版本表，并为等待输入增加候选项。SQLite 已验证升级、重复升级和回退保留用户；PostgreSQL 专项仍待环境验收。


## Run 应用与事务边界

`runs/service.py`、`runs/execution.py` 保留旧函数和类的导入入口，业务逻辑分别位于：

| 模块 | 职责 |
| --- | --- |
| `submission.py` | RunSubmissionService：授权、固定配置、幂等冲突、消息/事件/Outbox 原子提交 |
| `queries.py`、`events.py` | RunQueryService/RunEventService：当前成员授权、所有者可见性与排他事件游标；重放不执行任务 |
| `leasing.py` | RunLeaseService：可用时间、过期租约、稳定排序、领取计数与旧 P1 无 Runtime 处理入口 |
| `cancellation.py`、`state.py` | 取消申请、队列终止与合法 Run 状态转换 |
| `preparation.py`、`context.py` | ExecutionPreparer：短事务内复核身份、授权、版本与租约，构造执行上下文 |
| `store.py` | DurableRuntimeStore：执行点租约、消息/事件、工具记录、记忆与检查点持久适配 |
| `inputs.py`、`messages.py`、`completion.py` | 输入回答幂等与重新入队、消息排序/历史授权、执行结束持久化 |

SqlAlchemyUnitOfWork 接受 API 借用会话或 worker 的 sessionmaker；前者不关闭会话，后者总是关闭。成功提交，异常回滚，不允许悄悄嵌套事务。所有绑定仓储共享这一事务中的会话。SQLite sqlite3 legacy 模式下，UnitOfWork 在首次保存点前确保真实 BEGIN；已由驱动或 Engine 建立事务时不重复 BEGIN。PostgreSQL 使用 SQLAlchemy 原生事务控制。

`runs/ports.py` 定义查询与事务协议，`command_ports.py` 定义写入端口。`repository.py` 实现 Run 可见性、所有者锁、幂等保存点和显式保存；`event_repository.py`、`queue_repository.py` 分别处理事件顺序和 Outbox 领取/投递；`identity/repository.py`、`submission_access.py` 在同一事务内复核用户、成员、模型和资源权限。事件写仓储只 flush，不自行 commit；调用者持有父 Run 锁（新建 Run 时依靠事务内尚不可见的新行），保持 sequence 唯一。共享实体唯一 Base 位于 `persistence/base.py`，模型包仅重新导出，Alembic 继续装配同一 metadata。

`domain.py` 的 Run、PendingInput 与 `configuration.py` 的配置值对象独立于 SQLAlchemy。仓储复制字段和 JSON，应用更改必须显式调用 save/consume 等写入端口才会持久化。`configuration_repository.py` 读取已锁定 Session 和固定发布版本；消息、输入和审计各有事务适配器。提交先复核当前权限再允许幂等重放；取消和输入只用 tenant+principal 的所有者锁，不沿用较宽的读取可见性。已消费相同回答先于 Run 当前等待状态判断，保留推进或取消后的合法重放；实际回答 key 不做 trim。

`compatibility.py` 将原函数调用装配到应用服务，返回本次仓储已跟踪的 RunRecord；不在提交后重新 SELECT，不开启另一事务。`service.py`、`execution.py` 和先前的职责模块入口继续保留。应用服务返回独立 Run 对象，直接导入提交、取消、输入和租约应用服务不会加载 SQLAlchemy。事件 writer 不自行提交；写入消息、输入、审计或队列的后续失败使此前 flush 的内容一起回滚。

执行点资源授权、ExecutionPreparer 和 DurableRuntimeStore 仍有直接 ORM 使用，尚未完成全部服务隔离。此处没有迁移 WeKnora 的所有 Session 功能或 GenericAgent 循环。源码迁移范围与未完成项以本模块文档为准。


RunLeaseService 的旧 P1 process 路径按原顺序锁 Delivery、校验 lease owner、锁 Run；已开始或曾尝试的执行标记 interrupted，取消优先于重试，首次执行在无 Runtime 时记录 started/failed。只有常规处理完成才清理租约字段；已终态的早退路径保留既有租约值并完成投递。该入口保留历史兼容，Native worker 仍由 ExecutionPreparer 和 DurableRuntimeStore 驱动。Delivery 是独立数据对象，后台按投递锁读取 Run 的内部端口不能用作用户可见性回退。

## 部署数据库配置

`configuration.py` 使用标准库 tomllib 集中解析 `configs/nexus.toml`，`resolve_database_url()` 按显式 URL、文件、环境变量顺序选取并验证连接串。`DatabaseConfigurationError` 继承 RuntimeError，错误不携带秘密。数据库工厂与 API/worker/Alembic 共用；读取规则和使用方式见 [configs](../../../configs/README.md)。不加载 dotenv，不在模块导入时读取配置。

SQLite 文件库启用 WAL，并由 `persistence/database.py` 按语句和事务边界控制写锁：隐式 Session 读取保持 DB-API autocommit，
不开启数据库事务；首次写语句以及显式 `Session.begin()` 先执行 `BEGIN IMMEDIATE`，因此写者仍按 `busy_timeout` 排队。
只读 API 或依赖需要先读后写时使用 `read_transaction(session)` 结束隐式读事务，不使用 `Session.begin()`；写入必须继续走显式
写事务。该策略避免知识库、Wiki 和 GraphRAG 状态轮询与 worker 领取/心跳争抢 SQLite 的全库写锁，不改变 PostgreSQL 的原生
事务与行锁语义。

## 租户与身份

平台的组织单位统一称为 Tenant（表 `tenants`，成员关系 `tenant_memberships`，API 路径 `/api/v1/tenants/...`）。迁移 `f3a7c1e2b9d4` 完成从 Workspace 的重命名：表、`*_workspace_id` 列及索引/唯一约束名均改为 tenant。SQLite 通过 `ALTER TABLE ... RENAME COLUMN` 与重建约束完成，并已通过升级、回退、再升级的回归测试；PostgreSQL 的约束和索引重命名 DO 块尚未在目标环境验证。

用户与外部身份分离：`users` 只保存平台内部用户与显示名；`user_identities(provider, scope, external_id)` 保存每个外部登录身份（Web/OIDC、企业微信、微信、QQ 等）。`scope` 为空串表示提供方没有租户级 ID，企业微信等需要按企业隔离时使用企业 ID。`identity/service.py` 的 `resolve_user` 按 (provider, scope, external_id) 解析或首次创建用户；`principal_for_user` 为已存在的内部用户选取一个可回解析的外部身份，供执行上下文复核授权。

成员状态位于 `tenant_memberships.status`（`active`、`suspended`、`revoked`），`suspended_at` 记录最近一次停用时间。`tenants/service.py` 的成员状态写入先锁企业、验证 `members:manage` 和 owner 边界，再记录 `tenant.member_status_changed`；至少保留一名 active owner。停用不删部门、资源或历史，身份与资源授权仍通过 `membership_is_active` 拒绝 suspended。邀请/申请接受与手工添加拒绝隐式恢复；企微登录保留人工停用，目录离职/移出范围仍撤销成员关系。

## 租户角色

`tenants/roles.py` 管理租户自定义角色。角色是菜单键（`authz/catalog.py` 中的 `MENUS`）与后台 API 权限键（`API_PERMISSIONS`）的集合，只能引用目录内的键，否则返回 422。表：`tenant_roles`、`tenant_role_menu_grants`、`tenant_role_api_grants`、`tenant_user_roles`（迁移 `a6c2d8e4f1b7`）。`tenant_user_roles` 用复合外键保证成员与角色属于同一租户。

有效权限为成员的全部角色授权并集；owner 与 admin 隐式拥有完整目录。非活跃成员没有任何权限。管理角色需要 `roles:manage`，且只能授予操作者自己拥有的菜单与 API 权限，防止越权。API 位于 `/api/v1/tenants/{id}/roles`、`/members/{id}/roles/{role}`、`/me/permissions`、`/role-assignments` 与 `/agent-grants`（后两者供管理界面回显）。

成员管理、模型配置与凭据、工具启用、审计查询分别要求 `members:manage`、`models:manage`、`tools:manage`、`audit:read`（owner/admin 隐式拥有）。创建个人智能体需要 `agents:write`，创建企业智能体与企业知识库分别需要 `enterprise_agents:manage`、`enterprise_kbs:manage`（owner、admin 默认持有）。

## 智能体授权

`agents/access.py` 按归属判断智能体权限（提案 2026-11-11-enterprise-saas 决定 2，迁移 `e5f6a7b8c9d0`）。`agents.ownership` 为 `personal` 或 `enterprise`：个人智能体只有创建者（仍是有效成员时）能编辑、发布、管理；企业智能体只有持有 `enterprise_agents:manage` 的成员能维护（owner、admin 默认持有，可授予自定义角色），与创建者无关。`tenant_agent_grants` 按角色只授予使用权 `view`、`run`（迁移把旧的 `manage` 改为 `view` + `run`，`edit`、`publish` 改为 `view`）。owner、admin 能看到全部智能体，并对他人的个人智能体保留治理权（查看、归档、转为企业智能体），但不能编辑、发布或运行。无 `view` 的成员看不到智能体（返回 404），其他缺失权限返回 403。草稿只对维护者与 owner、admin 可见，其余成员只看到已发布版本。创建会话需要 `run`；修改草稿需要 `edit`；发布需要 `publish`。工作台入口 `POST /tenants/{id}/agents` 创建个人智能体（需 `agents:write`），管理入口 `POST /tenants/{id}/admin/agents` 创建企业智能体（需 `enterprise_agents:manage`），归属不由请求参数决定。绑定检查：企业智能体不能绑定个人知识库，个人智能体只能绑定创建者本人的个人知识库与企业知识库；转为企业智能体前须先转换其绑定的个人知识库。角色管理者只能授予自己持有的使用权，因此 owner、admin 不能把他人的个人智能体分配给别人。共享到共享空间需要维护权，列出与撤销共享另对 owner、admin 开放。

智能体绑定的工具、技能与知识库沿用已有的资源绑定（`ResourceBindingRecord`），使用时按智能体配置执行，不逐用户重新检查。每次提交 Run 时复核调用者的成员身份与该智能体的 `run` 权限（`runs/submission_access.py`），撤权后下一次提交被拒绝。

智能体状态为 `draft`、`published`、`archived`。`agents/service.py` 的 `archive_agent` 把智能体归档（软删除，需要 `agents:write` 与 `manage`）：列表、共享智能体列表与详情不再返回它；新建会话与提交 Run 返回 409，已排队的 Run 在准备阶段以 `agent_archived` 失败；已发布版本、绑定与会话消息保留。`copy_agent` 把草稿复制为调用者创建的新草稿，绑定与模型逐项重新授权，不复制版本、共享与授权。

`agents/generation.py` 定义智能体级生成参数 `budgets.generation`（`temperature` 0–2，`reasoning_effort` 为 `off/auto/minimal/low/medium/high/xhigh/max`），创建与修改草稿时校验。运行准备阶段 `merged_model_options` 以智能体值覆盖模型档案的同名选项：`auto` 沿用模型档案，`off` 移除思考参数；故障转移模型同样适用，上下文压缩的摘要模型不适用。

模型设置中的 `can_manage_tenant` 等 UI 标记、资源授权（`authz/resources.py`）仍按 owner/admin 判断，尚未迁移到目录权限。

## 组织与人员

表：`org_units`（节点，`root_id` 指向所在树的根，`parent_id` 为空表示根）、`user_org_units`（人员与节点，`is_primary` 在每个用户上最多一个为真，由部分唯一索引保证）、`tenant_org_bindings`（空间与节点的多对多绑定，绑定覆盖节点子树）、`org_audit_records`（组织侧审计，`root_id` 不设外键，历史不随树消失）。迁移 `d1f5b8c2a9e4`；`users.is_platform_admin` 默认为假，由 `nexus_api.cli set-platform-admin` 设置。

服务位于 `orgs/service.py`。树的结构性修改在事务内锁定整棵树；移动节点时拒绝移入自身子树，并要求同一棵树内移动。主节点切换在同一事务中完成。删除节点要求没有子节点、人员和绑定。

空间视图按绑定节点的子树读取节点结构，并按用户去重列出人员。加入空间的接口只接受绑定子树内的人员，并需要 `members:manage`；owner 不能经此途径创建。组织管理接口只接受平台管理员，不使用租户角色，因此也不受空间的角色升级检查约束。

## Run 事件通道（runs/bus）

`config.py` 读取 `[run_events]` 与 `[deployment]`；`memory.py`、`redis_backend.py`、`database.py` 实现 `nexus_core.run_events` 的端口；`factory.py` 管理进程级通道；`hook.py` 在 `after_commit` 发布持久事件并在取消请求时发控制信号；`stream.py` 是订阅管线（数据库重放、通道消费、去重、补读、`resync`）。`control.py` 为 Redis 与数据库后端的控制唤醒与活动标记。配额在 `runs/quotas.py`，按模型限流在 `runs/model_limits.py`。

模型调用轨迹独立保存在 `run_trajectory_records`，不从 `RunEventRecord` 派生。`DurableRuntimeStore` 在每次模型尝试前记录模型可见的消息与工具定义快照，完成或失败后补写响应、供应商 usage、输入估算和 Run 累计 token；唯一键 `(run_id, sequence)` 在 Run 行锁下递增。`runs/trajectory.py` 先调用标准 `get_run` 授权，再按序返回记录，API 使用独立 `RunTrajectoryRecordView`。前端将其与授权会话消息组合成用户、助手和工具活动行；工具结果 API 仅暴露 opaque `tool_call_id` 用于关联，不返回整份运行元数据。该表用于受授权的诊断检查器，不改变事件重放和消息审计职责。

Redis 后端每个（事件循环，Run）一个共享的阻塞读取器，再扇出到该进程的订阅者；每个订阅者的队列有上限（2048 个事件），读得慢的订阅者被切断并收到 `BusUnavailable`，订阅管线随即改读数据库直到 Run 结束。memory 后端的订阅者在 Run 尚无事件时也会登记唤醒。压测与故障注入见 [run-events-benchmark.md](run-events-benchmark.md)。

## 知识库共享（shared_spaces/kb_shares）

`knowledge_base_shares` 记录库共享到共享空间的级别；`kb_shares.shared_levels` 按「共享级别、成员空间在共享空间的角色、本人在本空间的角色上限」取最小得到每个库的有效级别，`knowledge/access.py` 的 `can_read` 与 `readable_bases` 把它并入读取判定（与租户级 `resource_grants` 并列）。写入、设置与共享管理仍只属于所属空间，并按归属区分（见下一段）。有效级别规则与智能体共享共用 `agent_shares.effective_level`。

知识库按归属区分写权限（提案 2026-11-11-enterprise-saas 决定 2）。`knowledge_bases.ownership` 为 `personal` 或 `enterprise`。`knowledge/access.py` 提供三级判断：管理（设置、置顶、共享、维护人员）`can_manage`——个人库为创建者，企业库为 `enterprise_kbs:manage` 的持有者；内容维护（文档、分块、问答、标签、目录、Wiki、重建）`can_maintain`——管理者加上企业库在 `knowledge_base_maintainers` 中指定的知识库管理员；治理（删除、转为企业库）`can_govern`——管理者加上空间 owner、admin。对应的取库函数为 `manageable_base`、`maintainable_base`、`governable_base`。`base_view` 返回 `ownership`、`owned_by_me`、`can_manage`、`can_maintain`、`can_govern`，`can_edit` 等同 `can_maintain`，供沿用的 WeKnora 页面使用。`knowledge/ownership.py` 管理知识库管理员（只用于企业库，须是有效成员）与个人库转为企业库（只限 owner、admin）。管理入口位于 `apps/api/.../http/admin_resources.py`：`POST /tenants/{id}/admin/knowledge/bases` 创建企业库，`/admin/knowledge/bases/{kb}/maintainers` 增删查知识库管理员，`/admin/knowledge/bases/{kb}/convert-to-enterprise` 与 `/admin/agents/{agent}/convert-to-enterprise` 转换归属。

## 向量库注册（knowledge/stores）

`knowledge/stores.py` 管理空间向量库注册。创建前先校验管理员角色、能力目录、网络出口策略、名称与配置边界，并按 WeKnora `ExistsByEndpointAndIndex` 的规则拒绝同引擎同端点且同索引身份的重复项；端点只比较主机、端口与路径，去掉凭据和查询串，索引身份按引擎取 PostgreSQL `schema`、Qdrant/Milvus `collection_prefix` 或 Elasticsearch `index_prefix`。API 在写入前打开索引并执行 `ping`，失败返回 422 `invalid_configuration` 且不落库。创建后引擎、连接和索引配置不可变，更新接口只修改名称；列表继续按记录 ID 绑定加密密钥并脱敏回传。企业配置仍受 `allow_tenant_local_stores` 与公网地址策略约束，被知识库引用的记录不能删除。

## 定时任务（schedule）

`schedule/rules.py` 校验三种规则（每 N 分钟、每天、每周一天，IANA 时区），`schedule/service.py` 是唯一的业务入口，`schedule_*` 工具与 REST（`apps/api/.../http/schedules.py`）共用它：创建（工具按会话的智能体版本，REST 按智能体当前已发布版本）、更新（改规则或时区重算下次时间，改提示词重新扫描，挂起的任务仍需恢复）、暂停 / 恢复 / 删除、立即运行（不改 `next_run_at`，60 秒节流）、任务会话的运行列表、触发预览，以及到点触发 `fire_due`。他人的任务对普通成员一律是「不存在」；空间 owner / admin 可列出全部并读取、暂停，其余操作仍只限所有者。`ScheduleError` 由 API 的统一处理转成 `{error: {code, message}}`（404 / 403 / 409 / 429 / 422）。

## 沙箱产物（artifacts）

`artifacts/service.py` 在 Run 结束时登记沙箱 `/outputs` 下的文件：先在事务外流式复制并计算 `sha256`（`O_NOFOLLOW`，只收普通文件，复制中超限即放弃），再在一个事务里写 `artifacts` 行、`artifacts.registered` 事件与审计；上限与跳过原因见 `docs/architecture.md` 沙箱部分。读取与删除一律经会话授权：会话所有者或空间 owner / admin，其余按「不存在」处理。下载前再次确认副本位于产物根目录内、不是符号链接，副本缺失时报告不存在而不是出错。worker 侧入口是 `nexus_worker.artifacts.register_outputs`，在 Run 收尾调用且从不抛出，失败只记日志。


企业化（提案 2026-11-11-enterprise-saas E1，迁移 `f6a7b8c9d0e1`）：`auth/accounts.register` 一律创建企业（`space_kind` 只为兼容旧客户端而接受），企业编码缺省为随机生成；迁移把残留的个人空间原地改为企业并收紧 `tenants.kind`。`tenants/policies.py` 读写 `enterprise_policies` 并提供 `require_self_build`、`personal_models_allowed`、`require_external_sharing`，分别接在 `agents/service.create_agent`（个人智能体）、`models/provider_settings`（`provider_access` 与个人供应商创建）和两种共享入口上。`tenants/builtin_roles.py` 在 `create_tenant`、注册与默认企业引导时写入内置角色，`roles.update_role_grants` 拒绝修改内置角色。`knowledge/access.py` 的 `visible_in_space` 按 `visibility` 判断本企业成员的读取；`agents/service.py` 的 `check_binding_scope`、`agents_exposing_base` 保证他人可用的智能体只绑定 `tenant` 库。跨企业的 `/admin/tenants`、`/admin/summary`、`/admin/agents`、`/admin/sessions` 已删除。

企业化后续阶段（提案 2026-11-11-enterprise-saas E3–E7）：`wecom/`（`client.py` 协议、`crypto.py` 回调验签与 AES、`service.py` 应用配置、免登与扫码、通讯录同步、回调；HTTP 实现在 `nexus_connectors.wecom`）；`channels/service.py`（渠道创建规则、审核、策略收紧、入站转 Run、回复、租约；微信 iLink 客户端在 `nexus_connectors.wechat`）；`authz/audiences.py`（部门与成员受众）；`usage/service.py`（用量账本、报表与月度上限，提交 Run 时经 `SubmissionAccess.require_usage_quota` 检查）；`governance/retention.py`（保留期清理与审计导出）。worker 新增 `wecom_sync.py`、`channels.py`（回复发送、微信长轮询）以及用量记录与保留清理的空闲任务。


### 部门批量角色分配的授权边界

`tenants.membership.assign_role_to_unit` 在同一事务和企业锁内要求 `members:manage` 与 `roles:manage`，通过 `tenants.roles.require_grantable_role` 校验同企业角色及权限子集。单成员分配复用该校验助手，避免批量路径绕过既有授予范围约束。校验完成前不写入任何分配；启用部门的直接活跃非 owner 成员参与，已有分配跳过，不展开子树、不创建随组织变动继承的绑定，保留批量审计与 assigned/skipped 返回形状。

## 企微组织归属来源

`orgs.service.sync_managed` 把 source=wecom 或具有 external_id 的节点视为同步管理；更新/删除接口在企业锁内返回 Conflict，启用节点下仍可创建手工子部门。迁移 `a03b51d982ef` 为 user_org_units 增加 manual/wecom/mixed 来源，按现有 wecom_members.department_ids 精确回填企微来源，其余保守保留 manual。手工增加已有企微关联升为 mixed，删除 mixed 只去掉手工贡献；企微对账做相反的来源维护。主部门标记独立于来源，重复添加不会清掉原主部门。目录落库和手工组织写入复用企业锁与事务。现有数据无法追溯同一关联曾否被人工额外确认，回填以当前通讯录匹配结果为准。

## 知识库文档目录

`knowledge_folders` 保存显式目录，目录查询合并记录、文档路径和隐式父级。新建与重命名需要内容维护权。同名文件的版本和内容去重按目录计算。上传提交阶段重新校验权限和重复内容，原文件仍用 UUID 组成对象键。

## 对话上下文装配与来源授权

`runs/preparation.py` 的 `ContextPreparationService` 组织准备流程：`ExecutionPreparer` 在短事务读取授权、版本、水位与本地目录；外部记忆 snapshot/prefetch 在事务外、数据库线程池之外执行；最后短事务复核租约、取消、水位和来源权限后发布 `run.started`。水位变化最多重建一次，再次变化以 `context_changed` 结束。没有外部工作时，读取和最终提交共用同一个短事务，不重复开启事务和读取授权。

`runs/context_catalogs.py` 分别提供 MemoryContextProvider、SkillCatalogProvider、KnowledgeCatalogProvider，返回具名且带来源依赖的块。技能正文保持按需加载；目录只展示当前可见的绑定或私有技能，Native 采用 Codex 风格的 `## Skills` 触发与优先级原则及 `### Available skills` 列表（开启搜索时最多内联 5 项，并始终注明列表只包含部分技能、提示用 skill 工具 search 查询其余可见技能），不重复公开工具参数调用语法；知识库目录记录用户可读依赖。`authz/resource_batch.py` 批量读取资源注册、共享授权和内置禁用事实，等价保留本空间优先、系统内置回退和共享权限规则，只在当前操作内使用。少量历史资源沿用标量查询；大量资源和初始工具目录使用分批读取，实际执行仍重新授权。

`runs.context_manifest` 保存版本、来源依赖、块摘要、工具摘要与当前请求摘要。`run_context_blocks` 仅保存没有原始消息行的 provider 贡献，保证同 Run 等待恢复复用原字节；普通消息不复制到该表。会话记忆与技能快照的 `context_schema_version` 不是 1 或 `context_dependencies` 为 NULL 时视为旧格式，在当前授权下重建。普通发布不改变冻结内容；删除、停用、过期、撤权使内容安全失效。已注入当前 Run 的来源失效时返回 `run_authorization_denied`，不试图从助手自由文本移除衍生事实；新 Run 隐藏来源失效的历史，摘要和检查点也不能绕过来源限制。

`runs/context_access.py` 在 `model.started`、真实重试的 `model.attempt` 与辅助摘要发送前复核用户、成员、Agent、模型和来源。历史来源按主体与记忆策略分组，正常路径批量检查合并后的依赖；失败时细分来源，避免误隐藏无关历史。撤权以该次数据库读取快照为边界，已经发送的请求无法撤回。权限结果不进入跨请求缓存。模型分支及 `search_conversations`/`read_conversation` 工具通过 history 引用保存原 Run 的传递来源；校验迭代展开并去重，来源删除、旧格式或跨主体/空间时拒绝沿用，避免复制消息或摘要清除资源限制。

历史查询按 Hermes 的续接机制保留摘要切点后全部授权消息，包括历史 Run 的完整工具交换；摘要覆盖区先验证全部来源再跳过。历史工具行仅作为上下文，不重新执行。无摘要的长历史分批读取，不能静默截断未覆盖消息。投影缓存以 tenant/session/run/cut/watermark/投影版本隔离，按条目数、单条字节和总字节限制容量；缓存读写隔离可变对象。

`context.assembled` 记录来源摘要、大小、准备耗时和请求估算，不保存正文；`model.started`/`model.attempt` 关联 assembly_id。`context.provider_failed` 只含 provider 名与错误码。MCP 的有效 schema/风险指纹也作为来源依赖，改变风险要求或禁用服务后旧声明不能继续发送。工具 schema 在 Run 内冻结摘要，等待恢复时使用规范化 JSON 检查一致性，恢复出的不同声明以 `context_prefix_changed` 拒绝。新增上下文写事务在 SQLite 先取得写入保留锁，再读取账本和校验租约，避免与嵌入式 worker 续租并发时发生读锁升级失败；PostgreSQL 继续使用 Run 行锁。

迁移将已有执行记录的未知来源账本标为 schema_version=0，后续不回放给模型；原始消息与受授权审计仍保留。插件可用 resource 依赖声明注册资源的 UUID、版本和 read/use 权限，每次请求重新校验跨空间授权。

### 手动记忆来源

`POST /api/v1/tenants/{tenant_id}/native/memory` 经认证上下文确定空间和所有者。`create_manual` 在同一事务中筛查正文、检查重复与拒绝墓碑、创建 `origin=manual`、`scope=user:<owner UUID>` 的草稿并通过现有 `review` 执行明确发布与容量校验。手动提交没有 Run，草稿和版本的 `source_run_id` 可空，其他来源仍保留真实 Run。读取返回空来源而非伪造运行记录；归档仍使用已有所有权校验与历史保留。

### 提示缓存与动态上下文

准备阶段将会话检查点装配为完整历史后的 `user/turn_tail` 参考块，避免更新检查点改变 system 前缀；仍保留原始历史、来源依赖与每次实际模型请求前的权限复核。技能和知识库目录先于个性化常驻内容；知识库目录按稳定 ID 排序，不受展示置顶顺序影响，但名称、说明和可见性变化仍实时生效。Run 内冻结的工具及普通更新语义不变。

运行时参考块携带 `context_source`；确定性裁剪和模型摘要只将真正的用户/历史消息作为任务边界，尾部检查点、召回资料和工作锚点不能使最新用户请求被当作旧历史压缩。

local 档位的执行可用性由全局启用、部署 allow_local 与暂停状态决定，不查询隔离验收作为准入条件，也不受认证模式限制。技能脚本仍按版本、绑定、主体和工具权限检查，执行时对 local 使用 argv；档位详情不返回 local 的网络或 CPU/内存/PID 隔离保证。

## 可恢复的会话永久删除

所有者确认后可停止任务并删除会话及全部产物，使用持久 `deleting` 状态、有效租约等待、文件锁与后台重试；关联记录、独立长期记忆和共享目录的边界见 [会话删除](session-deletion.md)。

IM 五平台个人绑定与统一会话见 [IM 渠道说明](im-channels.md)。

## 空间运行配置

空间信息的运行配置tab是唯一的运行默认值入口。`runs/space_settings.py` 管理 `tenant_runtime_settings.defaults` 完整文档及版本，`runtime_policy.py` 校验七项值：最大回合、累计Token、回答输出、运行时长、压缩触发比例、模型超时、传输重试。旧空间配置缺少比例时读取为 80%，旧 Run 快照缺少比例时由执行预算回退至 80%。新空间初始化独立系统默认；owner/admin可CAS修改并写空间审计，平台身份不能绕过成员权限。API只接受defaults与expected_version，不提供平台接口、硬上限、稀疏覆写或平台继承。

提交时将智能体当前配置投影到当前配置schema，仅保留五项预算、memory/generation及当前NativePolicy字段，再注入空间超时与重试；执行准备的技能/工具策略同样读取该冻结配置。已删除键不会传入构造器，不恢复旧算法。非法现行值或对象结构返回受控422，不写入部分Run。已有Run快照不修改。智能体可覆盖前五项预算，超时与重试由空间决定；可选摘要模型在智能体维护。个人偏好不保存受管运行参数，读取时另提供只读runtime_defaults用于新建表单。Run提交在事务内冻结生效budgets和runtime_space_policy_version，worker及幂等重放只消费快照。上下文窗口唯一来自模型配置；不保留智能体覆盖或旧策略版本。

迁移c9f508172b4d删除global_runtime_settings，空间overrides列改为完整defaults，保留原空间明确设置的六项值，其余使用系统默认，绝不复制平台值。清理智能体草稿/个人JSON退休字段；已发布版本与Run快照不修改。退休值不提供恢复兼容。服务端保留固定输入范围、有限恢复和自动工具/上下文预算，均不是可编辑平台配置。

运行终态的 `error_details` 使用独立 JSON 列保存白名单 `reason`、有限非负 `used`/`limit`；由 `nexus_core.runtime.failures` 过滤，`error_message` 只由平台控制的文本模板生成。`_finish` 在同事务更新 Run、终态事件及审计；租约回收路径也保存明确原因。RunView 追加诊断字段；旧记录迁移后为 `{}`，不改写历史原因或快照。界面依错误码和受控详情本地化，忽略历史自由文本。API 与存储的时长仍为秒，代码缺省 600 秒，UI 在读写边界转换分钟；已有显式值不重写。

输入回答的事务同时消费 InputRequest、保存用户答案与 input.received、将 waiting_input 切为 queued 并重新投递执行任务。重复同幂等键/同答案复用结果，不重复入队；已发布消息与恢复状态同事务可见，SSE 订阅不再因残留等待状态提前结束。

企业模型发现复用 provider_settings.context/provider_access 的模型管理授权和加密凭据。地址未变可读取当前企业共享供应商的已存 Key，修改地址必须提供替换 Key；不允许企业发现接口读取个人或其他企业供应商。审计 provider.models_discovered 只记录目标，不记录 Key、地址或返回目录；发现本身不保存模型及供应商草稿。



轨迹存储复用 `RunTrajectoryRecord` 的 purpose 与 JSON 快照，支持 assistant、context_summary、context_compaction；结构无变化，无迁移。`start_trajectory_record` 仅允许这三类写入，辅助操作不改变主请求的 context_manifest。摘要请求通过 parent_record_id 关联父操作，读写权限、Run 归属和 worker 租约沿用现有接口。已有 `/runs/{run_id}/trajectory` 返回三类记录，父操作 usage 为空、run_total_tokens 是同一累计账本快照，客户端必须区分操作数和模型请求数。

`context.compaction.started` 与 `context.compaction.finished` 作为普通持久 RunEvent 使用已有授权、sequence 和 SSE 续读机制；operation_id 对应压缩轨迹 id（没有轨迹端口的独立 runtime 使用 UUID）。事件不携带历史正文，不改变 Run 状态或摘要用量。

上下文整理的 JSON 快照/事件新增 phase、model_called 与摘要接受诊断；phase 变更通过同一 Run 的持久事件回放。数据仍使用现有 JSON 与 purpose，不增加表或迁移，不改变调用记录原文和读权限；有效返回但未被采用的摘要请求保存 accepted=false 和 discard_reason，实际用量保持独立累计。

IM ask_user 由 channels/questions.py 在所有文字适配器共用的收发链路中处理。RunInputService 的 respond_in_work 与 SqlAlchemyRunInputWork 支持显式调用方事务，渠道可将输入消费、Inbox 去重与回复上下文原子提交，Web 原有自持事务接口保持不变。以 channel.input_prompted 事件区分连续问题，不新增迁移；细节与边界见 [IM 渠道说明](im-channels.md#im-内回答-ask_user)。

## 压缩续接与工作检查点

`ExecutionPreparer` 重建“有效自动摘要＋切点后的完整授权历史”，以 `runtime:compaction_summary` 标明摘要来源。旧版 Session checkpoint 摘要不能保证覆盖全部历史，因此忽略其切点，从保留的源消息重建；后续自动摘要可重新推进。会话历史不再读取旧工作笔记。自动摘要仍按已有 Session 行锁追加，来源授权及工具执行时授权不变。此逻辑对照本地 Hermes `agent/conversation_compression.py` 的持久续接和 `agent/context_compressor.py` 的历史 handoff 恢复。


### 上下文压缩恢复与检查点

`runs/compaction.py` 维护 `context_compaction_states`，按 Session 与模型/策略哈希隔离，使用版本 CAS 和过期租约限制同时探测；失败冷却从 30 秒递增，最高 900 秒，结构性无收益独立计数。取消、过期源快照不增加故障次数；真实用量连续无效会短暂退避。状态不存凭据或上游错误正文。

`context_summaries.summary_metadata` 保存生成方式、输入覆盖、来源和策略版本。降级检查点不 supersede 成功摘要；`effective_summary` 保留最后有效模型链，`effective_handoff` 选最远的检查点。准备历史时记录基版本到 `ExecutionContext.handoff_id`，读时复核全部覆盖来源；保存锁定 Session，校验水位、基版本、来源归属和授权，拒绝截断。降级还要求投影完整、真实用户依据、全部来源持久且哈希与原文一致；经过工具内容裁剪的投影不能伪装完整原文检查点。后续模型摘要可在相同降级切点生成成功版本。

读取工具复用 `read_conversation`，支持 `session_id=current`，当前会话可读取工具结果但不执行。其他会话仍限本人的用户/助手消息；每次按当前 Run 来源权限过滤，并把返回来源加入依赖清单。单消息按 `offset` 分页，显式返回 `next_offset`，防止长消息尾部无法回查。新迁移为 `a7d3e5f80912`，升级旧数据的元数据默认为空；不重写原消息和已有成功摘要。


### 摘要优先请求与外置来源恢复

`messages.runtime_metadata` 增加可选 `tool_output_id` 与 `output_complete`，由宿主网关结果写入；旧行缺失字段保持兼容，不需要数据库迁移。`tool_outputs` 仍以 Run 和 invocation 归属保存公开正文，最多 200000 字符，`size_chars` 是原始长度，实际保存长度不足须明确提示；不声称保存工具内部未公开数据。

`read_conversation` 接受 sequence 或 message_id，当前会话中选定的工具消息可回读对应外置正文，offset 作用于正文，返回 next_offset；不会展开邻近结果。先验证消息所属会话/空间/所有者和历史来源权限，再验证 output 与来源 Run、tenant、调用 operation_id 匹配。旧正文标记仅兼容定位，不能授权；错误引用不返回外部正文。`read_tool_output` 仍仅访问当前 Run。其他会话和 stateless MCP 阅读范围不扩大。每次原文回读记录审计和来源依赖。

摘要继续使用 context_summaries 追加链、through_sequence、watermark 与 CAS 单探测；原生自动摘要发布失败不采用候选，也不生成替代性的降级检查点。已有降级记录兼容读取。native_run_states.progress 保存压缩后大小与快速填满计数，无新事实表或索引服务。轨迹校验失败标明 budget_validation，辅助用量仍独立留账。


### 个人对话显示偏好

`auth/preferences.py` 在既有 `users.preferences` JSON 内保存 `chat_display`，包含 `mode`（new/all/verbose/off）、`friendly_tool_labels`、`auto_collapse`。已认证用户只能更新自身偏好；局部字段合并，null 清除整块，未知字段和非法枚举或布尔值拒绝。不涉及表结构或 Runtime 行为。API 沿用 `PUT /api/v1/auth/me/preferences` 及 Cookie 写入的 CSRF 约束；缺省显示值由客户端采用 new/true/true。


### 会话准备预热

`POST /tenants/{tenant_id}/sessions/{session_id}/prepare` 刷新本人已有会话的准备缓存，`POST /tenants/{tenant_id}/agents/{agent_id}/prepare` 预热欢迎页选择的智能体。缓存有效期 10 分钟，数据库按空间、成员、智能体及可选会话隔离；刷新事务原子替换缓存代次。欢迎页条目可用于首个 Run，后续优先使用会话条目。缓存仅保存静态技能目录和常驻记忆及来源依赖，读时重新校验权限；按输入搜索、外部提供方调用和执行恢复使用既有流程。准备命中与耗时记录在 `context.assembled` 和首个主模型请求轨迹。部署前执行平台 Alembic 迁移 `a1b2c3d4e5f7`。

## 模型限流持久化延迟续跑

`ALLOWED_TRANSITIONS` 允许 `RUNNING -> QUEUED` 安全转换；`DurableRuntimeStore` 声明 `supports_rate_limit_deferral = True`。当 Native 编排器在未产生输出前返回 `RuntimeOutcome('queued', defer_seconds=...)` 时，`completion._finish` 保持 Run 为非终态（清空失败字段、不写 `ended_at`、记录 `run.queued` 事件与审计），`DurableRuntimeStore.finish` 将 `OutboxRecord` 重新排期至 `available_at = now + defer_seconds` 并调用 `session_ledger.requeue_run` 将 `started` 准入归还为 `queued`（保留原 FIFO 队头且跨 Worker 重启不产生 `unknown`）。延迟等待期间仍支持随时取消。

## 统一后台作业

`jobs/` 管理 Run 之外的 `background_jobs`。`repository.py` 在同一事务内按 `dedupe_key` 合并活动 Job，领取时原子写 `running`、owner、租约和 attempts；心跳只允许当前 owner 续租，过期租约可被其他 worker 接管。`finish/retry/cancel_row` 都校验 owner 或状态，终态保留历史。`config.py` 读取 `[background]` 的各 lane 并发、租约、心跳和轮询；未设置 `knowledge_concurrency` 时只把旧 `[knowledge].index_concurrency` 作为兼容回退。

`service.py` 提供租户 owner/admin 的列表、详情和取消。列表按租户、状态、类型和 lane 过滤；详情中的 payload 对敏感键脱敏，错误摘要也移除常见 Bearer、`token=`、`password=` 与 `sk-...` 形态。取消待执行 Job 立即写 `cancelled`，运行中只写 `cancellation_requested_at`；知识库、GraphRAG、技能安装、记忆抽取及 Wiki/FAQ 索引同步领域状态，避免 producer 再次投递同一工作。迁移动态表由 `b9d0e1f2a3c4` 创建，不修改既有领域表。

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

## 个人技能的启用、预览与保存

`skills.agent_id` 保留来源。迁移 `e918c75d4a36` 添加 `skill_activations`，主键为技能 ID 和目标智能体 ID。无记录时仅来源智能体启用。用户与租户从技能记录确定，启用前校验本人所有权、目标所属空间及运行权限。在目标智能体锁内检查同名草稿和已有技能。归档、空间同名覆盖、撤权均阻止读取和历史引用。个人会话每次准备时重新计算当前目录，旧快照不会遮挡新增项。

以下路径均相对于 `/api/v1/tenants/{tenant_id}`。列表额外返回 `id` 和 `enabled_agent_ids`。以来源智能体过滤列表时保持原语义。

| 接口 | 约束 |
| --- | --- |
| `PUT /my-skills/{skill_id}/agents/{agent_id}` | 请求体为布尔字段 enabled。只改变本人可见性，不改变智能体绑定 |
| `GET /my-skill-drafts/{name}?agent_id=...` | 返回本人平台草稿的正文、附件与内容摘要 |
| `POST /my-skill-drafts/{name}/save?agent_id=...` | 提交草稿内容摘要 digest，预览可选。锁定草稿，检查来源智能体、保存权限、内容和版本基线，复用发布扫描与构建 |

Native 的 `/技能名` 只解析用户最新输入的首个词，要求技能组、加载权限及用户和模型调用标志均允许。正文以参考资料参与上下文，并记录版本依赖。启用搜索时精简目录最多展示五项。升级先执行数据库迁移再部署应用。回退先停止新写入并回退应用，删除启用表会丢失跨智能体启用和来源停用记录，保留技能和版本。

### 智能体 Codex 配置

`agents.codex` 校验 `budgets.codex`，`runs.runtime_policy.resolve` 将显式覆盖复制进运行快照。允许 instruction_mode（default、minimal、empty）、startup_timeout_seconds（1–120 秒）、strict_isolation（仅 true）、network_access（仅 false）。未提供的键由 Worker 继承部署配置。
