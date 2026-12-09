# 任务清单：自动任务平台演进（阶段 1–3）

## 阶段 1：核心调度、运行账本、双会话与全自动权限
- [x] 1.1 数据库模型与 Alembic 迁移（`sessions.kind`、`cron_jobs` 扩展、`cron_job_runs`、`notifications`、`automation_deliveries`、`automation_event_rules`、`automation_event_inbox`）
- [x] 1.2 规则引擎升级（`interval` / `daily` / `weekly` 多选 / `once` / 5 字段 Vixie `cron`、频率下限、DST 防重、`active_hours`、模板变量渲染）
- [x] 1.3 会话列表隔离（`sessions.kind = 'chat'` 默认过滤，创建自动化会话标记 `'automation'`）
- [x] 1.4 平台调度服务升级（CAS 乐观锁、`cron_job_runs` 账本、`per_run` + `carry_last_result` / `persistent`、`misfire` / `overlap`、`max_runs` / `end_at`、连续失败与终态熔断、历史清理）
- [x] 1.5 Run 提交配置透传与终态同步钩子（`RunSubmissionService` 支持自动化元数据与时长预算、`completion._finish` 与 `unknown.settle_unattended` 回写账本）
- [x] 1.6 Worker 极简全自动权限（`AutomationToolAccess` / `AutoWriteAccess` 放行常规写操作，保留 `CRITICAL`/`HIGH`/`destructive` 拦截与 `ask_user`/`schedule_manage` 禁用）

## 阶段 2：站内通知中心、活跃时段与多渠道主动投递
- [x] 2.1 通用站内通知服务与 REST API（`notifications.py` + `GET /notifications` + `POST /notifications/read` + `DELETE /notifications/read`）
- [x] 2.2 外部投递账本服务（`delivery.py`：事件入队、去重、活跃时段 `defer_notify`、重试退避与失败隔离）
- [x] 2.3 Worker 主动投递执行器（`automation_delivery_tick`：复用 `wecom_app` / `feishu` / `lark` / `dingtalk` 等连接器主动推送 + `nexus_core.egress` SSRF 防护出站 Webhook）
- [x] 2.4 任务详情投递日志查询接口（`GET /schedules/{id}/runs/{job_run_id}/deliveries`）

## 阶段 3：高阶业务自动化
- [x] 3.1 自然语言停止条件（`stop_condition` 运行态提示注入 + `schedule_stop_current` 专用工具）
- [x] 3.2 技能脚本预采集与纯脚本模式（`script_then_agent` / `script_only`、复用技能沙箱执行、空输出跳过模型）
- [x] 3.3 任务串联（`context_from_job_id` 归属与无环校验、上游摘要注入）
- [x] 3.4 外部事件两级过滤框架（`events.py` 声明式规则求值、去重与冷却、入站 HMAC Webhook 端点与内部事件派发入口）

## 工具、API 与前端适配
- [x] 4.1 扩展 `/api/v1/tenants/{tenant_id}/schedules` REST API 与事件规则/Webhook 路由
- [x] 4.2 升级对话工具 `schedule_list` / `schedule_manage` 与注册 `schedule_stop_current`
- [x] 4.3 更新前端 `apps/web/core/src/api/automation.ts` 与 `nexusAutomationAdapter.ts`（接入全部真实接口，移除空桩与已实现项的 `PlannedFeatureError`）
- [x] 4.4 更新前端 `apps/web/workspace/src/views/automation/`（移除「待实现」标签和审批/授权旧 UI，支持全量触发频率、执行模式、投递配置与高阶自动化字段）与顶栏通知铃铛对接

## 验证与文档
- [x] 5.1 后端单元测试与集成测试（45 passed：规则/DST/Cron、CAS/misfire/overlap/熔断、双会话/变量、AutoWriteAccess、通知与主动投递、停止条件/脚本/串联/事件过滤、HTTP 与 Alembic 迁移往返）
- [x] 5.2 前端自动化单元测试（42 passed）与定向 `vue-tsc` 类型检查（0 errors；本机 1.9GB RAM 环境下全量 `pnpm type-check` / `pnpm build` 触发 OOM 137，真实浏览器与全量生产构建留待统一验证）
- [x] 5.3 更新项目架构文档与 OpenSpec 任务清单，并提交推送到 `origin/main`

## 阶段 4：配置精简、只读自动化对话与五大 IM 渠道附件推送
- [x] 6.1 后端会话消息接口返回 `session` 元信息（`agent_id`、`kind`、`title`），并在 `RunSubmissionService` 中拦截交互式接口向 `kind='automation'` 会话提交新 Run
- [x] 6.2 扩展五大 IM 连接器（`wecom_app`、`wechat`、`qq`、`feishu`/`lark`、`dingtalk`）主动推送与出站文件/图片上传发送能力（`send_file`，并修正 QQ 主动文本省略空 `msg_id`）
- [x] 6.3 扩展平台投递服务（`delivery.py` 支持 `wechat`/`qq` 与 `send_attachments`、入队关联 Run 产物）与 Worker 投递执行器（`schedule.py` 读取安全产物并按平台发送附件、兼容企微 `UserIdentityRecord` 与微信 `context_token`）
- [x] 6.4 精简前端 `AutomationEditor.vue` 为三分区配置，移除技能脚本预采集入口，接入已配置 IM 渠道选择列表与「附带本次运行生成的附件」开关
- [x] 6.5 修复 `NexusChatPage.vue` / `useNativeRun.ts`：从会话元信息回显智能体，自动化会话切换为只读视图（隐藏输入框、禁用分叉与回滚、展示执行智能体与来源自动任务跳转入口）
- [x] 6.6 补充前后端自动化测试、验证并提交推送到 `origin/main`
