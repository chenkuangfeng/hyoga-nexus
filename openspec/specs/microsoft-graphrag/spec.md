# 微软 GraphRAG 知识库

## Requirements

### Requirement: 微软 GraphRAG 索引与查询

文档库 SHALL 可启用微软 GraphRAG 模式，使用独立快照构建原生 Parquet 和 LanceDB 产物。

#### Scenario: 使用微软 GraphRAG 检索
- **WHEN** 智能体检索微软 GraphRAG 库
- **THEN** 系统仅查询授权覆盖的有效构建并提供可追溯来源。

#### Scenario: 互斥配置
- **WHEN** 用户选择微软 GraphRAG 模式
- **THEN** 该库的普通 RAG 和 Wiki 索引关闭。

### Requirement: GraphRAG 设置与详情

标准安装在受支持的 Python 版本上 SHALL 提供 Microsoft GraphRAG。

#### Scenario: 新建文档库选择 GraphRAG
- **WHEN** 用户打开新建文档库表单并选择微软 GraphRAG
- **THEN** 索引策略区域展示抽取模型和构建缓存。

#### Scenario: 查看图谱
- **WHEN** 用户打开启用图谱的知识库详情
- **THEN** 可查看状态和图谱，具有维护权限的用户可重新构建。

### Requirement: GraphRAG 产物语言

Microsoft GraphRAG SHALL 支持为实体描述、关系描述、描述摘要和社区报告指定产物语言。配置项
`[knowledge].graph_language` SHALL 支持 `Chinese` 与 `English`，缺省为 `Chinese`；知识库表单和
`settings['graph']` SHALL NOT 覆盖该值。实体名称 SHALL 保留来源文本中的写法，结构化 JSON 字段、引用标记和
检索所需元数据 SHALL 保持原有格式。

#### Scenario: 默认中文产物

- **WHEN** `[knowledge].graph_language` 未设置
- **THEN** 构建使用中文提示词生成实体描述、关系描述、描述摘要和社区报告

#### Scenario: 选择英文产物

- **WHEN** 运维将 `[knowledge].graph_language` 设为 `English`、重启 worker 并重新构建
- **THEN** 构建使用 GraphRAG 原生英文提示词生成产物

#### Scenario: 切换语言后重建

- **WHEN** 运维修改 `[knowledge].graph_language`、重启 worker 并重新构建
- **THEN** 新构建使用新语言，旧构建在替换前仍是可见快照

### Requirement: GraphRAG 检索测试召回

检索测试 SHALL 对微软 GraphRAG 库使用 Local Search，并返回已授权的来源片段。

#### Scenario: 测试已构建的图谱库
- **WHEN** 调用者对已就绪的微软 GraphRAG 构建执行检索测试
- **THEN** 接口返回图谱召回的原文证据或可读的降级原因。

#### Scenario: 文档过滤缩小到构建的一部分
- **WHEN** 检索测试的文档范围未覆盖可用图谱构建的所有来源
- **THEN** 接口不返回该快照的派生结果。

### Requirement: 图谱内容页签与节点浏览

启用知识图谱的知识库详情 SHALL 提供与文档并列的图谱页签，并允许浏览已授权的实体与关系。

#### Scenario: 浏览知识图谱
- **WHEN** 用户打开知识图谱页签
- **THEN** 用户可查看节点和关系连线、选中实体并查看关系及描述。

#### Scenario: 切回文档
- **WHEN** 用户从知识图谱切回文档页签
- **THEN** 可继续在原有文档区域执行上传和管理。

#### Scenario: 构建产物缺失或模型限流
- **WHEN** 可见构建的产物缺失，或者重新构建时遇到模型限流
- **THEN** 图谱状态 SHALL 显示对应原因，且保留重新构建入口。

### Requirement: GraphRAG 后台模型调用限流恢复

Microsoft GraphRAG 索引 SHALL 对抽取、社区报告等后台对话模型调用使用与 Native Run 一致的限流重试策略。
在尚未产生输出时遇到 `model_rate_limited`、`model_provider_unavailable` 或 `model_timeout`，后台调用 SHALL
按策略退避并重试；重试耗尽后才将构建标记为失败并保留稳定原因。

#### Scenario: 抽取调用遇到临时限流

- **WHEN** GraphRAG 构建调用模型时收到 429 或 `model_rate_limited`
- **THEN** 后台调用在策略允许的范围内等待并重试，构建不因单次限流立即失败。

