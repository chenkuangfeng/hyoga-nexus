## ADDED Requirements

### Requirement: GraphRAG 产物语言

Microsoft GraphRAG SHALL 支持为实体描述、关系描述、描述摘要和社区报告指定产物语言。配置项
`graph.language` SHALL 支持 `Chinese` 与 `English`，缺省为 `Chinese`。实体名称 SHALL 保留来源文本中的写法，
结构化 JSON 字段、引用标记和检索所需元数据 SHALL 保持原有格式。

#### Scenario: 默认中文产物

- **WHEN** 用户启用 Microsoft GraphRAG 且未显式指定产物语言
- **THEN** 构建使用中文提示词生成实体描述、关系描述、描述摘要和社区报告

#### Scenario: 选择英文产物

- **WHEN** 用户将 Microsoft GraphRAG 产物语言设为 `English`
- **THEN** 构建使用 GraphRAG 原生英文提示词生成产物

#### Scenario: 切换语言后重建

- **WHEN** 用户修改产物语言并保存
- **THEN** 系统按图谱配置变更触发重建
- **AND** 新构建使用所选语言，旧构建在替换前仍是可见快照
