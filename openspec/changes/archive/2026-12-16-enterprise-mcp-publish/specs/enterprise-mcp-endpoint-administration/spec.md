## ADDED Requirements

### Requirement: 企业 MCP 发布接入配置
管理端 SHALL 在同一抽屉内提供配置与客户端接入步骤。

#### Scenario: 首次签发或轮换
- **WHEN** 创建端点或轮换成功
- **THEN** 自动进入接入步骤，允许复制地址、一次性令牌和 HTTP JSON 配置

#### Scenario: 再次查看
- **WHEN** 管理员关闭抽屉后从已有端点查看接入配置
- **THEN** 仅展示已保存端点地址和带令牌占位符的配置，不发起写请求

#### Scenario: 按组配置
- **WHEN** 管理员切换一个只读工具组
- **THEN** 只更新该组的选择，接入页提供 HTTP、Claude Code 和 stdio 示例
