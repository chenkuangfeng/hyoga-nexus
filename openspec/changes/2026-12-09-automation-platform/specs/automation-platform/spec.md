# Spec: automation-platform

### ADDED Requirements

#### Requirement: 扩展调度规则与安全频率护栏
系统 MUST 支持 `interval`、`daily`、`weekly`（多选星期）、`once`（一次性定时）与标准 5 字段 Vixie `cron` 规则，并结合显式 IANA 时区计算触发时间。
- 任意重复规则（含 `cron`）的相邻触发间隔不得小于配置的最小间隔（默认 5 分钟），否则拒绝创建与更新。
- 固定时分规则遇夏令时跳空须跳过缺失时刻，遇回拨重叠仅触发较早一次（`fold=0`）。
- `once` 规则不得设置为过去时间，触发执行后自动进入 `completed` 且不再计算后续触发时间。

#### Scenario: 拒绝过密 Cron 表达式
- **WHEN** 用户提交 `{"kind": "cron", "expr": "* * * * *"}`（每分钟触发）
- **THEN** 系统返回 `schedule_interval_invalid` 错误并拒绝保存。

#### Scenario: 一次性定时任务完成后自动结束
- **WHEN** `once` 任务到期并成功创建运行
- **THEN** 任务的 `next_run_at` 置空，运行终态完成后任务状态转为 `completed`。

#### Requirement: 独立运行账本与调度策略
系统 MUST 为每次自动任务触发记录独立的 `cron_job_runs` 账本，并强制执行 `overlap_policy`、`misfire_policy`、`max_runs`、`end_at`、`max_duration_minutes` 与连续失败熔断。
- `overlap_policy = 'skip'` 时，若同一任务已有 `queued`/`running` 账本，本次触发记为 `skipped (overlap_skipped)`；`queue` 最多排队 1 条。
- `misfire_policy = 'skip'` 时，超宽限期漏触发直接推进游标；`run_once` 仅以 `trigger_kind = 'misfire'` 补跑 1 次并推进游标。
- 连续失败达到 `max_consecutive_failures`（默认 3）或遇到永久性授权/模型/智能体失效时，任务自动置为 `suspended` 并记录 `paused_reason`。

#### Scenario: 重叠触发按策略跳过
- **WHEN** 任务处于 `overlap_policy = 'skip'` 且当前有一条 `running` 账本，新的计划触发到期
- **THEN** 调度器推进游标并写入一条 `status = 'skipped'`、`error_code = 'overlap_skipped'` 的账本，不创建新的平台 Run。

#### Requirement: 双会话隔离、上次结果衔接与变量替换
系统 MUST 支持 `per_run`（默认）与 `persistent` 两种会话模式，并将自动化会话标记为 `sessions.kind = 'automation'`，从普通聊天会话列表隐藏。
- `per_run` 且开启 `carry_last_result` 时，自动将最近一次成功运行的回答摘要作为只读参考资料注入本次运行。
- 提交 Run 前，对提示词中的 `{{now}}`、`{{last_run_at}}`、`{{last_success_at}}`、`{{run_id}}`、`{{automation_name}}` 做纯文本替换，不执行任意表达式。

#### Requirement: 极简全自动执行权限（方案 A）
系统 MUST 仅提供任务级 `access_level`（`read_only` | `auto_write`），不在自动运行中挂起等待人工审批，也不维护自动化长期授权表。
- `read_only`：允许只读/探测工具，拒绝所有 `write` / `destructive` 工具。
- `auto_write`：自动放行非高危的 `write` 与 `requires_approval` 工具；`CRITICAL`/`HIGH` 参数守卫与 `destructive` 风险工具 MUST 依然被拦截。
- `ask_user` 与 `schedule_manage` 在自动运行中 MUST 始终禁用。

#### Scenario: auto_write 放行写工具但拦截高危与破坏性调用
- **WHEN** `access_level = 'auto_write'` 的自动任务依次调用常规写工具和 `destructive` 工具
- **THEN** 常规写工具无需挂起审批直接执行成功，`destructive` 工具被网关以 `tool_approval_unavailable` 拒绝。

#### Requirement: 站内通知中心与多渠道主动投递
系统 MUST 提供空间级站内通知中心（`notifications`）与独立的外部投递账本（`automation_deliveries`），支持 `active_hours` 活跃时段策略。
- 任务失败、自动熔断暂停时默认产生站内通知；成功时仅当 `notify_on_success = true` 产生通知。
- 外部投递支持已授权且支持主动发送的 IM 渠道（`wecom_app`、`wechat`、`qq`、`feishu`、`lark`、`dingtalk`、`slack`、`telegram`、`mattermost`、`yunzhijia`）与经 `nexus_core.egress` SSRF 防护的出站 Webhook，支持独立 `failure_destination`。
- `im_channel` 投递目标支持可选 `send_attachments` 开关；对企业微信应用（`wecom_app`）、QQ（`qq`）、微信（`wechat`）、飞书（`feishu`/`lark`）、钉钉（`dingtalk`）五大渠道，开启后在任务完成时自动上传并发送本次运行生成的产物附件，超出数量或大小上限的文件在文本摘要中注明。
- 外部投递失败与重试 MUST 不影响 `cron_job_runs` 已完成的执行状态。
- 非活跃时段内触发按 `active_hours.policy` 执行 `skip_run` 或 `defer_notify`（延迟投递至下一活跃窗口开始）。

#### Requirement: 自动化会话只读隔离与智能体回显
自动化会话（`sessions.kind = 'automation'`）MUST 在前后端均保持只读：
- `GET /api/v1/tenants/{tenant_id}/sessions/{session_id}/messages` MUST 返回会话元信息（含 `agent_id` 与 `kind`），确保打开自动化会话时准确回显执行智能体及来源自动任务链接，不依赖过滤后的普通会话列表。
- 前端聊天页面对 `kind = 'automation'` 会话 MUST 隐藏输入发送框、禁用消息分叉与回滚，并在底部明确提示“只读查看”及当前执行智能体。
- 后端交互式 Run 提交接口在无 `automation_context` 时 MUST 拒绝向 `kind = 'automation'` 会话提交新 Run。

#### Requirement: 高阶业务自动化（停止条件、串联与事件触发）
系统 MUST 支持自然语言停止条件、前置任务输出串联以及两级过滤的外部事件触发。
- 配置 `stop_condition` 的自动运行注入仅作用于当前任务的 `schedule_stop_current` 工具，命中条件调用后将当前任务置为 `completed`。
- 技能调用默认由智能体根据任务提示词自主完成，前端自动化编辑器不再单独暴露技能脚本预采集/纯脚本配置项（后端保留字段兼容既有数据）。
- `context_from_job_id` 仅允许引用同空间本人任务并禁止循环依赖，触发时注入上游最近成功摘要。
- 外部事件规则（Webhook 需 HMAC 验签，或内部同步/告警事件）先经声明式程序规则、去重与冷却过滤（零 Token），通过后再创建 `trigger_kind = 'event'` 的运行账本。

### MODIFIED Requirements

#### Requirement: 对话定时工具与前端自动化工作台
对话工具 `schedule_manage` MUST 同步支持 `once`、`cron`、`weekly` 多选、`session_mode`、`max_runs`、`end_at`、`stop_condition` 与 `update` 动作，但禁止模型通过对话设置 `access_level = 'auto_write'` 或外部 Webhook 地址。
前端 `/platform/automations` MUST 采用精简的三分区配置（任务内容、通知与推送、高级设置），移除技能脚本预采集配置项，提供已配置 IM 渠道勾选与附件发送开关，并移除挂起审批与长期授权管理界面。
