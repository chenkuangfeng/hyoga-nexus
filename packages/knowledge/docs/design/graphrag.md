# 微软 GraphRAG

`nexus_platform.knowledge.graph.microsoft` 使用微软 GraphRAG 3.3 的标准索引流程和 Local Search 上下文构建器。平台把 Nexus 已解析的原始分段直接写成 GraphRAG Text Unit，不再让 GraphRAG 重新切分；以原生 Parquet 和 LanceDB 保存每个租户、库、构建的快照。对话和 Embedding 调用经 Nexus 的已授权模型客户端；GraphRAG 对话使用与交互 Run 相同的 `RoutedModel` + `RetryModel` 路由链，共享 `profile:{model_profile_id}` 冷却、并发与请求节奏限制。产物语言、单个构建内部的模型调用并发、抽取批次大小、单次输出上限和 GraphRAG 思考强度统一由 `[knowledge]` 的 `graph_language`、`graph_concurrent_requests`、`graph_batch_size`、`graph_max_tokens`、`graph_reasoning_effort` 控制，不再由知识库表单或 `settings['graph']` 覆盖。`graph_reasoning_effort` 只合并到 GraphRAG 后台调用，不修改模型 Profile，因此普通对话和智能体保持原设置。整体构建由 `[knowledge].graph_build_timeout_seconds` 限制（缺省 `7200` 秒，`0` 表示不设整体超时），单次对话或 Embedding 请求由 `[knowledge].graph_model_timeout_seconds` 限制（缺省 `300` 秒）。Embedding 使用 `RetryEmbedder` 执行有界限流重试。两者重试耗尽后才将稳定原因交给构建任务，成功响应会清除共享冷却。发布就绪版本后，查询由用户侧授权 Embedding 召回，智能体统一生成答案。浏览与查询按 `(快照路径, 表名)` 复用有界单表缓存，删除快照时清理缓存。

抽取或摘要调用返回空正文且 `finish_reason` 为 `length`/`max_tokens` 时，worker 使用
`model_output_exhausted`，并在日志中记录输出上限、推理字符数和 finish reason。GraphRAG 原生抽取器会按分片
吞掉模型异常，因此平台在同一构建内共享致命状态：首次完成或 Embedding 调用失败后，剩余分片立即失败，不再
逐片等待。输出预算耗尽属于确定性的模型能力与配置不匹配，构建直接标记失败并提示更换非推理抽取模型或把思考
强度设为 `none`/`minimal`，不会使用相同参数自动重试。

Microsoft 模式的实体/关系抽取按内容批次执行。批次按当前文档版本分组、版本内按分段 `ordinal` 排序，每批
`[knowledge].graph_batch_size` 个原始分段（默认 100，范围 1～1000）。单次抽取调用的输出上限由
`[knowledge].graph_max_tokens` 控制（默认 8192，范围 256～65536）；思考强度由
`[knowledge].graph_reasoning_effort` 控制（默认 `auto` 跟随模型 Profile，`none`/`minimal` 可只降低 GraphRAG
推理强度，`off` 不发送该字段）。批次是
原子重试单位：批内全部 Text Unit 成功后才写缓存文件并标记 `done`；任意一个失败则整批标记 `failed`、不写
缓存，下一次构建尝试把 `failed`/`running` 批次重置为 `pending` 后重试。批次缓存键由排序后的分段内容
SHA-256、抽取模型、实体/关系类型、指令、语言、提示词版本、GraphRAG 版本、单次输出上限和 GraphRAG 思考强度组成，不使用
`version_id`、`chunk_id` 或 `build_id`，因此文档重新上传但内容不变时仍可复用。缓存结果按租户和知识库隔离，
压缩文件存放在 `data_dir/graphrag_batches`，数据库
`knowledge_graph_batch_cache` 只保存引用、SHA-256、大小和 token 统计；文件缺失或校验失败按 miss 处理。
实体/关系合并后的摘要、社区、社区报告和向量生成仍是全部批次完成后的全局阶段。

上传完成后不在每个文件结束时单独触发图谱构建。索引作业按库汇总，只有该库没有待处理或运行中的索引作业，且没有
`pending`、`parsed`、`embedded` 文档版本时，才调度一次 GraphRAG；同一库最多保留一个 `pending` 构建，并在最后
一批解析完成后立即可执行。多文件并行上传因此只在最后一批解析完成后进入图谱队列，不会等待固定防抖窗口。

文档新增、删除或内容修改都会使当前图谱快照过期。平台在同一事务中把该库所有 `running` 构建标记为 `cancelled`，
同步取消对应统一 Job，并把最新内容对应的 `pending` 构建提前到当前时间。上传、手工发布和重解析先取消旧构建，
待新版本完成解析与索引后再立即调度，避免在文档仍处理中反复空跑；删除文档、编辑或删除分段时内容已经生效，因此
取消后立即排队。每库仍只保留一个 `pending` 构建，连续修改只更新同一个构建。运行中的非 Microsoft 构建在分段、
报告、写入和索引阶段检查取消状态；Microsoft 构建在批次、对话和 Embedding 调用前检查，并由取消监视器中止长时间
模型请求。旧构建即使晚到也不能覆盖时间更新的 `ready` 构建。

构建任务以 `available_at` 作为租约，运行期间每 60 秒续租 10 分钟。进程异常退出后，租约过期的 `running` 构建由
worker 接管并增加尝试次数，同时写入 `stage=recovering` 与 `progress.recovered=true`；达到上限后直接失败，避免
崩溃循环无限重跑。Microsoft 原生构建每次重新开始会丢弃半成品 `output` 与 `lancedb`，但保留已完成抽取的 `cache`，
因此不会把半成品暴露为可查询快照，也能减少重复模型费用。失败、取消或被替代的构建会立即清理快照；worker 每小时
还会扫描并删除终态、数据库记录已不存在或历史遗留的 `graphrag/<tenant>/<kb>/<build>` 目录，只保留
`pending`、`running`、`ready` 的构建。

多库查询逐库执行。读取派生结果前，调用者可读的有效文档版本必须覆盖整个图谱快照。新文件尚未进入图谱时，检索继续
使用上一份 `ready` 快照；图谱状态返回 `unindexed_documents`，表示当前有效文档（解析完成前使用最新版本）尚未被可见
快照覆盖的数量，界面据此提示“新文件尚未进入图谱”。文档过滤、文档替换、删除和撤权因此可能使一个旧构建暂时无法参与
查询。Text Unit 的来源映射到 Nexus 文档版本，引用定位到文档。微软模式与该库的普通 RAG 和 Wiki 互斥。旧模式的构建与
查询继续沿用原有后端。

检索测试和单库混合检索接口对微软模式复用智能体的 Local Search，返回排序后的 Text Unit 证据及图谱通道诊断。文件、标签和文件夹过滤须覆盖构建的全部来源才允许查询派生内容。知识库文件列表搜索仍按文件名和标题匹配。