#### Scenario: 重试耗尽

- **WHEN** 模型持续限流超过重试策略
- **THEN** 构建状态保留 `model_rate_limited`，按既有任务退避策略再次调度，并最终显示可读失败原因。

### Requirement: GraphRAG 输出预算耗尽诊断与快速失败

Microsoft GraphRAG 构建 SHALL 区分推理耗尽输出预算与普通空响应。正文为空且 `finish_reason` 为
`length` 或 `max_tokens` 时，系统 SHALL 使用 `model_output_exhausted` 并保留模型、输出上限、推理字符数和
finish reason 用于诊断。

一次构建内首次记录到模型完成或 Embedding 错误后，后续同类调用 SHALL 立即失败，不得继续为剩余分片重复
访问模型。`model_output_exhausted` SHALL 作为确定性配置问题使构建直接失败，并提示选择非推理抽取模型或
降低思考强度；系统不得使用相同模型和参数自动重试该构建。

#### Scenario: 推理模型耗尽输出预算

- **WHEN** 抽取调用返回 `finish_reason=length` 或 `max_tokens`，正文为空且存在推理内容
- **THEN** 构建记录 `model_output_exhausted`，日志包含输出上限和推理字符数
- **AND** 错误提示用户更换非推理抽取模型或将思考强度设为 `none`/`minimal`

#### Scenario: 首次模型错误后快速失败

- **WHEN** GraphRAG 构建中的一次完成或 Embedding 调用已经失败
- **THEN** 同一构建后续调用立即返回同一稳定原因，不再逐一处理剩余分片

#### Scenario: 输出耗尽不重复自动重试

- **WHEN** 构建因 `model_output_exhausted` 结束
- **THEN** 构建标记为失败并保留可读原因，不以相同模型和参数继续自动重试

#### Scenario: 普通空响应保持原有分类

- **WHEN** 模型返回空正文但没有触发输出上限
- **THEN** 继续使用 `model_empty_response`，不误报为推理预算耗尽

### Requirement: GraphRAG 可观测浏览

GraphRAG 状态接口 SHALL 返回最新构建历史和构建时间信息。图谱浏览接口 SHALL 支持实体、关系、分段和社区四类分页读取，
并只暴露最新 ready 构建中调用者有权读取的数据。Microsoft GraphRAG 浏览 SHALL 按当前操作只读取所需原生表，并复用
单表缓存；删除快照时 SHALL 清理对应缓存。构建进度 SHALL 有界记录最近几次阶段事件，并通过状态接口的构建历史返回。

#### Scenario: 查看构建历史

- **WHEN** 用户打开图谱状态
- **THEN** 可看到当前构建的阶段、进度、尝试次数、创建/更新时间和最近历史
- **AND** 错误构建保留稳定错误原因和重新构建入口

#### Scenario: 查看 Microsoft 原生分段

- **WHEN** 用户浏览 Microsoft GraphRAG 构建的分段
- **THEN** 接口读取原生 `text_units` 并映射来源文档
- **AND** 产物缺失时返回可读错误，不返回其他构建的数据

#### Scenario: 重建期间浏览旧快照

- **WHEN** 新的 GraphRAG 构建处于排队或运行状态
- **THEN** 用户仍可浏览上一份 ready 快照
- **AND** 状态轮询不会重复读取该快照的 Parquet 表

#### Scenario: 概览读取失败

- **WHEN** 图谱概览接口读取失败
- **THEN** 界面显示加载失败和重试入口，不将其显示为“尚无可用图谱”

#### Scenario: 查看最近进展

- **WHEN** 用户查看最近 GraphRAG 构建任务详情
- **THEN** 状态历史包含该任务最近几次阶段事件
- **AND** Microsoft GraphRAG 只显示实际报告的抽取分段或阶段，不伪造内部模型百分比

### Requirement: GraphRAG 与交互 Run 共享模型限流冷却

同一 worker 进程内的 GraphRAG 对话调用 SHALL 与交互 Run、子代理和压缩摘要共享同一模型 Profile 的路由冷却和自适应
并发状态。GraphRAG 遇到 `model_rate_limited` 后，后续 GraphRAG 与交互调用 SHALL 在冷却期内跳过或等待该路由；成功后
SHALL 清除冷却。GraphRAG SHALL 继续遵守模型 Profile 的可选并发上限和最小请求间隔。

#### Scenario: GraphRAG 触发限流后交互 Run 避开冷却路由

