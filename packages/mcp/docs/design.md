# MCP 包设计

`nexus_mcp` 只做协议与投影：不持有数据库、不读部署配置、不授予权限。平台（`nexus_platform.mcp`）负责持久化、授权、令牌与审计；应用入口（`apps/worker`、`apps/api`）负责装配。

## 模块

| 模块 | 职责 |
| --- | --- |
| `_sdk.py` | 唯一允许 `import mcp.*` 的适配层。SDK 2.x 的 `ClientSession`、`stdio_client`、`streamable_http_client`、`sse_client`、`MCPServer` 等名称在此探测并对旧别名回退；`sdk_httpx()` 统一 SDK 使用的 httpx 版本，避免与包内直接请求混用 |
| `client/config.py` | 连接参数归一与校验：`TRANSPORTS`、`AUTH_TYPES`、header 非法值、大小写不敏感合并；`fingerprint`（秘密值不进入摘要）；`new_epoch` |
| `client/discovery.py` | `discover` / `call` / `validate_output`；stdio 会话池 `StdioSessionPool` |
| `client/errors.py` | `McpError` 及稳定子类；`is_unauthorized` 沿 `__cause__` / `__context__` 识别 401 |
| `client/names.py` | 外部工具名清洗、注册名、`tool_ref`、外部来源描述 |
| `oauth.py` | OAuth 2.1 协议：`AuthorizationServer` / `OAuthClient` / `TokenSet`、发现、动态注册、PKCE URL、换码、刷新 |
| `gateway/` | `tool_definition`（`source='mcp'`、`group='mcp'`、`deferrable=True`）、`make_registered_tool`、执行器协议 |
| `server/` | `EndpointMCPServer`（`tools/list` / `tools/call`）与 `streamable_http_app` |

## 错误码

| 场景 | 码 |
| --- | --- |
| 连接失败 / 调用超时 | `mcp_connection_failed` / `mcp_call_timeout` |
| 发现超时 | `mcp_discovery_timeout` |
| 服务端拒绝、输出不符 | `mcp_call_rejected` / `mcp_output_schema_failed` |
| 服务停用、工具不可用 | `mcp_service_disabled` / `mcp_unavailable` |
| 401 且需刷新 | `mcp_unauthorized`（内部，不直接到达模型） |
| OAuth 未授权 / 刷新被拒 | `mcp_oauth_required` |
| OAuth 配置或元数据无效 | `mcp_oauth_configuration_invalid` |
| OAuth 端点瞬时失败 | `mcp_oauth_unavailable` |

## 专题导航

- [MCP 客户端与服务端](design/protocol.md)
- [连接发现、指纹与 OAuth](design/client.md)
- [服务端与长期端点](design/server.md)
