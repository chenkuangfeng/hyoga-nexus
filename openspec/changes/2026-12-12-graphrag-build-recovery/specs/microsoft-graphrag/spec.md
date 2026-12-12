## ADDED Requirements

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
- **THEN** 系统按每库至多一个 `pending` 构建的规则调度一次 GraphRAG，并保留防抖。

#### Scenario: 新文件等待进入图谱

- **WHEN** 新文件已上传但仍在解析，或可见快照尚未覆盖其当前有效文档版本
- **THEN** 图谱状态返回尚未覆盖的文档数，界面提示新文件尚未进入图谱且检索仍使用上一份快照。
