## ADDED Requirements

### Requirement: 外部研究工具的受控发现与转发
Codex 适配器 MUST 对显式绑定的外部研究服务逐次复核主体、租约和授权。第三方服务独立管理，经现有 Run 级 toolbox 转发时仅限无副作用的只读操作，不新增平台服务实例，不传递长期凭据。

#### Scenario: 按主体发现
- **WHEN** 任一提示词模式通过 toolbox 搜索研究工具
- **THEN** 仅列出该 Run 绑定且当前授权可用的操作、用途与参数 Schema，不泄漏其他服务元数据。

#### Scenario: 撤权与写操作
- **WHEN** 搜索后撤销授权，或试图通过只读转发提交回测、运行脚本
- **THEN** 调用返回 tool_not_allowed 并审计，已授权的参数错误只给脱敏字段提示。