- **WHEN** GraphRAG 对话调用收到带 `Retry-After` 的 `model_rate_limited`
- **THEN** 共享注册表记录 `profile:{model_profile_id}` 的冷却
- **AND** 同一 Profile 的后续交互 Run 或 GraphRAG 调用在冷却期内不会立即再次请求该路由

#### Scenario: 后台与前台共享自适应并发

- **WHEN** GraphRAG 与交互 Run 同时使用一个配置了 `max_concurrency` 或 `min_request_interval_ms` 的模型 Profile
- **THEN** 两者共享该路由的并发槽位与请求节奏限制
- **AND** 限流后的串行试探成功后逐步恢复并发

#### Scenario: 成功响应清除冷却

- **WHEN** 处于冷却期的 GraphRAG 路由在到期后成功完成一次对话请求
- **THEN** 该路由的冷却与连续限流计数被清除

### Requirement: GraphRAG Embedding 限流恢复

GraphRAG 构建及其知识库索引使用的 Embedding 调用 SHALL 对未产生结果的暂时故障按 Native 重试策略恢复，并 SHALL
遵守与对话路由相同的 `Retry-After` 上限和共享冷却语义。重试耗尽后 SHALL 保留稳定错误原因并交给构建级退避。

#### Scenario: Embedding 临时限流

- **WHEN** GraphRAG 或知识库 Embedding 请求收到 429 或 `model_rate_limited`
- **THEN** 客户端在策略允许范围内等待并重试，不立即终止整次构建

#### Scenario: Embedding 冷却期不再发送请求

- **WHEN** 某 Embedding 模型 Profile 已处于共享冷却期
- **THEN** 新的 Embedding 调用先等待冷却或按策略失败，不向该路由发送真实请求

#### Scenario: Embedding 重试耗尽

- **WHEN** Embedding 持续限流超过重试策略
- **THEN** 错误保留 `model_rate_limited`，GraphRAG 构建按既有任务退避再次调度并展示可读失败原因

### Requirement: GraphRAG 构建内部并发配置

Microsoft GraphRAG SHALL 从 `[knowledge].graph_concurrent_requests` 读取单个构建内部同时向模型发起的请求数，
有效范围 `1` 到 `32`。知识库表单和 `settings['graph']` SHALL NOT 覆盖该值。

#### Scenario: 使用部署并发

- **WHEN** 运维把 `[knowledge].graph_concurrent_requests` 设为 `4`、重启 worker 并重新构建
- **THEN** 构建使用 `concurrent_requests=4`
- **AND** 抽取、摘要、社区报告和 Embedding 阶段最多同时发起 4 个模型请求

#### Scenario: 非法部署值

- **WHEN** `[knowledge].graph_concurrent_requests` 为 `0`、布尔值或超过 `32`
- **THEN** worker 启动时读取配置失败并报告明确的配置错误

### Requirement: GraphRAG 构建超时配置

Microsoft GraphRAG 构建 SHALL 支持 `[knowledge].graph_build_timeout_seconds` 限制一次完整构建的总时长，
缺省为 `7200` 秒，`0` 表示不设整体超时。构建中的单次对话和 Embedding 请求 SHALL 使用
`[knowledge].graph_model_timeout_seconds`，缺省为 `300` 秒。整体超时 SHALL 返回包含配置项和上限的明确原因，
而不是空的 `TimeoutError`。

#### Scenario: 大型语料超过旧硬编码上限

- **WHEN** 实体抽取耗时超过 25 分钟但仍低于 `graph_build_timeout_seconds`
- **THEN** 构建继续执行，不因旧硬编码上限失败

#### Scenario: 整体构建超时

- **WHEN** 构建总时长超过 `graph_build_timeout_seconds`
- **THEN** 构建记录 `GraphBuildTimeout` 与配置上限
- **AND** 按既有后台任务退避策略重新调度

#### Scenario: 关闭整体超时

- **WHEN** `graph_build_timeout_seconds = 0`
- **THEN** 不启用整体构建超时，任务仍可通过取消、worker 停止和租约恢复结束

#### Scenario: 单次模型请求超时

- **WHEN** GraphRAG 对话或 Embedding 请求超过 `graph_model_timeout_seconds`
- **THEN** 该请求按既有模型重试策略处理，不提前使用通用 30/60 秒超时

### Requirement: GraphRAG 内容批次抽取与缓存

