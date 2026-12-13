## MODIFIED Requirements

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
