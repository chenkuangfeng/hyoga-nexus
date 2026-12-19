## ADDED Requirements

### Requirement: 智能体级 Codex 配置
编辑器 SHALL 区分 Native 和 Codex，只有 Codex 展示基础指令、启动超时、强制严格隔离和禁止命令联网。

#### Scenario: 发布和执行
- **WHEN** 智能体发布后由 Codex 执行
- **THEN** 使用版本中显式配置的指令和 1–120 秒启动超时，未设置的参数继承部署配置，不能放宽部署隔离或网络限制。
