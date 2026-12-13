# 知识库设计

## 分层

纯领域（本包）→ 平台（`nexus_platform.knowledge`：`access` 授权、`stores` 向量库与存储注册、`service` 库与文档、
`jobs` 可恢复作业、`faq` FAQ、`wiki` Wiki、`media` 媒体与图库、`chunks` 分块版本、`search` Pre-Filter 与混合检索、
`tools` Run 侧工具与引用）→ 接口（`apps/api/.../http/knowledge.py`、`knowledge_wiki.py`）与 worker
（`knowledge_index.py`）。

## 关键流程

1. 上传：计算 SHA-256；库内已有相同哈希则返回已有文档；否则写原文件再建待处理版本与索引作业。
2. 索引作业（worker）：`pending → parsed`（解析与分块，替换版本的块）→ `embedded`（按批写入向量库，
   `indexed_count` 断点续做）→ `ready`（同一事务切换文档的当前版本，旧版本标 `superseded` 并清理其索引行）。
   解析错误直接失败；其他错误 30 秒、2 分钟、10 分钟退避，第 4 次失败。作业以 10 分钟租约领取。
3. 检索：`resolve_scope` 在平台库算出可读库与当前版本；每个库在其向量库上以 `Scope` 做服务端过滤；融合后
   回平台库取文本，再按范围过滤一次。向量通道的查询向量用查询者自己的 Key 计算，失败则关闭该通道并写审计
   `knowledge.search_degraded`。
4. 引用：工具返回的块按首次出现编号，证据登记存入 Run 进度；重复正文只输出编号；Run 完成时解析最终回答的
   `[ID:n]`。

## 解析引擎配置与探测

`nexus_knowledge.ingest.engines` 注册外部引擎的实际调用与可用性探测，`nexus_platform.knowledge.parsers` 负责空间配置、
权限、脱敏和目录合并。`engine_list()` 只根据必填配置判断“是否已填写”；`checked_engine_list()` 在此之上按需调用
`probe()`，由受控 HTTP 客户端访问外部服务。管理端草稿测试走 `check_config()`：校验 owner/admin 与未知字段，
用已保存密钥填充六星占位，合并草稿后探测，但不写入数据库。

探测语义对齐 WeKnora：MinerU 优先 `GET /v1/health` 并检查 `status=ok`，V1 服务再用 `/v1/parse/jobs` 验证鉴权，
旧版服务回退 `/docs`；MinerU Cloud 以空文件批次请求区分无效密钥与可达性；PaddleOCR-VL 以 `GET /layout-parsing`
的 5xx 判断不可用；PaddleOCR-VL Cloud 仅验证 Token 是否存在。内置、纯文本和 AnyDoc 直接返回进程内可用。

## 图库契约

`nexus_knowledge.images` 是图库的唯一声明来源：

- `GALLERY_BUILTIN_ATTRIBUTES` 描述资产自身字段（caption、ocr_text、created_at、updated_at、is_enabled）。
- `IMAGE_ATTR_REGISTRY` 同时生成 `system` 源；extent / presence 默认可筛选，`internal` 属性只供预处理调度，
  默认不进入筛选面板。
- `resolve_gallery_config()` 按 source → system → KB → user 合并使用方式，返回 `attribute_sources`、
  `attributes`、`mode` 与 `status`。Nexus 当前从 `users.preferences.gallery` 读取用户层，system/KB 层已预留。
- `constrain_gallery_filter()` 在接口层裁剪客户端搜索/排序/筛选字段；不合法字段静默丢弃，与 WeKnora 一致。
- `media.list_images()` 默认搜索 caption + ocr_text，默认按 created_at 倒序；属性缺失视为未观测，不因筛选
  或裁决被强制隐藏。

## FAQ 导入结果

`faq.import_entries()` 在同步导入后把最后一次结果写入 `knowledge_bases.settings['faq_last_import_result']`，
包含成功/失败计数、阻塞条目、导入模式、导入时间与 `display_status`。`last_import_result()` 将其整理成 WeKnora
进度形状，`set_import_result_display()` 只切换 `open` / `close`。这样前端刷新后仍能通过
`/faq/import/last-result` 恢复结果卡片，关闭操作也落库。

