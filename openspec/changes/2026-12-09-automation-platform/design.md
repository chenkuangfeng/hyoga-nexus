# 设计：自动任务平台演进（阶段 1–3，极简全自动模式）

## 1. 架构决策摘要

1. **数据库驱动 CAS 调度**：沿用 Worker `schedule_tick` + `UPDATE cron_jobs ... WHERE id=:id AND version=:v AND state='active'`（校验 `rowcount == 1`），SQLite 与 PostgreSQL 行为完全一致。
2. **三层账本解耦**：
   - `cron_jobs`：任务定义、调度游标、执行模式与投递配置；
   - `cron_job_runs`：每次触发（`schedule` / `manual` / `misfire` / `event`）的完整日志、状态、关联会话与回答摘要；
   - `notifications` & `automation_deliveries`：站内通知与外部主动投递，投递重试失败不改写 `cron_job_runs` 成功态。
3. **方案 A 极简全自动权限模型**：
   - `access_level` 枚举：`read_only`（默认安全，仅允许 `read`/`probe`，拒绝 `write`/`destructive`）| `auto_write`（全自动放行非破坏性写操作）。
   - Worker 侧在 `is_scheduled_session` / 自动化 Run 中：
     - `read_only`：保留 `NoApprovalAccess` + `tool_access = 'read_only'`；
     - `auto_write`：使用 `AutoWriteAccess(tool_access)`（不暴露 `approval`，但实现 `grant(call) -> True`），配合 `AuthorizedToolGateway` 既有守卫逻辑：
       - `CRITICAL` 参数守卫：硬拒绝（不可绕过）；
       - `HIGH` 参数守卫（`guarded=True`）：不走 `grant`，直接拒绝；
       - `destructive` 风险工具：不走 `grant`，直接拒绝；
       - `read` / `probe` / 常规 `write`（含 `requires_approval=True`）：自动放行；
     - `ask_user`、`schedule_manage` 始终从绑定工具集中剔除。
4. **纯 Python 标准 5 字段 Vixie Cron 解析器**：
   - 在 `nexus_platform.schedule.rules` 实现零外部依赖的 5 字段 Vixie Cron（`minute hour dom month dow`），遵循 Vixie DOM/DOW 语义（任一为 `*` 取交集，皆受限时取并集），支持范围、步长、列表、`0`/`7` 周日归一，严格校验未来 6 次相邻间隔 `>= min_interval_minutes`，并在夏令时（DST）跳空跳过、回拨重叠时固定时分仅触发 `fold=0`。

## 2. 数据库迁移设计（`migrations/platform`）

单次正向可逆迁移 `e2a4c6f8b0d1_automation_platform.py`（基于当前 head `a1b2c3d4e5f7`）：

### 2.1 `sessions` 表
- 新增 `kind VARCHAR(24) NOT NULL DEFAULT 'chat'`（`chat` | `automation`）。
- 历史由 `cron_jobs.session_id` 引用的会话在迁移中标记为 `kind = 'automation'`。
- `list_sessions` 默认过滤 `SessionRecord.kind == 'chat'`（保留可选 `include_automation: bool = False`）。

### 2.2 `cron_jobs` 表扩展
- `session_id` 调整为可空（兼容 `per_run` 模式）。
- `next_run_at` 调整为可空（`once` / `completed` / `paused` / `suspended` / 纯事件触发可为空）。
- 新增列：
  - `description VARCHAR(500) NOT NULL DEFAULT ''`
  - `model_profile_id UUID NULL`（FK `model_profiles.id` ON DELETE SET NULL）
  - `session_mode VARCHAR(16) NOT NULL DEFAULT 'persistent'`（新任务接口默认 `'per_run'`，存量迁移保持 `'persistent'`）
  - `carry_last_result BOOLEAN NOT NULL DEFAULT false`
  - `misfire_policy VARCHAR(16) NOT NULL DEFAULT 'skip'`（`skip` | `run_once`）
  - `overlap_policy VARCHAR(16) NOT NULL DEFAULT 'skip'`（`skip` | `queue`）
  - `access_level VARCHAR(16) NOT NULL DEFAULT 'read_only'`（`read_only` | `auto_write`）
  - `limits JSON NOT NULL DEFAULT '{}'`（含 `max_duration_minutes`）
  - `max_runs INTEGER NULL`
  - `end_at TIMESTAMPTZ NULL`
  - `last_success_at TIMESTAMPTZ NULL`
  - `last_run_status VARCHAR(24) NOT NULL DEFAULT ''`
  - `consecutive_failures INTEGER NOT NULL DEFAULT 0`
  - `max_consecutive_failures INTEGER NOT NULL DEFAULT 3`
  - `paused_reason VARCHAR(240) NOT NULL DEFAULT ''`
  - `notify_on_success BOOLEAN NOT NULL DEFAULT false`
  - `active_hours JSON NULL`
  - `delivery_config JSON NOT NULL DEFAULT '{}'`
  - `stop_condition VARCHAR(500) NULL`
  - `execution_mode VARCHAR(16) NOT NULL DEFAULT 'agent'`（`agent` | `script_then_agent` | `script_only`）
  - `pre_script JSON NULL`
  - `context_from_job_id UUID NULL`（FK `cron_jobs.id` ON DELETE SET NULL）
  - `trigger_mode VARCHAR(16) NOT NULL DEFAULT 'schedule'`（`schedule` | `event` | `hybrid`）
  - `version INTEGER NOT NULL DEFAULT 1`
  - `updated_at TIMESTAMPTZ NOT NULL`

