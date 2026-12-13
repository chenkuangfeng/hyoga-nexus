## Requirements

### Requirement: 企业知识库完整设置编辑
管理应用 SHALL 复用与员工工作台相同的完整知识库编辑器，支持通过现有企业接口创建及编辑当前企业知识库。编辑器 SHALL 保留加载时的原生 settings 扩展配置，单次提交设置变更；已绑定的类型、存储后端和向量库 SHALL 只读。知识库管理页面 SHALL 允许通过现有受众接口为 scoped 库指定成员和部门，并 SHALL 保留调用者无权读取的受众类别。所有读取与写入 SHALL 校验企业归属和管理权限，并在身份、企业、目标变化或卸载后使旧异步操作失效。

#### Scenario: 创建后继续设置
- **WHEN** 管理员创建企业知识库成功
- **THEN** 编辑器使用响应中的同一知识库 ID 继续读取和配置，且不会关闭编辑器或再次创建副本

#### Scenario: 创建后读取失败
- **WHEN** 创建已成功但读取新资源失败
- **THEN** 页面保留已创建 ID 并允许重试读取同一资源

#### Scenario: 保存完整设置
- **WHEN** 管理员修改可编辑设置并保存
- **THEN** 系统在原生 settings 快照上合并未知扩展配置与分块配置，一次 PATCH 提交；不可变绑定不包含在更新请求中

#### Scenario: 作用域变化
- **WHEN** 账号、企业、目标或权限变化，或编辑器卸载
- **THEN** 旧异步链不得继续向原请求之外的作用域发起后续读取或写入，也不得覆盖新编辑状态

#### Scenario: 可见范围兼容
- **WHEN** 编辑现有知识库或新建知识库
- **THEN** 编辑器保留已有 private、tenant 或 scoped 范围；新建仅提供当前支持的 private/tenant 选项，不创建缺少受众配置的 scoped 资源

#### Scenario: 配置部门和成员受众
- **WHEN** 企业知识库管理员打开读取范围并具有组织或成员目录权限
- **THEN** 页面从当前企业的真实目录选择部门/成员，确认后整体替换受众；无权或查询失败的类别保持原分配并禁止编辑该类别

#### Scenario: 受众收窄影响已分配智能体
- **WHEN** 新受众会让已分配智能体的使用者失去读取权
- **THEN** 服务端拒绝变更，页面保留当前目录与可重试状态，不显示保存成功

### Requirement: Microsoft GraphRAG 产物语言设置

知识库编辑器的 Microsoft GraphRAG 设置 SHALL 展示产物语言选择，默认简体中文，并支持 English。
该选择 SHALL 与抽取模型、实体类型和构建缓存一起通过现有 settings 保存。

#### Scenario: 查看 GraphRAG 设置

- **WHEN** 用户选择 Microsoft GraphRAG 模式
- **THEN** 抽取设置展示产物语言，当前值来自已保存配置，没有配置时显示简体中文

#### Scenario: 保存产物语言

- **WHEN** 用户选择 English 并保存知识库
- **THEN** 提交的 `graph.language` 为 `English`
