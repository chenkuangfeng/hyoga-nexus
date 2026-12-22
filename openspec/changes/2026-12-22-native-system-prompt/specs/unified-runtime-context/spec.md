## ADDED Requirements

### Requirement: Native 系统指令分段
平台 MUST 为 Native 主会话提供任务执行、验证、权限与回复规则，按实际上下文附加说明并保留来源依赖。

#### Scenario: 最小配置
- **WHEN** 未配置角色和资料
- **THEN** 固定行为和回复规则各出现一次，省略空角色、技能、知识库与记忆说明

#### Scenario: 授权资料
- **WHEN** 存在可读知识库或记忆
- **THEN** 按来源补充引用或偏好优先级要求，资料不授予权限，Native 不出现 Codex 调用指引

#### Scenario: 逐轮提示
- **WHEN** 公开进度开启且需要工具
- **THEN** 要求同轮继续调用，工具发现列表只列尚需点名的授权场景工具
