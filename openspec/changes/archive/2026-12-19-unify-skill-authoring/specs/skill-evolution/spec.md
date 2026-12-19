## ADDED Requirements

### Requirement: 统一技能开关
系统 SHALL 通过 skill 开关控制个人技能创作，无需额外绑定创建器。

#### Scenario: 升级已有配置
- **WHEN** 已导入旧系统创建器
- **THEN** 目录隐藏该条目并保留历史，未主动启用的权限不会扩大。
