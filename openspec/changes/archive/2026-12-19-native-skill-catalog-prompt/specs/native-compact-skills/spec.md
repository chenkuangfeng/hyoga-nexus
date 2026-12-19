## ADDED Requirements

### Requirement: 精简技能目录提示词
Native 系统提示词中的技能目录段 SHALL 采用无参数冗余的触发规则与可用技能列表，不重复公开工具的参数调用语法。

#### Scenario: 渲染可用技能索引
- **WHEN** Native 运行存在已授权的可用技能
- **THEN** 输出 `## Skills` 触发与优先级原则及 `### Available skills` 列表（开启搜索时最多内联 5 项），不包含重复的工具参数名教学；无可用技能时不注入该块。
