# 工具包设计

`nexus_tools` 负责工具注册、内置工具与授权网关。网关不授予权限：绑定、实时授权与审批是工具可用的唯一途径。工具调用加固见提案 `openspec/changes/archive/2026-11-06-tool-call-hardening`。

## 模块

| 模块 | 职责 |
| --- | --- |
| `registry` | `RegisteredTool`、`ToolRegistry`、调用适配 |
| `builtins` | 内置工具与编辑器目录（`catalog.py`，返回 `risk` 与派生的 `risk_level`） |
| `gateway` | `AuthorizedToolGateway`：执行管线、外置、截断、审批与放行接入 |
| `arguments` | 参数容错和旧参数别名归一：`repair_json`、`normalize_legacy_aliases`、`coerce`、`describe_errors` |
| `output` | 头尾截断 `truncate` |
| `threats` | 工具输出注入特征扫描 |
| `policy` | 风险 × 访问级别 → `allow` / `ask` / `deny` |
| `guard` | 参数守卫：随包 JSON 规则、去混淆匹配 |

## 执行管线（`AuthorizedToolGateway.execute`）

1. 查找绑定与注册；实时授权（`ToolAccessPort.authorize`），之后按访问级别判断，`deny` 返回 `tool_authorization_denied`。
2. 参数预处理（`prepare_arguments`）：解析失败时尝试 `repair_json`；需要补齐未闭合字符串或括号即视为截断，返回 `tool_arguments_truncated`，不执行。模型工具 Schema 只暴露检查点的规范字段 `key_info`；旧 `content` 调用在校验前映射为 `key_info`，若两者同时存在则规范字段优先。之后按 schema 保守转换类型（`coerce`），校验失败返回带字段路径与原因的 `tool_arguments_invalid`（最多 5 条、1000 字符，不回显参数值）。规范化后的参数写回 `ToolCall.arguments`。
3. 参数守卫（`guard.scan`）：`CRITICAL` 返回 `tool_guard_denied`，任何放行都不能绕过；`HIGH` 以 `reason='guard'` 进入审批，会话放行不适用；所有命中写事件 `tool.guard_finding`。
4. 审批：访问级别为 `ask`（含工具声明的 `requires_approval`）或守卫要求时进入。策略触发且非 `destructive` 的审批先查会话放行（`ToolAccessPort.grant`）。审批人修改的参数重新预处理。
5. 执行（超时、取消、副作用工具的 `interrupted` 语义不变）。
6. 输出：公开投影 → 注入扫描（命中时加告警标记并写事件 `tool.injection_suspected`，不拦截；`ask_user` 与 `read_tool_output` 不扫描）→ Native 延迟外置（仅保留 200000 字符宿主安全容量并标明缺失，先保存公开原文，由请求装配器按整请求预算决定外置）；独立网关适配器仍可显式采用既有即时外置与头尾截断契约。

`definitions()` 过滤掉访问级别为 `deny` 的工具，并按工具名排序，使绑定顺序不同的智能体版本得到字节相同的工具块。引擎每轮调用 `begin_turn()` 清零每轮输出计数。

## 风险与访问级别

`ToolDefinition.risk`：`read` / `probe` / `write` / `destructive`；省略时只读工具为 `read`，其余为 `write`；只读工具只能是 `read` 或 `probe`。`risk_level` 是派生属性（read/probe → low，write → medium，destructive → high），保留一个版本。

| access \ risk | read / probe | write | destructive |
| --- | --- | --- | --- |
| `read_only` | allow | deny | deny |
| `standard`（默认） | allow | allow | ask |
| `strict` | allow | ask | ask |

声明 `requires_approval` 的工具把 `allow` 提升为 `ask`。内置工具中 `run_skill` 与 `bash` 在沙箱档位全部断网时为 `write`、任一 docker / bwrap 档位开放网络时为 `destructive`（每次审批），`propose_memory_draft` 为 `write`，其余为 `read`。`run_skill_script` 已由 `run_skill` 取代（历经 `exec_skill`），其旧名字仍被接受并在准备 Run 时忽略。

## 参数守卫规则

规则文件在 `guard/rules/`，字段沿用 octop-harness 的 YAML（`id`、`tools`、`params`、`severity`、`patterns`、`exclude_patterns`、`description`、`remediation`），以 JSON 存放以免引入 YAML 依赖。`params` 为顶层参数名，`*` 表示任意深度的全部字符串值。匹配前生成去掉拆词引号与反斜杠的变体。规则加载失败抛 `GuardRuleError`，网关不能启动。

