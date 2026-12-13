# 设计

## 构建租约与恢复

`knowledge_graph_builds.available_at` 对 `running` 构建就是租约截止时间。`run_build` 启动后增加一个轻量心跳任务，
每 60 秒把截止时间延长到当前时间之后 10 分钟。心跳只更新仍处于 `running` 的同一构建，构建进入终态后自行退出。

`claim` 领取到已过租约的 `running` 行时视为进程异常中断，而不是普通排队：

1. 增加 `attempts`，设置 `stage='recovering'`，并在 `progress` 写入 `recovered=true`。
2. 继续复用同一个 `build_id`，因此 GraphRAG 的缓存目录和数据库抽取缓存仍可复用。
3. `run_build` 在开始前检查 `attempts`；达到 `MAX_ATTEMPTS` 时直接标记失败，避免崩溃循环无限重跑。

Microsoft 原生命令每次开始时都会删除 `output` 与 `lancedb`，但保留 `cache`。因此半成品不会被当成可查询快照；
已完成抽取的缓存可以减少重试成本。任务进程正常退出或任务被取消时，将构建退回 `pending` 并立即到期，由下一次
worker tick 继续。

## 终态清理

构建进入 `failed` 或 `cancelled` 后删除对应快照目录。非 Microsoft 模式同时删除该 `build_id` 在图存储和向量索引
中的部分写入。清理失败只记录日志，不覆盖原始构建错误，也不影响上一份 `ready` 快照。

worker 每小时最多执行一次孤儿扫描：只保留数据库中 `pending`、`running`、`ready` 的构建目录，删除终态、缺失记录
以及历史遗留目录。扫描只处理 `graphrag/<tenant-uuid>/<kb-uuid>/<build-uuid>` 结构，跳过符号链接和非 UUID 目录，
避免误删。

## 状态与兼容性

不修改表结构。`status.latest` 继续展示最新构建；恢复中的构建通过 `stage=recovering`、`progress.recovered` 和
失败原因提供诊断。失败或取消的构建从未成为可查询快照，清理目录不改变现有权限或检索结果。

## 上传批次调度

`jobs._activate` 不再在每个文档版本变为 `ready` 时调用图谱调度。索引作业完成后，`jobs.run_due` 汇总本轮完成的
知识库，并由 `_schedule_graph_if_idle` 检查：

1. 该库仍有 `pending` 或 `running` 的索引作业时不调度。
2. 仍有 `pending`、`parsed` 或 `embedded` 文档版本时不调度。
3. 队列清空后调用一次 `graph.build.schedule`，构建立即可执行，并保持每库最多一个 `pending` 构建的约束。

这样多文件并行上传时不会由第一个完成的文件触发构建；最后一批解析完成才进入图谱队列。若之后仍有文件上传，
新的索引完成会继续推进同一个待构建任务。手动重建仍通过既有入口立即排入队列，并复用同一个 `pending` 构建；
同一批索引完成后不会因此再创建第二个构建。

## 文档变更取消旧构建

图谱是整库快照，文档新增、删除或内容修改都会使运行中的旧构建失去意义。平台在文档变更事务内执行：

1. 将该库所有 `running` 构建标记为 `cancelled`，写入取消进度事件并清理错误字段。
2. 同步取消 `resource_kind='graph_build'` 的待执行或运行中统一 Job；运行中 Job 写
   `cancellation_requested_at`，由 worker 在安全检查点结束。
3. 删除文档、编辑或删除分段时，立即把同一个 `pending` 构建提前到当前时间；上传、手工发布和重解析先只取消旧
   构建，待新版本索引完成后由 `_schedule_graph_if_idle` 立即调度。

运行中的非 Microsoft 构建在分段抽取、社区报告、写入和索引阶段检查数据库状态。Microsoft 构建在批次开始、对话
完成和 Embedding 调用前检查；`run_build` 另有一个取消监视任务，每隔数秒检查构建是否已被取消，并在长时间模型
请求期间直接取消工作协程。取消异常转换为构建的 `_Cancelled`，走终态清理路径。激活前再次校验 `running` 状态和
`created_at`，确保较旧的构建不能覆盖更新的 `ready` 快照。

## 旧快照提示

`graph.views.status` 增加 `unindexed_documents`：当前有效文档尚未被可见 `ready` 构建的 `version_ids` 覆盖的数量；
解析完成前使用该文档的最新版本判断，因此新文件刚上传、尚未切换 `current_version_id` 时也会计入。图谱浏览页在存在
`ready` 快照且该值大于零时显示警告，说明新文件尚未进入图谱、当前仍使用上一份快照。构建排队或运行中时每 5 秒刷新
状态；构建失败时同时保留失败原因和重新构建入口。
