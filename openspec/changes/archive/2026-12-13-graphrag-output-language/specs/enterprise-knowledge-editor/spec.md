## ADDED Requirements

### Requirement: Microsoft GraphRAG 产物语言设置

知识库编辑器的 Microsoft GraphRAG 设置 SHALL 展示产物语言选择，默认简体中文，并支持 English。
该选择 SHALL 与抽取模型、实体类型和构建缓存一起通过现有 settings 保存。

#### Scenario: 查看 GraphRAG 设置

- **WHEN** 用户选择 Microsoft GraphRAG 模式
- **THEN** 抽取设置展示产物语言，当前值来自已保存配置，没有配置时显示简体中文

#### Scenario: 保存产物语言

- **WHEN** 用户选择 English 并保存知识库
- **THEN** 提交的 `graph.language` 为 `English`
