# Spec: 后台作业编排

## Requirements

### Requirement: Run 之外的后台工作统一调度
系统 SHALL 使用 `background_jobs` 作为 Run 之外后台作业的统一调度事实源，并为每个作业记录类型、lane、状态、
幂等键、租约、尝试次数、取消请求和时间戳。领域表 SHALL 继续保存业务结果与断点状态。

#### Scenario: 持续有 Run 时后台工作仍执行
- **WHEN** worker 持续领取并执行 Run
- **THEN** 后台调度器仍按 lane 并发领取知识库、记忆、投递和维护作业，不因 Run 未清空而饿死。

#### Scenario: 重复投递只产生一个活动作业
- **WHEN** 同一文档版本或同一资源在 `pending/running` 期间被重复触发
- **THEN** 活动 `dedupe_key` 唯一，只存在一个待执行或运行中作业；终态后允许重新入队。

#### Scenario: worker 崩溃后恢复
- **WHEN** 运行中作业的租约过期而 worker 未完成
- **THEN** 另一个 worker 可以重新领取，handler 从领域断点幂等恢复，且不重复产生可见结果。

### Requirement: 后台并发按 lane 配置
系统 SHALL 从 `[background]` 读取各 lane 并发、租约、心跳和轮询配置，并 SHALL 兼容未设置时的
`[knowledge].index_concurrency`。

#### Scenario: 知识库与其他 lane 互不阻塞
- **WHEN** 一个 GraphRAG 构建长时间运行
- **THEN** 知识库索引、Wiki、投递和维护 lane 仍在各自并发上限内继续领取作业。

### Requirement: 知识库依赖链按批次触发
系统 SHALL 在文档版本索引完成后触发增强和 Wiki 合成，并 SHALL 仅在该知识库整批索引完成后触发一次
GraphRAG 构建。Wiki 页面和 FAQ 条目写入后 SHALL 进入各自索引作业。

#### Scenario: 多文件上传只构建一次图谱
- **WHEN** 同一知识库连续上传多个文件
- **THEN** 每个版本分别完成索引与向量写入，最后一版激活且没有待处理版本时才确保一个 GraphRAG 构建。

#### Scenario: Wiki 与 GraphRAG 使用已完成的索引
- **WHEN** 向量写入完成后触发 Wiki 合成或 GraphRAG
- **THEN** handler 读取已激活版本；GraphRAG 不读取仍在 `pending/parsed/embedded` 的版本。

### Requirement: 后台作业可停止
系统 SHALL 允许管理员停止待执行或运行中的作业。待执行作业立即取消；运行中作业记录取消请求，并在安全
等待点停止。系统 SHALL NOT 通过 API 伪造运行中作业已完成。

#### Scenario: 取消待执行作业
- **WHEN** 管理员取消一个 `pending` Job
- **THEN** 状态变为 `cancelled`，worker 后续不会领取。

#### Scenario: 取消运行中的 GraphRAG
- **WHEN** 管理员取消运行中的图谱构建
- **THEN** 构建收到取消请求，在下一阶段检查点停止并清理未完成产物，Job 最终为 `cancelled`。

### Requirement: 管理端 Job 监控
系统 SHALL 向租户 `owner/admin` 提供 Job 列表、详情和取消接口，并 SHALL 在管理端系统分组提供 Job 监控页面。
页面 SHALL 为已知作业类型展示可读名称和业务说明，同时 SHALL 保留内部类型供诊断。

#### Scenario: 查看历史与运行中作业
- **WHEN** 管理员按状态或类型筛选 Job
- **THEN** 页面显示当前租户匹配的历史与运行中作业，包括可读作业名称、业务说明、资源、尝试次数、时间和错误摘要。

#### Scenario: 按可读类型筛选
- **WHEN** 管理员打开作业类型筛选
- **THEN** 下拉选项显示可读名称与业务说明，选择后仍以内部 `kind` 请求服务端。

#### Scenario: 未知作业类型
- **WHEN** 列表包含未登记或未来新增的 `kind`
- **THEN** 页面显示兜底名称和说明，并保留原始 `kind`，不隐藏该作业。

#### Scenario: 非管理员访问
- **WHEN** 非 `owner/admin` 成员请求 Job 管理接口
- **THEN** 服务端拒绝，不依赖前端隐藏入口提供保护。
