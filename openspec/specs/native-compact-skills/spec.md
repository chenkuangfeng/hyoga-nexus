# native-compact-skills Specification

## Purpose

精简 Native 请求中的工具与技能目录，让用户能在同一空间的多个智能体上复用自己的技能，并在发现、加载、执行和历史读取时维持授权边界。

## Requirements

### Requirement: 精简模型工具
Native MUST 根据实际权限提供最小工具定义，保留原调用授权和恢复语义。
#### Scenario: 按需发现
- **WHEN** 模型发现一项授权的延迟工具
- **THEN** 后续请求可以使用真实参数，调用时撤权仍拒绝
#### Scenario: 纯问候
- **WHEN** 无其他任务的首轮独立问候
- **THEN** 不提供工具定义和技能目录
#### Scenario: 点名补入场景工具
- **WHEN** 模型需要未在本轮工具列表中的已授权场景工具
- **THEN** 系统提示词列出可点名工具的名称和用途（不含参数 schema），模型用反引号点名后同一 Run 的下一轮补入该工具；普通正文、未授权名称和已撤权工具不触发，调用仍按实时授权复核

### Requirement: 统一技能目录与保存
平台 MUST 通过同一服务授权发现、加载、附件与执行，明确区分草稿和可用版本。
#### Scenario: 个人跨智能体复用
- **WHEN** 所有人明确在另一个可用的智能体启用自己的技能
- **THEN** 只有本人可用，既有会话刷新目录，撤销后拒绝读取
#### Scenario: 保存和执行
- **WHEN** 用户确认保存草稿或运行脚本
- **THEN** 检查基线、版本和权限，扫描失败不激活，脚本受部署和授权约束

### Requirement: native-compact-skills 模型工具说明
模型可见的公开工具 SHALL 以英文说明用途，将动作参数指引放入参数定义。

#### Scenario: 生成工具定义
- **WHEN** 按当前权限生成公开工具定义
- **THEN** 描述只覆盖可用动作，保持调用和权限规则。

### Requirement: 技能创作入口
Native 的 skill SHALL 根据授权提供 search、load、create、edit 和 save。

#### Scenario: 编辑私有技能
- **WHEN** 使用 edit 打开草稿
- **THEN** 返回内容与创作指引，保存仍单独鉴权，MCP 不公开创作动作。

### Requirement: 精简技能目录提示词
Native 系统提示词中的技能目录段 SHALL 采用无参数冗余的触发规则与可用技能列表，不重复公开工具的参数调用语法。

#### Scenario: 渲染可用技能索引
- **WHEN** Native 运行存在已授权的可用技能
- **THEN** 输出 `## Skills` 触发与优先级原则及 `### Available skills` 列表（开启搜索时最多内联 5 项），始终注明列表只包含部分技能并提示通过 skill 工具的 search 动作查询其余可见技能（未开启搜索时不提示），不包含重复的工具参数名教学；无可用技能时不注入该块。
