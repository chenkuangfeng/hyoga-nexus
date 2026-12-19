# 工具分组、目录装配与渐进加载

## 工具分组与调度

提案：`openspec/changes/2026-11-07-tool-expansion`。

- **分组**：`ToolDefinition.group` 在注册处声明（`builtins/registration.py`），分组本身（标签、默认开关、是否锁定）定义在 `nexus_core.native.tool_groups`。`base` 锁定；`web`、`collab`、`schedule`、`media` 默认关闭。`sandbox` 保留为内部执行可用性门控，旧智能体组开关值不再影响终端/工作区文件工具。门控仍先校验部署档位和隔离验收，再经网关 `hidden_groups` 同时过滤模型目录与直接调用。授权、访问级别、守卫、审批照常。记忆、知识库、技能脚本三处仍在 `preparation.py` 按名过滤。
- **调度**：工具可声明 `concurrency(arguments)`，返回 `parallel` / `exclusive` / `serial(key)`。未声明时沿用「只读、幂等、无副作用、无审批才并行」。可能进入审批的调用（`gateway.may_suspend`：访问级别为 `ask`，或参数命中 `HIGH` 守卫规则）一律独占，因为挂起后从第一个待处理调用恢复，并行出去的兄弟调用会被重复执行。
- **终端与工作区文件工具**（`builtins/sandbox.py`，内部 `sandbox` 组）：`list_files`、`read_file`、`search_files`、`write_file`、`edit_file`、`bash`、`job_start`、`job_wait`、`job_cancel`。智能体编辑器与企业目录把它们放在「基础工具」展示组；模型调用 ID 保持不变。模型只看到 `/workspace` 与 `/outputs`。读写同一文件按路径串行，列目录和搜索独占。`bash` 的风险：网络关闭时为 `write`，开放时为 `destructive`；`dangerous_shell_commands.json` 的规则同样作用于它。没有可用执行档位时仍返回拒绝结果，而不是访问宿主机。执行后端见 `packages/sandbox`。

## 渐进加载、schema 清洗与 Web 工具

终端和工作区文件工具在智能体编辑器及企业工具目录中归入「基础」展示组，内部稳定名称保留 `sandbox_*`。它们仍由 sandbox backend 通过 Run 的 `SandboxSessionPort` 执行，并继续经过部署可用性、隔离验收、workspace 虚拟路径、实时授权、审批和危险命令守卫；此处的分组调整不赋予 worker 宿主机任意文件或命令访问权。旧智能体保存的 `tool_groups_enabled.sandbox` 值不再控制这些工具。

- **兼容模式的渐进加载**（`bridge.py`，仅在自定义非零阈值、历史恢复或独立网关中使用）：`source == 'mcp'` 或声明 `deferrable` 的工具，其 schema 估算 token 之和达到 `NativePolicy.tool_search_min_tokens`（0 关闭）时，不再直接发给模型，改为 `tool_search` / `tool_describe` / `tool_call` 桥接工具，并在存在合格只读工具时增加 `tool_batch`。估算采用紧凑 JSON 和约 3 字符/token 的启发式，并非供应商实际 token。38 个内置工具中 5 个高频核心工具直接提供（对齐 pi 模式保留工作区读写/局部修改/终端执行四大件加上问询 `ask_user`），其余 33 个工具按需发现；与桥接工具组合后，请求中的工具数量由实际绑定、可用性与是否提供只读流水线决定。桥接目录只列工具名，匹配结果默认返回简介，include_schema 可直接返回命中 schema，`tool_describe` 按需返回完整 schema；智能体编辑器可覆盖阈值。Run 内工具块不变。`tool_call` 展开为真实工具后走完整网关管线；只能调用已绑定、已授权、未被分组隐藏、且确实被延迟的工具。
- **schema 清洗**（`nexus_core.schema`）：发给供应商的是清洗后的副本（属性名、类型数组、缺失的 `properties` 与 `required`、`$ref` 旁的 `default`、顶层组合子），模型返回的参数由 `restore` 还原属性名。
- **Web 工具**（`builtins/web.py`、`web/`，`web` 组）：`web_search` 的后端注册表有 tavily、brave、searxng，请求形状按各家公开 API 编写，未对真实服务验证；`web_fetch` 逐跳校验（协议、端口 80/443/8080/8443、解析出的每个地址都必须是公网地址），连接到校验过的字面地址并保留 SNI，手动跟随最多 5 次重定向，正文有字节上限；结果带「外部网页内容」前缀，并经过网关的注入扫描。`[web].enabled` 默认关闭。

## 目录装配的性能与隔离

`AuthorizedToolGateway` 先过滤禁用组和风险拒绝，再使用可选 `authorize_many` 授权整个候选目录；不支持批量端口的独立适配器继续逐项授权。两种路径都不缓存权限结论。结果按名字排序、schema 深拷贝后冻结在 Run 中，渐进加载仍经原有桥接工具。实际调用继续走 `authorize` 和审批，不复用目录阶段的 allow/deny。

`ToolRegistry.fork()` 只复制注册映射，复用无状态处理器。动态 MCP 注册留在 Run 映射中，不污染另一 Run 或进程 builtin 目录。
