# 设计

## 信息架构

知识库内容页只保留四类顶层页签：

1. 文档
2. Wiki（启用 Wiki 时）
3. 图谱（启用 GraphRAG 时）
4. 图片库

Wiki 不再额外占用一个顶层“图谱”页签。Wiki 页面内部提供“页面”和“页面关系图”两个视图，路由使用
`?tab=wiki&wiki_view=graph` 表达关系图，刷新或分享链接仍可恢复。GraphRAG 顶层页签统一叫“图谱”，页面内部使用
“实体 / 关系 / 分段 / 社区 / 构建状态”五个子页签。

兼容旧链接：`?tab=entity-graph` 映射到 GraphRAG 图谱；仅有 Wiki 的库收到 `?tab=graph` 时映射到 Wiki 页面关系图。

## 触发时机

### Wiki

Wiki 是文档级增量任务：

1. 文档版本成功解析并切换为 `current_version_id` 时，`jobs._activate` 为启用 Wiki 的库投递一个 `kind='wiki'` 任务。
2. 删除文档时投递一个没有 `version_id` 的 Wiki 撤回任务。
3. 从普通库切换为 Wiki 库时，`service` 为已有文档补投 Wiki 任务。
4. worker 先处理普通知识任务，再索引 FAQ 和 Wiki 页面，最后才运行 GraphRAG。

一个 Wiki 任务只代表一篇文档的摘要、实体/概念抽取、页面合并和目录归类。页面写完后，页面向量索引由
`wiki_ingest.index_tick` 异步完成，因此“Wiki 任务”和“页面向量索引”是两个可独立观察的阶段。

### GraphRAG

GraphRAG 是整库批量快照任务：

1. 文档版本变为 ready 后不会逐篇构 graph；`jobs.run_due` 检查该库是否仍有 pending/running 索引作业或
   pending/parsed/embedded 文档版本。
2. 队列清空后调用 `graph.build.schedule`，默认延迟 5 分钟防抖，每个库最多保留一个 pending 构建。
3. 手动“重新构建”立即把 pending 构建提前到当前时间，复用同一个排队记录。
4. worker 按 `extract → merge → communities → reports → write → index → done` 更新阶段；构建成功前继续使用上一份
   ready 快照。
5. Microsoft GraphRAG 由原生管线执行，Nexus 侧目前只能可靠报告 `extract` 的总分段数和最终产物计数，不能提供其
   内部每个模型的细粒度进度；界面必须明确这一限制，不能伪造百分比。

## 状态模型

### Wiki 状态

`GET /knowledge/bases/{kb_id}/wiki/stats` 扩展为：

- `pending_tasks`：状态为 pending 的 Wiki 合成/撤回任务数。
- `failed_tasks`：状态为 failed 的 Wiki 任务数。
- `pending_index_pages`：`index_state='pending'` 的 Wiki 页面数。
- `failed_index_pages`：`index_state='failed'` 的 Wiki 页面数。
- `ready_index_pages`：已索引页面数。
- `recent_tasks`：最近 Wiki 任务，包含文档名、状态、尝试次数、错误、创建/更新时间和下次可用时间。
- `recent_index_failures`：最近页面向量索引失败记录。
- `is_active`：仅当存在 pending Wiki 任务或 pending 页面索引时为真。

新增 `GET /knowledge/bases/{kb_id}/wiki/tasks` 分页返回 Wiki 任务，支持按状态过滤，用于“任务跟进”抽屉的完整列表。

Wiki 页面轮询只在 `is_active=true` 时持续；空闲时停止轮询，不再显示 loading。状态变化由后端真实队列派生，前端不得
用固定的 `is_active` 或本地计时器制造忙碌状态。

### GraphRAG 状态

`GET /knowledge/bases/{kb_id}/graph` 继续返回 `ready` 和 `latest`，并增加 `history`（最近构建记录）。前端展示：

- 当前可用快照和最新构建的 state、stage、attempts、created_at、updated_at、error。
- `progress.done / progress.total` 和 `progress.model_calls`；没有 done 字段时只展示阶段和已提交总量。
- 未覆盖文档数和产物缺失警告。
- 最近构建历史；构建中每 5 秒刷新，构建停止后停止轮询。

## 图谱数据浏览

新增 `GET /knowledge/bases/{kb_id}/graph/browse?resource=entities|relations|segments|communities&q=&offset=&limit=`：

- `entities`：实体名称、类型、描述、度数、来源分段数。
- `relations`：源实体、目标实体、描述、关键词、权重。
- `segments`：构建使用的文档分段（文档、版本、序号、章节、正文）；Microsoft 模式读取原生 `text_units`。
- `communities`：社区层级、标题、摘要、实体数。

接口只读取最新 ready 构建。builtin 模式按实体的 `sources.version_id` 过滤当前可读版本；Microsoft 模式要求调用者对
整个快照来源有授权，并复用 `microsoft.authorized`。没有 ready 构建或无权限时返回空列表和可见构建信息，不暴露半成品。

前端“实体”页签保留关系图画布，并在下方提供实体列表；其余页签使用可分页列表，点击行打开详情抽屉。分段正文只在详情
抽屉完整展示，列表截断，避免大库页面被长文本拖慢。

## 页面切换

内容页的页签和 Wiki 内部视图仍写入查询参数，以支持刷新、返回和分享。两端路由守卫对同一路径下仅涉及浏览状态的查询
变化直接放行：

- 企业端不再因此重新执行 `refreshFromAuthMe` 和空间权限加载。
- 工作台端不再重复执行部署能力探测。

内容页自身只在 `kbId` 变化时重新加载知识库详情；页签切换不得触发 `loadKnowledgeBaseInfo` 或 `loadKnowledgeList`。

## 风险与处理

- **大图谱列表内存**：builtin 模式先读取该构建的元素再按来源过滤，元素上限与构建上限一致；接口限制 `limit<=100`，
  前端分页，避免一次返回全部。Microsoft 模式只读取当前资源对应的 Parquet 表。
- **Microsoft 表结构差异**：读取时容忍 `title/name`、`community/community_id` 等列名差异，并把 numpy 值转换为普通
  Python 标量。
- **旧链接**：`graph`、`entity-graph` 和 `wiki_view` 做兼容映射，不要求用户手工改地址。
- **任务状态长期保留**：失败任务不会驱动忙碌状态；状态抽屉单独展示，避免把历史失败误读成正在执行。
