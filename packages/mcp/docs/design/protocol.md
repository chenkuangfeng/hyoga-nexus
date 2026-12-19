# MCP 客户端与服务端

- **客户端**：连接外部 MCP 服务，发现工具，按工具启用，不默认开放整个服务；凭据以引用保存。
- **OAuth**（`auth_type='oauth'`，只用于 HTTP 传输）：授权码 + PKCE（S256），未预置客户端时按 RFC 7591 动态注册并按（租户、服务）复用；令牌按（租户、主体、服务）加密保存，使用前带 30 秒余量惰性刷新。资源服务器 401 恰好一次 refresh + 一次重试；刷新被拒删除令牌并返回 `mcp_oauth_required`，客户端注册被拒同时丢弃动态注册。动态令牌优先于服务级静态 `Authorization` header，`headers` / `env` 的 `credential_references` 路径保留。授权 `state` 为部署密钥加密的短时载荷；回调为公开接口，结果只经 URL 片段回前端。
- **服务端**：无状态 endpoint 把白名单内的只读工具暴露给外部 MCP 客户端（Codex / Claude Desktop / Cursor），不绑定 Run。`tools/list` 返回白名单内的只读定义；`tools/call` 在 API 进程内直接调用平台服务的无状态入口（知识检索 / web / skills / memory / conversations），每次复核工具仍在白名单、endpoint 仍启用、KB 仍在范围，不走 `AuthorizedToolGateway` 与 worker。
- **endpoint 长期令牌与 Run 临时令牌**：管理员发布的长期令牌在创建 / 轮换时签发，SHA-256 哈希存储，明文只在签发响应出现一次，挂载于 `/mcp/{endpoint_id}`；外部运行时（如 Codex）执行期间按需签发 `nxr_` 前缀的 Run 作用域临时令牌（SHA-256 哈希存于运行状态，挂载于 `/mcp/{run_id}`，Run 结束即失效）。两类令牌共用提前于全局会话 Auth 的 Bearer 鉴权中间件，映射为统一 `EndpointScope`（主体身份 + 只读工具白名单 + KB 范围）；解析失败统一返回协议级 `unauthorized`，不泄漏资源存在性。
- **客户端接入约束**：
  - 注册名用 `sha256(server_id \0 tool_name)` 加可读前缀，同名先注册者保留（WeKnora `mcp_exposure.go`）。
  - 风险取「工作区显式设置 > 曾观察到的最高声明 > 当前声明」，服务端自行降级需工作区确认（WeKnora `approval/mcp_risk.go`）。
  - 每次执行前复核目录与开关；按用户缓存工具定义，用连接参数指纹判断失效（Octop `mcp_tool_cache.py`）。
  - `McpError` 提示修正参数，输出 schema 失败提示不要改参数重试（octop-harness `mcp_tool_error.py`）。
  - 工具描述带外部数据前缀；按供应商清洗 schema（hermes `schema_sanitizer.py`）；工具较多时用 `tool_search` 渐进加载（octop-harness `tool_search.py`）。
- **高风险工具**：按风险等级要求审批，结果记录为 `action_approvals`。

## 参考实现

WeKnora `approval/mcp_risk.go`（高风险 MCP 工具审批）；Octop `connectors/custom_mcp.py`（自定义 MCP 服务）、`mcp_tool_cache.py`（按用户缓存工具定义与指纹）、`connectors/oauth/`（连接器 OAuth）；octop-harness `middleware/mcp_tools.py`（按请求过滤 MCP 工具）、`middleware/mcp_tool_error.py`（MCP 错误转为失败的工具结果）。

octop-harness `mcp.py` 参考工具接入。技能与工具过滤参考见[技能发布与执行](../../../skills/docs/design.md)。
