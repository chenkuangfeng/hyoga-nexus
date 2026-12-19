# 工具与授权网关

- **定义（ToolDefinition）**：名称、版本、JSON Schema（参数与结果投影）、风险等级、所需资源、副作用标记、幂等性标记、超时、所需 capability。
- **注册**：按名称与版本登记。处理器必须可协作取消；阻塞或资源密集的函数需要独立执行器或隔离后端。
- **ToolGateway（单调守卫）**：每次调用依次经过 schema 校验、当前授权查询（查数据库，不读快照）、风险分级、审批（如需）、执行、结果投影、审计。守卫只能收紧权限；模型不能通过参数选择主体、空间或 Run。
- **结果投影与 Spill**：工具作者提供公开结果投影。未绑定 `read_tool_output` 时，结果最多 4000 字符进入模型与事件并截断。绑定后，超过 `tool_output_inline_limit` 的公开结果写入 Run 级 `tool_outputs` 表，模型只看到预览与句柄；`read_tool_output` 按句柄与 offset 分页读取，只能读取同一 Run 的输出，每次读取写入审计。引擎在视图层裁剪更早的工具结果（只改模型视图，不改源消息）。截断与外置必须显式标注。
- **内置工具**：平台类（知识检索、记忆读取、检查点、待办、询问用户）；领域类（观澜，由领域包注册）；受控执行类（代码、文件、Web），按部署可用性开放（隔离后端要求验收，local 要求部署许可）（见 2.9）。
- **工具分组与门控**：每个工具声明 `group`；工具组出现在 Run 里需要两层同时满足——部署侧可用（沙箱通过验收、`[web].enabled`、绑定了 Wiki 库……）与智能体开关（`tool_groups_enabled`，高影响组默认关闭）。门控只收紧，授权、访问级别、守卫、审批照常。调度按调用声明 `parallel` / `exclusive` / `serial(key)`；可能进入审批的调用一律独占。绑定工具的 schema 过大时，MCP 等可延迟工具改经 `tool_search` / `tool_describe` / `tool_call`，Run 内工具块不变。
- **协作与自动任务**：`delegate_task` 在进程内嵌套一个 Run，工具集是父级的子集且不含 `collab`，需审批的操作被拒绝，用掉的 token 计入父级；自动任务以所有者身份在指定智能体上无人值守运行，采用极简全自动权限（`read_only` 仅只读 / `auto_write` 自动放行非破坏性常规写工具，不挂起等待人工审批；`CRITICAL`/`HIGH` 参数守卫与 `destructive` 风险工具仍拦截，`ask_user` / `schedule_manage` 始终禁用），每人最多 10 个活动任务，默认最短间隔 5 分钟（可通过 `[schedule].min_interval_minutes` 配置）。
- **自动任务调度、通知与高阶能力**：`/api/v1/tenants/{id}/schedules` 支持五类规则（`interval`、`daily`、`weekly` 多选、`once`、标准 5 字段 Vixie `cron`，含夏令时跳空跳过与回拨 `fold=0` 防重）、独立运行日志账本 `cron_job_runs`、`per_run`（默认，带 `sessions.kind='automation'` 与普通会话隔离，可选 `carry_last_result`）/ `persistent` 双会话模式、提示词纯文本变量替换（`{{now}}` / `{{last_run_at}}` / `{{last_success_at}}` / `{{run_id}}` / `{{automation_name}}`）、`misfire_policy` / `overlap_policy`、单次时长上限、连续失败与终态错误熔断；`/api/v1/tenants/{id}/notifications` 与 `automation_deliveries` 提供站内通知中心、`active_hours` 活跃时段及解耦的 IM 主动推送 / SSRF 防护出站 Webhook；阶段 3 支持自然语言停止条件（`stop_condition` + `schedule_stop_current`）、技能脚本预采集与纯脚本模式（`script_then_agent` / `script_only`）、任务串联（`context_from_job_id`，防环）及两级过滤外部事件触发（`automation_event_rules` / `automation_event_inbox` + `/api/v1/webhooks/automations/{rule_id}` HMAC 验签）。默认只管理本人的任务，空间 owner / admin 可用 `scope=all` 查看全部并暂停他人任务；前端 `/platform/automations` 与顶栏通知铃铛已全面接入，移除了旧「待实现」桩与挂起审批/长期授权界面。
- **工具调用加固**：借鉴 WeKnora `registry.go`、`param_cast.go`、`json_repair.go`、`truncate.go`、`policy/`；hermes `arg_coercion.py`、`agent/tool_guardrails.py`、`enforce_turn_budget`、`approval_floors.py`、`threat_patterns.py`；octop-harness `tool_guard`、`tool_order`；deepseek `repeat-tool-reminder`。
  - 执行顺序：授权 → 访问级别判断 → 参数预处理（JSON 修复、按 schema 保守转换类型、校验并返回字段级错误）→ 参数守卫 → 审批（会话放行只覆盖访问级别和 `requires_approval` 带来的审批）→ 执行 → 注入扫描 → 外置（计入每轮总预算）→ 头尾截断。
  - 工具定义按名称排序；风险改为 `read` / `probe` / `write` / `destructive`，智能体访问级别 `read_only` / `standard`（默认）/ `strict`。
  - 参数守卫：随包规则（字段沿用 octop-harness YAML，以 JSON 存放），`CRITICAL` 硬拒绝（任何放行都不能绕过），`HIGH` 必须审批，`MEDIUM` 只记录。
  - 循环检测在引擎侧：相同（工具、参数、结果）或周期 2–4 的循环先提醒，达到阈值以 `tool_loop_detected` 结束 Run。

## 参考实现

GenericAgent `ga.py`（`do_*` 分发、输出限制）；DeepSeek Harness `spill`（大输出落盘）；WeKnora `tools/` 与工具策略（每次调用复核）；Octop `agents/settings/tool_catalog.py`（工具目录与禁用策略）；octop-harness `middleware/tool_guard.py` 与 `security/tool_guard/`（执行前扫描工具参数）、`middleware/tools_filter.py`（对模型隐藏禁用工具）、`middleware/tool_order.py`（稳定工具顺序）。取舍：网关只能收紧权限；模型不能选择主体。