### 2.3 新增 `cron_job_runs`
- 列：`id`, `job_id` (FK `cron_jobs.id` CASCADE), `tenant_id` (FK `tenants.id` CASCADE), `owner_user_id` (FK `users.id` CASCADE), `scheduled_at`, `trigger_kind` (`schedule` | `manual` | `misfire` | `event`), `status` (`queued` | `running` | `succeeded` | `failed` | `cancelled` | `skipped` | `needs_attention`), `session_id` (NULL, FK `sessions.id` SET NULL), `run_id` (NULL, FK `runs.id` SET NULL), `effective_config` (JSON), `answer_summary` (TEXT), `error_code` (VARCHAR 80), `error_detail` (VARCHAR 500), `started_at`, `finished_at`, `created_at`。
- 约束与索引：`uq_cron_job_runs_slot (job_id, scheduled_at, trigger_kind)`、`ix_cron_job_runs_job_created (job_id, created_at)`、`ix_cron_job_runs_active (job_id, status)`、`ix_cron_job_runs_run_id (run_id)`。

### 2.4 新增 `notifications`
- 列：`id`, `tenant_id` (FK `tenants.id` CASCADE), `user_id` (FK `users.id` CASCADE), `kind`, `title`, `body`, `link`, `source_type`, `source_id`, `metadata_json` (JSON), `read_at`, `created_at`。
- 索引：`ix_notifications_user_list (tenant_id, user_id, created_at)`、`ix_notifications_user_unread (tenant_id, user_id, read_at)`。

### 2.5 新增 `automation_deliveries`
- 列：`id`, `job_run_id` (FK `cron_job_runs.id` CASCADE), `tenant_id` (FK `tenants.id` CASCADE), `event_kind` (`completed` | `failed` | `paused`), `target_key` (VARCHAR 120), `target_kind` (`im_channel` | `webhook`), `target_ref` (JSON), `payload` (JSON), `status` (`pending` | `sending` | `sent` | `suppressed` | `failed` | `unknown`), `attempts` (INTEGER), `next_retry_at`, `lease_until`, `remote_id`, `last_error`, `created_at`, `updated_at`。
- 约束：`uq_automation_deliveries_dedupe (job_run_id, event_kind, target_key)`。

### 2.6 新增 `automation_event_rules` 与 `automation_event_inbox`
- `automation_event_rules`：`id`, `job_id` (FK `cron_jobs.id` CASCADE), `tenant_id` (FK `tenants.id` CASCADE), `name`, `source_kind` (`webhook` | `kb_sync` | `market_alert` | `internal`), `filter_expr` (JSON), `dedupe_window_seconds`, `cooldown_seconds`, `enabled`, `secret_hash` (VARCHAR 64 NULL), `last_triggered_at`, `created_at`。
- `automation_event_inbox`：`id`, `rule_id` (FK `automation_event_rules.id` CASCADE), `tenant_id` (FK `tenants.id` CASCADE), `external_event_id` (VARCHAR 160), `payload` (JSON), `filter_status` (`passed` | `dropped_by_rule` | `deduped` | `cooldown` | `triggered`), `job_run_id` (NULL, FK `cron_job_runs.id` SET NULL), `received_at`。
- 约束：`uq_automation_event_inbox_ext (rule_id, external_event_id)`。

## 3. 核心执行流程与集成点

### 3.1 Run 提交与配置透传
- `RunSubmissionService.submit` / `create_run` 新增可选参数 `automation_context: dict[str, Any] | None = None`（默认 `None`，不影响普通调用）：
  - 当传入时，将 `automation` 块冻结写入 `RunRecord.config_snapshot["automation"]`（包含 `job_id`、`job_run_id`、`access_level`、`max_duration_minutes`、`stop_condition`、`system_note`）；
  - 若指定 `model_profile_id` 覆盖，仍执行 `require_model` 授权校验；
  - 若指定 `max_duration_minutes`，将 `effective_budgets["max_seconds"]` 裁剪为不超过 `max_duration_minutes * 60`（且不放大空间/平台约束）。
