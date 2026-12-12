## ADDED Requirements

### Requirement: 知识库单一 Wiki 与图谱入口

知识库内容页 SHALL 为 Wiki 只提供一个顶层页签，并为启用 GraphRAG 的知识库提供一个顶层“图谱”页签。Wiki 页面浏览和
页面关系图 SHALL 作为 Wiki 内部视图切换，不得重复占用顶层图谱页签。

#### Scenario: 启用 Wiki 的知识库

- **WHEN** 用户打开启用 Wiki 的知识库
- **THEN** 顶层只显示一个 Wiki 页签，不显示第二个 Wiki 图谱页签
- **AND** 用户可在 Wiki 内切换到页面关系图，地址保留可恢复的查询参数

#### Scenario: 启用 GraphRAG 的知识库

- **WHEN** 用户打开启用 GraphRAG 的知识库
- **THEN** 顶层显示一个“图谱”页签
- **AND** 图谱页内提供实体、关系、分段、社区和构建状态查看

### Requirement: Wiki 状态与任务跟进

Wiki SHALL 提供状态与任务跟进入口，展示待处理任务、失败任务、页面索引状态、待处理问题和最近任务。Wiki 的忙碌状态
SHALL 仅由真实 pending 任务或 pending 页面索引派生；空闲时不得显示加载中，也不得继续按活跃状态轮询。

#### Scenario: Wiki 空闲

- **WHEN** 没有 Wiki 合成/撤回任务且没有待索引页面
- **THEN** Wiki 页签和 Wiki 页面不显示 loading
- **AND** 状态接口返回 `is_active=false`，前端停止状态轮询

#### Scenario: Wiki 正在处理

- **WHEN** 存在 pending Wiki 任务或待索引页面
- **THEN** 状态入口显示处理中状态和数量
- **AND** 任务列表可查看文档、状态、尝试次数、更新时间和错误原因

#### Scenario: Wiki 任务失败

- **WHEN** 最近任务或页面索引失败
- **THEN** 状态抽屉分别展示失败任务和失败页面索引
- **AND** 失败记录本身不会让页面持续显示加载中

### Requirement: GraphRAG 构建与内容浏览

GraphRAG 图谱页 SHALL 允许查看实体、关系、分段、社区和构建状态。构建状态 SHALL 显示当前阶段、进度、尝试次数、时间、
错误和历史构建；实体、关系、分段和社区列表 SHALL 只读取当前用户可读的最新 ready 构建。

#### Scenario: 浏览实体和关系

- **WHEN** 用户打开图谱页的实体或关系页签
- **THEN** 列表展示当前 ready 构建的数据并支持搜索和分页
- **AND** 点击行可查看完整详情

#### Scenario: 浏览分段和社区

- **WHEN** 用户打开分段或社区页签
- **THEN** 分段展示来源文档和正文，社区展示层级、摘要和实体数量
- **AND** 半成品构建的数据不可见

#### Scenario: 构建进行中

- **WHEN** GraphRAG 构建处于 pending 或 running
- **THEN** 构建状态展示阶段、进度和是否使用上一份 ready 快照
- **AND** 状态按 5 秒刷新，构建停止后停止轮询

### Requirement: 内容页浏览切换不重载权限

同一知识库内容页内仅改变 `tab`、`slug`、`wiki_view`、`knowledge_id` 或 `editor` 等浏览状态时，两端路由 SHALL 直接放行，
不得重新执行身份刷新或空间权限加载。内容页 SHALL 只在知识库 ID 变化时重新加载知识库详情。

#### Scenario: 切换内容页签

- **WHEN** 用户从文档切换到 Wiki 或图谱
- **THEN** 页面保留当前知识库上下文并即时切换内容
- **AND** 不出现整页身份校验或加载遮罩
