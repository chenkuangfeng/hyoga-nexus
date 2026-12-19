## ADDED Requirements

### Requirement: 技能创作入口
Native 的 skill SHALL 根据授权提供 search、load、create、edit 和 save。

#### Scenario: 编辑私有技能
- **WHEN** 使用 edit 打开草稿
- **THEN** 返回内容与创作指引，保存仍单独鉴权，MCP 不公开创作动作。
