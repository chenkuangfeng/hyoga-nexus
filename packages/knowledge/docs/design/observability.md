# Wiki 与 GraphRAG 观测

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
