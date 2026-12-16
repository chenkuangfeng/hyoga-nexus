# 设计
沿用 WeKnora e1f9a6166 McpServerIntegrationSettings.vue 的配置和接入步骤、菜单和复制操作。按已保存端点生成 HTTP JSON，未签发时使用占位符。沿用 Nexus 空白名单语义和启停确认。签发失败保留错误反馈，复用请求版本检查，关闭抽屉和身份变更清空令牌。
复用 toolUi 工具名与说明，按 Nexus 目录分组。命令行示例使用占位符，避免把实际令牌复制到命令历史。