Microsoft GraphRAG SHALL 把当前文档版本的原始分段按 `[knowledge].graph_batch_size` 切分为抽取批次，缺省 `100`，
有效范围 `1` 到 `1000`。批次 SHALL 按文档版本分组，并在版本内按分段 `ordinal` 排序。一个批次 SHALL 是原子重试和缓存单位：
批内全部 Text Unit 成功后才可写入缓存并标记完成；任意一个失败 SHALL 使整批不写缓存，并在下一次构建尝试时重试。

批次缓存键 SHALL 只由批内分段内容 SHA-256、抽取模型、实体/关系类型、指令、语言、提示词版本、GraphRAG 版本
、单次输出上限和 GraphRAG 思考强度组成，不得包含 `version_id`、`chunk_id` 或 `build_id`。文档重新上传导致版本和
分段 ID 变化但内容不变时，缓存 SHALL 继续命中。缓存文件缺失、读取失败或 SHA-256 校验失败时 SHALL 按未命中处理并重新抽取。

实体/关系摘要、社区发现、社区报告和向量生成 SHALL 在全部批次成功后作为全局阶段执行，不拆分为独立后台任务。
构建进度 SHALL 报告批次总数、完成批次数、失败批次数、缓存命中批次数和实际模型调用次数。

#### Scenario: 内容未变化时复用批次缓存

- **WHEN** 文档重新上传且分段文本与抽取配置未变化
- **THEN** 新构建不重复调用抽取模型，并按当前 chunk id 映射缓存中的实体和关系来源。

#### Scenario: 批次内部分段落失败

- **WHEN** 一个批次中的任一 Text Unit 调用模型失败
- **THEN** 该批次标记为 `failed`，不写入内容缓存
- **AND** 下一次构建尝试把失败或中断批次重置为 `pending` 后重试，已完成批次保持 `done`。

#### Scenario: 内容或抽取配置变化

- **WHEN** 分段文本、实体类型、关系类型、指令、语言、抽取模型、单次输出上限或 GraphRAG 思考强度发生变化
- **THEN** 批次缓存键变化，相关批次重新抽取。

#### Scenario: 非法 GraphRAG 通用配置

- **WHEN** `[knowledge].graph_language`、`[knowledge].graph_batch_size`、`[knowledge].graph_max_tokens` 或
  `[knowledge].graph_reasoning_effort` 非法
- **THEN** worker 启动时读取配置失败并报告明确的配置错误

### Requirement: GraphRAG 通用参数与专属思考强度

Microsoft GraphRAG SHALL 从 `[knowledge]` 读取 `graph_language`、`graph_concurrent_requests`、`graph_batch_size`、
`graph_max_tokens` 和 `graph_reasoning_effort`，不得从知识库表单或 `knowledge_bases.settings['graph']` 读取这些参数。
`graph_max_tokens` 缺省 `8192`，有效范围 `256` 到 `65536`。`graph_reasoning_effort` 缺省 `auto`，有效值为
`auto`、`off`、`none`、`minimal`、`low`、`medium`、`high`、`xhigh` 和 `max`；该覆盖 SHALL 只作用于 GraphRAG
后台模型调用，不修改模型 Profile，因此普通对话和智能体不受影响。

#### Scenario: 提高输出上限

- **WHEN** 运维把 `[knowledge].graph_max_tokens` 从 `8192` 改为 `16384`、重启 worker 并重新构建
- **THEN** 抽取调用使用 `16384` 作为输出上限
- **AND** 旧批次缓存因指纹变化不再命中，按新配置重新抽取。

#### Scenario: 只关闭 GraphRAG 思考

- **WHEN** 运维把 `[knowledge].graph_reasoning_effort` 设为 `none`
- **THEN** GraphRAG 模型请求使用 `reasoning_effort = none`
- **AND** 普通对话和智能体继续使用模型 Profile 的思考强度。

### Requirement: GraphRAG 构建中断恢复与快照回收

Microsoft GraphRAG 构建 SHALL 在运行期间持续续租，并在 worker 异常退出后由租约过期自动接管同一次构建。系统
SHALL 保留可复用的 GraphRAG 缓存，丢弃半成品原生产物；最终失败、取消或失去数据库引用的快照 SHALL 被清理。

#### Scenario: 构建中途进程退出

- **WHEN** Microsoft GraphRAG 构建在执行期间进程异常退出
- **THEN** 租约到期后同一构建被重新领取，恢复次数增加，半成品 `output` 与 `lancedb` 被丢弃后重新构建。

#### Scenario: 中断后仍可复用缓存