- `dangerous_shell_commands.json`：octop-harness 危险 shell 命令规则，作用于将来的 `shell` / `execute` / `bash` 工具。
- `skill_scripts.json`：作用于 `run_skill` 的参数（参数列表与标准输入），`CRITICAL` 包括格式化磁盘、写裸设备、删除根目录、下载后管道执行、反向 shell。

## 端口

`ToolAccessPort` 必需 `authorize`、`start`、`finish`、`denied`；可选 `approval(call, reason, risk, rules)`、`grant(call)`、`observe(invocation_id, kind, payload)`、`spill`、`progress`。缺少可选方法时按「不支持」处理：不放行、不写事件，向严格一侧回退。

## 测试

`tests/test_tool_call_hardening.py`（参数容错、输出控制、循环检测、风险与访问级别、守卫）、`tests/test_tool_grants.py`（会话放行）、`tests/test_tool_output_spill.py`（外置）。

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

## 工具反馈与程序化调用

搜索支持 include_schema 直接返回命中 schema。渐进目录存在安全只读工具时额外提供 tool_batch，最多十步、前序公共结果引用及最终字段投影；逐步授权和审计，不执行任意代码或绕过输出外置。详见 [工具反馈与只读流水线](tool-pipelines.md)。


`read_conversation` 可用 `session_id=current` 回查当前会话的授权原文和工具结果，来源仍加入当前 Run 的上下文授权依赖，不能重放工具。其他会话继续遵守本人、同空间和来源授权约束。`offset` 仅作用于指定消息序号，工具文本明确提供 `next_offset`，单页和单条长度限制保持。

Native 普通和审批恢复先保存完整公开结果；请求装配需要外置时，平台验证活跃 Run/worker 租约、成员、消息归属、内容和工具调用来源，幂等写入 tool_outputs，并仅更新 messages 的 tool_output_id/output_complete 元数据，不改写正文。tool_invocations 仍保存调用状态与至多4000字符的执行摘录，不是完整结果仓库。子任务通过父 Run 的完成调用和公开输出前缀验证来源，不将子任务消息混入父会话。不信任处理器自报引用；读取工具结果不再次外置。超过宿主保存上限明确不完整，未绑定读取器的超预算正文明确失败。`read_conversation` 可用 message_id（摘要中的 source_id）替代 sequence；当前会话选中工具消息时，通过平台验证其关联调用后读取外置保存正文，offset/next_offset 分页。其他 Run 的直接 read_tool_output 仍拒绝；其他会话不扩展工具正文范围。

## Native 精简工具

新运行使用 `public.py`，目录由 `nexus_core.native.public_tools` 维护。六组基础能力包括 read、write/edit、shell、grep/glob、plan、skill。按需候选为 web_search、web_fetch、ask_user、task、memory、history、knowledge、schedule，MCP 扩展另计。独立首轮问候省略工具和技能目录。

| 入口 | 参数 |
| --- | --- |
| read | mode 选择 file、output、skill_file 或 draft。技能文件使用 root 和相对 path |
| shell | mode 选择 run、start、wait、cancel 或 skill_script。脚本使用 root、path、args 和 stdin |
| skill | action 按授权提供 search、load、create、edit 或 save；版本句柄在本次运行内解析 |
| memory、history、knowledge | action 枚举仅含已授权操作 |
| schedule | mode 为 list 或 manage。后者保留 action 指定具体管理操作 |

模型声明按轮重算。网关在并发调度、审批、执行前将调用解析为原始操作并独立校验。系统提示词另附一段不含 schema 的“可请求场景工具”清单（名称与用途）；用户请求未命中场景信号时，模型可在回复中用反引号点名清单中的工具，下一轮补入该已授权候选，普通正文和未授权名称不触发。计划只维护本次 Run 的 todo 状态。具备 `manage_skill` 权限时，`skill` 公开 `create(name, description, instructions)` 与 `edit(name)`，统一走草稿校验并在创建或打开主文档时按需附带写作指引；仅在 `manage_skill` 和 `save_skill` 均可用时公开 `save(name)`，按 write 策略提交个人版本。草稿目录通过 `manage_skill` 服务同步，路径权限与工作区独立。长期 MCP 端点仅使用只读动作映射，不公开技能创作动作。未升级的在途运行沿用原协议和 tool_search_min_tokens。新运行不使用旧阈值切换工具集。

## 模型工具说明

默认 Native 公开协议在每轮授权过滤后生成英文说明。工具描述说明用途，参数字段解释输入，`action` 或 `mode` 列出当前可用操作和对应的必填参数。文件写入与编辑通过路径区分工作区和技能草稿。模型适配器直接发送这些定义，执行时仍由网关解析并校验原始操作。图像分析沿用原协议的可见范围，第三方工具保留提供方说明。
