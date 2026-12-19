# 服务端与长期端点

## 服务端

`EndpointMCPServer` 以 SDK 的 `MCPServer` 为基类，`tools/list` 由注入的 `definitions()` 提供（平台已按 endpoint 白名单过滤），`tools/call` 由注入的 `execute_tool()` 分派。`streamable_http_app` 以 `stateless_http=True` 提供无状态工具面，供 API 以 `/mcp/{endpoint_id}` 挂载；Bearer 鉴权中间件把 endpoint 长期令牌映射为作用域化主体（机器身份 + 工具白名单 + KB 范围），解析失败统一返回协议级 `unauthorized`。工具执行在 API 进程内直接调用平台服务的无状态入口，不走 `AuthorizedToolGateway`；更完整的网关执行依赖外部 Runtime 适配器（路线图第 4/5 步）。

## 长期端点调用

新发布页将工具名写入 `tool_allowlist`。`web_search` 和 `web_fetch` 沿用原参数。其余工具在 `arguments` 中平铺 `action` 和操作参数，例如 `{"name":"knowledge","arguments":{"action":"list","limit":10}}`。

| 工具 | 可用 action |
| --- | --- |
| knowledge | search、list、read、find、outline、graph |
| skill | search、load、read |
| memory、history | search、read |

旧端点继续使用已授权的操作名。客户端以 `tools/list` 返回的名称为准，统一入口不会额外授权旧名称。

长期端点的六个统一入口与 Native 共用英文用途和参数说明。说明从只读动作集合生成，例如 `skill` 仅介绍搜索、加载和资源读取。客户端通过 `tools/list` 获取这些说明，旧操作名称仍沿用原有定义。
