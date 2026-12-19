# 授权管线、风险分级与参数守卫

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