## 数据

平台库保存库、文档、不可变版本、块（文本与位置）、块修订、FAQ 条目、Wiki 页面与链接、转移任务、作业、
向量库与存储后端注册（密钥用部署密钥按记录 ID 绑定加密，列表打码）。存储提供方顺序与字段沿用 WeKnora `storageallowlist`；本地写入使用 `[knowledge].data_dir/files` 加相对 `path_prefix`，远程 provider 分别使用 boto3、COS、TOS 与 OSS SDK。向量与关键词索引是派生数据，由所选
向量库保存，可由块重建。

## 配置

`[knowledge]`：`data_dir`（内置存储目录）、`max_upload_mb`、`index_concurrency`，见 `configs/nexus.example.toml`。

## 已知限制

PostgreSQL、Qdrant、Elasticsearch、Milvus 引擎代码未经真实环境验证；七种远程存储 provider 因缺少真实对象存储环境同样标记为未验证；图片属性观察尚未接入真实 VLM 观测，
图库的 system 属性当前只提供契约与筛选语义。

## 微软 GraphRAG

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

## Wiki 与 GraphRAG 观测

Wiki 任务在文档版本完成解析并成为 `current_version_id` 后投递，删除文档时投递撤回任务；页面向量索引在页面写入后
由 `wiki_ingest.index_tick` 异步执行。`wiki.get_stats()` 从 `knowledge_jobs` 与 Wiki 页面的 `index_state` 派生
`pending_tasks`、`failed_tasks`、`pending_index_pages`、`failed_index_pages`、`recent_tasks` 和
`recent_index_failures`，并且只有存在 pending 任务或待索引页面时 `is_active=true`。管理界面据此显示状态抽屉和
面包屑忙碌标记；失败历史不驱忙，空闲时停止轮询。

Wiki 合成的输出上限、思考强度和输出预算耗尽重试由 `[knowledge]` 的 `wiki_max_tokens`、
`wiki_reasoning_effort`、`wiki_retry_on_output_exhaustion` 与 `wiki_retry_reasoning_effort` 控制，和 GraphRAG
一样属于部署级参数，知识库表单不保存。`wiki_ingest._ask` 取调用方预算与 `wiki_max_tokens` 的较小值，因此抽取、
摘要和页面调用可按需提高上限，而去重、目录和首页仍保留更小预算。首次调用使用 `wiki_reasoning_effort`；返回
`model_output_exhausted` 且开启重试时，以 `wiki_retry_reasoning_effort`（默认 `minimal`）重试一次。重试仍耗尽、
或关闭重试时抛出 `WikiFailed`，由知识任务编排标记为永久失败并提示提高输出上限、降低思考强度或更换非推理合成
模型。其他模型错误不触发该降级重试，继续使用既有任务退避策略。

GraphRAG 是整库快照构建，文档索引队列清空后立即调度且每库最多一个 pending 构建；文档增删改会取消运行中的旧构建。
图谱状态返回
`ready`、`latest` 与最近 `history`；构建中按 `extract → merge → communities → reports → write → index → done`
更新阶段，成功前继续使用上一份 ready 快照。Microsoft 原生管线只能稳定提供抽取分段总数和最终产物计数，界面不得伪造
内部百分比。构建记录的 `progress.events` 有界保留最近 12 条阶段事件，每条包含时间、阶段、可读说明和实际可用的计数；
调度、恢复、顺延、失败、取消和完成也会追加事件。心跳只更新租约与 `updated_at`，不写事件，避免淹没阶段信息。

`GET /knowledge/bases/{id}/graph/browse` 分页读取 ready 快照的实体、关系、来源分段和社区。builtin 模式从关系表
读取并按来源版本过滤；Microsoft 模式读取原生 `entities`、`relationships`、`text_units`、`communities` 与
`community_reports` Parquet 表，并按社区的多个标识去重。每次操作只读取所需表：概览读取实体、关系和社区报告，
实体分页只读实体，关系、分段和社区各读对应表；Local Search 才加载全部五张表。接口限制分页大小，分段正文只在详情
中完整展示。重建期间状态轮询只更新 `ready/latest/history`，可见快照 id 不变时不重新读取 Parquet。
