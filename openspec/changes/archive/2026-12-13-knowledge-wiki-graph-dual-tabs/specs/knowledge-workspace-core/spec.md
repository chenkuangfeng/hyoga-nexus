## MODIFIED Requirements

### Requirement: 知识库单一 Wiki 与图谱入口

知识库内容页 SHALL 按索引策略提供双页签：Wiki 模式显示“Wiki / 图谱”，图谱或 GraphRAG 模式显示“实体 / 图谱”。
“实体”页 SHALL 保留实体、关系、分段、社区和构建状态五个子页签；“图谱”页 SHALL 只展示关系画布。Wiki 页面关系图
SHALL 可由 Wiki-only 库的“图谱”页直接打开。

#### Scenario: Wiki 模式

- **WHEN** 知识库启用 Wiki 且未启用图谱
- **THEN** 顶层显示 Wiki 和“图谱”两个页签
- **AND** “图谱”直接展示 Wiki 页面关系图

#### Scenario: GraphRAG 模式

- **WHEN** 知识库启用图谱或 GraphRAG
- **THEN** 顶层显示“实体”和“图谱”两个页签
- **AND** “实体”展示实体、关系、分段、社区和构建状态
- **AND** “图谱”只展示关系画布

#### Scenario: 同时启用 Wiki 与图谱

- **WHEN** 知识库同时启用 Wiki 和图谱
- **THEN** 顶层显示 Wiki、实体和图谱入口
- **AND** Wiki 内部仍可切换到页面关系图

#### Scenario: 移除浏览提醒

- **WHEN** 用户打开图谱画布
- **THEN** 页面顶部不显示快照延迟提醒
- **AND** 画布上方不显示截断提示

### Requirement: GraphRAG 构建与内容浏览

GraphRAG 实体页 SHALL 允许查看实体、关系、分段、社区和构建状态。构建状态 SHALL 显示当前阶段、进度、尝试次数、时间、
错误和历史构建；实体、关系、分段和社区列表 SHALL 只读取当前用户可读的最新 ready 构建。图谱页 SHALL 只使用现有
概览接口展示关系画布，不重复展示构建诊断。

#### Scenario: 浏览实体和关系

- **WHEN** 用户打开实体页的实体或关系页签
- **THEN** 列表展示当前 ready 构建的数据并支持搜索和分页
- **AND** 点击行可查看完整详情

#### Scenario: 浏览分段和社区

- **WHEN** 用户打开实体页的分段或社区页签
- **THEN** 分段展示来源文档和正文，社区展示层级、摘要和实体数量
- **AND** 半成品构建的数据不可见

#### Scenario: 浏览关系画布

- **WHEN** 用户打开图谱页
- **THEN** 页面只展示当前 ready 构建的关系画布和实体详情
- **AND** 构建进行中按 5 秒刷新，构建停止后停止轮询