- **WHEN** 同一构建在异常退出后被重新领取
- **THEN** 已完成抽取的 GraphRAG 原生缓存继续可用，避免无条件重做全部模型调用。

#### Scenario: 重复中断达到上限

- **WHEN** 同一构建连续异常中断并达到最大尝试次数
- **THEN** 构建标记为失败、保留稳定原因并删除对应快照目录，界面仍可发起新的重新构建。

#### Scenario: 终态或孤儿快照回收

- **WHEN** GraphRAG 快照属于失败、取消、被替代或数据库中已不存在的构建
- **THEN** worker 周期清理该目录；属于 `pending`、`running` 或 `ready` 的快照不得被删除。

#### Scenario: 清理不影响可用快照

- **WHEN** 新构建失败、取消或被回收
- **THEN** 上一份 `ready` 快照保持可查询，构建失败不会扩大检索授权范围，也不会暴露半成品内容。

### Requirement: 上传批次完成后的单次图谱调度

文档上传后的图谱构建 SHALL 在该知识库的解析与索引队列清空后调度一次，而不是每个文件完成时分别触发。已有
`ready` 快照 SHALL 在新构建完成前继续用于检索。

#### Scenario: 多文件上传尚未全部解析

- **WHEN** 同一批次仍有文档处于解析或索引阶段
- **THEN** 系统不为已完成的文件单独创建 GraphRAG 构建。

#### Scenario: 最后一批文档完成

- **WHEN** 该知识库的解析与索引队列清空
- **THEN** 系统按每库至多一个 `pending` 构建的规则立即调度一次 GraphRAG，不等待固定防抖窗口。

#### Scenario: 手工重建与自动调度重合

- **WHEN** 已有待构建任务时用户手工发起重建
- **THEN** 系统立即提前同一个 `pending` 构建，不额外创建第二个构建；只有之后又有新文档完成索引时才重新调度。

#### Scenario: 新文件等待进入图谱

- **WHEN** 新文件已上传但仍在解析，或可见快照尚未覆盖其当前有效文档版本
- **THEN** 图谱状态返回尚未覆盖的文档数，界面提示新文件尚未进入图谱且检索仍使用上一份快照。

### Requirement: 文档变更取消旧构建并立即重建

当知识库文档新增、删除或内容修改时，系统 SHALL 取消该库正在运行的 GraphRAG 构建及对应统一 Job，并按最新内容
尽快创建新的构建。删除文档、编辑或删除分段后，待构建任务 SHALL 立即可执行；上传、手工发布和重解析 SHALL 先取消
旧构建，并在新版本完成解析与索引后立即调度。纯标题、描述或自定义元数据修改不触发图谱重建。

每库 SHALL 最多保留一个 `pending` 构建；连续变更复用同一待构建任务，不得为每次变更分别创建构建。旧构建即使
继续运行，也 SHALL 在模型调用或安全检查点停止，并且不得在新构建就绪后重新激活。

#### Scenario: 删除文档时旧构建仍在运行

- **WHEN** 运行中的 GraphRAG 构建尚未完成时用户删除文档
- **THEN** 构建标记为 `cancelled`，对应统一 Job 收到取消请求
- **AND** 系统立即按删除后的最新内容创建或提前待构建任务。

#### Scenario: 修改或删除分段

- **WHEN** 用户修改分段正文、启用状态或删除分段
- **THEN** 正在运行的旧构建被取消
- **AND** 新构建立即可执行，并使用修改后的分段内容。

#### Scenario: 上传或重解析文档

- **WHEN** 用户上传新版本、手工发布或重解析文档
- **THEN** 正在运行的旧构建立即取消，但在新版本完成索引前不得启动基于旧分段的构建
- **AND** 索引完成后立即调度一次基于最新文档版本的构建。

#### Scenario: 旧 Microsoft GraphRAG 构建收到取消

- **WHEN** Microsoft GraphRAG 正在抽取、摘要、生成报告或调用 Embedding
- **THEN** 系统在后续批次或模型调用前停止，并由取消监视器中止长时间请求
- **AND** 旧构建不能继续消耗模型调用或在完成后覆盖更新的快照。

#### Scenario: 连续多次修改

- **WHEN** 用户在上一次重建完成前连续修改多个文档或分段
- **THEN** 每次变更取消运行中的旧构建，但只保留一个 `pending` 构建
- **AND** 最终构建读取全部最新内容，而不是启动多个并行旧构建。
