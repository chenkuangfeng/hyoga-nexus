# 设计

## 后端表缓存

`microsoft._table(path, name)` 改为按单表缓存，缓存键包含不可变构建快照路径和表名。缓存上限按约三份快照估算，
并在快照目录删除时整体清理，避免旧构建的 DataFrame 长期占用内存。

读取路径按操作收敛：

| 操作 | 读取表 |
| --- | --- |
| 概览（无中心实体） | `entities`、`relationships`、`community_reports` |
| 概览（指定中心实体） | `entities`、`relationships` |
| 实体分页 | `entities` |
| 关系分页 | `entities`、`relationships` |
| 分段分页 | `text_units` |
| 社区分页 | `communities`、`community_reports` |
| Local Search 上下文 | 全部五张表 |

分页和搜索仍复用同一份缓存表，避免每翻一页重新解析 Parquet。快照 id 不可变，因此无需按文件修改时间失效。

## 前端请求收敛

`KnowledgeGraphBrowser` 增加独立的 `overviewLoading`、`overviewError` 和请求序号：

- 只有当前子页签为“实体”时才请求概览。
- 新请求会作废旧请求，避免快速搜索或切换页签时旧响应覆盖新状态。
- 状态轮询命中 `building`/`catchingUp` 时只更新构建信息；除首次加载、手动刷新或 `ready.id` 变化外不重新读表。
- 概览失败在本区域显示“图谱数据加载失败，请重试”，保留实体表格和刷新入口。

`KnowledgeGraphView` 同样使用概览请求序号，把加载失败显示为错误而不是空图谱；快速切换中心实体或返回全图时，
迟到的旧概览响应不得覆盖最新选择。

## 重建期间行为

构建任务写入新的快照目录，界面继续读取上一份 `ready` 快照。新构建完成后状态接口返回新的 `ready.id`，前端再
换图；旧快照清理后后端缓存同步失效。这样轮询成本保持在状态查询级别，不与 GraphRAG 索引争抢 Parquet 读取。