- 在 `RunRecord` 终态写入路径 `packages/platform/src/nexus_platform/runs/completion.py:_finish` 与 `unknown.py:settle_unattended` 中调用 `schedule.sync_run_outcome(db, run)`：
  - 更新 `cron_job_runs` 状态、耗时、错误码与最终助手回复摘要；
  - 更新 `cron_jobs` 统计、连续失败计数与自动熔断（`consecutive_failures >= max_consecutive_failures` 或终态错误码）；
  - 若 `overlap_policy == 'queue'` 且有下一条 `queued` 账本未提交 Run，由 `schedule_tick` 接续派发；
  - 写入 `notifications` 与 `automation_deliveries`（若处于非活跃时段且 `active_hours.policy == 'defer_notify'`，则将 `next_retry_at` 设为下一个活跃窗口起点）。

### 3.2 Worker 后台集成
- `apps/worker/src/nexus_worker/native.py`：
  - 识别自动化 Run（从 `config_snapshot["automation"]` 或 `is_scheduled_session`）：
    - 按 `access_level` 选择 `NoApprovalAccess`（`read_only`）或 `AutoWriteAccess`（`auto_write`）；
    - 若配置了 `stop_condition`，注册绑定当前 `job_id` 的 `schedule_stop_current` 工具；
    - 保留 `ask_user` / `schedule_manage` 禁用。
- `apps/worker/src/nexus_worker/__main__.py`：
  - 后台轮询除了调用 `schedule_tick(factory)`（到期触发、排队接续、纯脚本/预采集执行、旧运行清理），再调用 `automation_delivery_tick(factory)` 执行外部 IM / Webhook 主动投递。

### 3.3 技能脚本预采集与纯脚本模式（阶段 3）
- 复用 `nexus_skills` 与 `nexus_sandbox`（`run_skill` 同一投射与执行管线，强制要求技能属于当前空间已发布版本或内置技能且智能体已绑定）。
- `script_only`：Worker 在 `schedule_tick`（或专用协程）领取账本后直接在沙箱运行脚本，将 stdout 写入 `cron_job_runs.answer_summary`、更新状态并触发通知/投递，不创建 LLM Run。
- `script_then_agent`：先执行预采集脚本；若配置 `skip_agent_on_empty=True` 且 stdout 去空为空，直接记 `succeeded` 跳过 LLM；否则将截断后的 stdout 作为 `<pre_script_output>` 前置上下文提交 Run。

### 3.4 外部事件两级过滤（阶段 3）
- 公开 Webhook 端点 `POST /api/v1/webhooks/automations/{rule_id}`：校验 `X-Nexus-Signature`（HMAC-SHA256，使用 `secret_hash` 验签或比对）与事件 ID 幂等。
- 内部事件入口 `dispatch_automation_event(db, tenant_id, source_kind, external_event_id, payload)`：供知识库同步完成或观澜行情告警直接调用。
- 第一级过滤支持安全声明式规则（`all` / `any` 条件组合：`eq`, `ne`, `in`, `contains`, `gt`, `gte`, `lt`, `lte`, `exists`, `regex`），无 `eval`；通过去重与冷却校验后创建 `cron_job_runs(trigger_kind='event')`。

## 4. 模块与文件规划

- `packages/platform/src/nexus_platform/persistence/models/schedule.py`：扩展 `CronJobRecord`，新增 `CronJobRunRecord`、`NotificationRecord`、`AutomationDeliveryRecord`、`AutomationEventRuleRecord`、`AutomationEventInboxRecord`。
- `packages/platform/src/nexus_platform/schedule/`：
  - `rules.py`：5 种规则 + Vixie Cron + DST + `active_hours` + 模板变量渲染；
  - `service.py`：任务 CRUD、CAS 调度、`misfire`/`overlap`、双会话、`carry_last_result`、`context_from`、终态同步与熔断、历史清理；
  - `notifications.py`：站内通知服务；
  - `delivery.py`：外部投递账本创建、领取、重试与状态更新；
  - `events.py`：事件规则管理、声明式过滤求值与事件入站派发。
- `apps/worker/src/nexus_worker/schedule.py`：扩展 `ScheduleBridge`、`AutoWriteAccess`、`schedule_tick`（含预采集/纯脚本执行）、`automation_delivery_tick`（IM 主动发送 + Webhook SSRF 防护发送）。
- `apps/api/src/nexus_api/http/schedules.py`：扩展调度 API、运行账本 API、事件规则 API；新增 `notifications.py` 与 `automation_webhooks.py`（或挂载在 `schedules.py`）。
- `packages/tools/src/nexus_tools/builtins/schedule.py`：升级 `schedule_list`/`schedule_manage`，新增 `schedule_stop_current`。
- `apps/web/core/src/api/automation.ts` & `nexusAutomationAdapter.ts`：对齐全部新字段、通知接口、事件规则接口，移除「待实现」桩。
- `apps/web/workspace/src/views/automation/`：点亮频率选择、执行方式、权限档位（`read_only`/`auto_write`）、通知、投递、高阶设置（停止条件/脚本/串联/事件），移除挂起审批与长期授权 UI。
