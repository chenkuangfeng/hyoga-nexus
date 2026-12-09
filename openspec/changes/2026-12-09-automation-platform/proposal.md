# 提案：自动任务平台演进（阶段 1–3，极简全自动模式）

## 1. 背景与动机

当前 `hyoga-nexus` 已具备基础定时任务闭环（`cron_jobs`、Worker `schedule_tick`、`/api/v1/tenants/{tenant_id}/schedules`、对话工具 `schedule_list`/`schedule_manage` 及复用的 `/platform/automations` 前端），但仍停留在精简 MVP 阶段：

- 触发规则仅支持每 N 分钟（`>= 15`）、每天定点、每周单天，前端中的工作日、每月、每小时、一次性定时、自定义 Cron 均标为「待实现」；
- 强制单一持久会话（`persistent`），无独立运行日志账本，缺少每次新建会话（`per_run`）、携带上次结果摘要（`carry_last_result`）、重叠策略（`overlap_policy`）、漏触发策略（`misfire_policy`）、单次时长限制、连续失败熔断与提示词变量替换；
- 运行结果没有站内通知中心与外部主动投递（IM 主动推送 / 出站 Webhook / 免打扰活跃时段）；
- 缺少高阶自动化能力：自然语言停止条件（模型满足条件自动停止调度）、技能脚本预采集与纯脚本模式、前置任务上下文串联、以及外部事件两级过滤触发。

同时，在无人值守安全模型上，用户确认采用 **方案 A（极简全自动模式）**：不做沉重的挂起等待审批、审批超时对账和历史审批提升长期授权弹窗，而是通过任务级简洁执行权限（`read_only` / `auto_write`）结合平台已有安全底座（智能体工具白名单、提示词注入扫描、`CRITICAL`/`HIGH` 参数守卫与 `destructive` 硬保护）实现真正免打扰的全自动执行。

## 2. 变更范围

本提案包含三个连续实施的阶段，共属同一变更：

- **阶段 1：核心调度引擎、运行账本与双会话闭环**
  - 规则引擎扩展：`interval`（默认最下限可配置，默认 5 分钟）、`daily`、`weekly`（支持多选星期）、`once`（一次性定时）、标准 5 字段 Vixie `cron`（含频率下限校验与夏令时 DST 防重）；
  - 数据模型升级：`sessions` 新增 `kind`（`chat` / `automation`）隔离普通会话列表；`cron_jobs` 扩展配置与乐观锁 `version`；新增 `cron_job_runs` 独立运行日志账本；
  - 执行与护栏：`per_run`（含 `carry_last_result`）与 `persistent` 双会话模式；提示词纯文本变量替换（`{{now}}`、`{{last_run_at}}`、`{{last_success_at}}`、`{{run_id}}`、`{{automation_name}}`）；`misfire_policy`、`overlap_policy`、`max_duration_minutes`、`max_runs`、`end_at`、连续失败自动熔断及终态错误即停；
  - 极简执行权限：`access_level` 支持 `read_only` 与 `auto_write`（运行时自动放行非高危写操作，`CRITICAL`/`HIGH` 守卫与 `destructive` 依然拦截，`ask_user`/`schedule_manage` 保持禁用）。
- **阶段 2：站内通知中心、活跃时段与多渠道主动投递**
  - 新增通用站内通知表 `notifications` 与 `/api/v1/tenants/{tenant_id}/notifications` API，打通顶栏通知铃铛与跳转运行详情；
  - 新增 `automation_deliveries` 外部投递账本，执行状态与投递状态解耦；
  - 支持 `active_hours`（活跃/免打扰时段，支持 `skip_run` 或 `defer_notify`）；
  - 支持 IM 主动推送（`wecom_app`、飞书 `feishu`/`lark`、钉钉 `dingtalk` 等支持主动发送的连接器）与出站 Webhook（强制经 `nexus_core.egress` SSRF 防护与加密签名密钥），以及独立失败告警目标（`failure_destination`）。
- **阶段 3：高阶业务自动化**
  - 自然语言停止条件 `stop_condition` + 专用自停工具 `schedule_stop_current`；
  - 技能脚本预采集（`script_then_agent`，支持空输出跳过模型）与纯脚本模式（`script_only`，仅运行已授权技能脚本并归档输出）；
  - 任务串联 `context_from_job_id`（同空间同所有者、防环校验，注入上游最近成功摘要）；
  - 外部事件触发两级过滤框架（`automation_event_rules` + `automation_event_inbox`：支持入站 HMAC Webhook、知识库同步、领域事件，第一级程序规则预筛/去重/冷却，第二级触发智能体研判）。
- **工具与前端同步**
  - 升级对话工具 `schedule_list` / `schedule_manage` 及新增 `schedule_stop_current`；
  - 清理前端 `/platform/automations` 中的「待实现」标签和通知/授权空桩（移除挂起审批与长期授权 UI，接入真实全自动权限、通知中心、主动投递与阶段 3 高阶配置）。
- **阶段 4：体验精简、自动化只读会话与五大 IM 渠道附件投递**
  - **精简前端配置与移除技能脚本预采集入口**：将自动化编辑器从 5 个分页收敛为 3 个清晰分组（任务内容、通知与推送、高级设置），在配置界面去掉技能脚本预采集/纯脚本配置项（统一在提示词中自然语言描述要使用的技能），高频核心字段置于首屏，低频护栏与策略收敛至高级设置；
  - **自动化会话只读保护与智能体准确回显**：对话历史接口 `GET /sessions/{session_id}/messages` 直接返回会话元信息（`id`、`agent_id`、`title`、`kind`、`status`），修复自动化会话打开时底部未定位到智能体的问题；前端 `NexusChatPage` 对 `kind='automation'` 展示只读查看模式（显示所属智能体与来源自动任务跳转入口，禁用输入、分叉与回滚），后端 `RunSubmissionService` 同步拦截普通交互接口向自动化会话提交新 Run；
  - **已配置 IM 渠道选择器与五大渠道附件推送**：前端「通知与推送」接入 `/me/channels` 选择已配置的可用 IM 渠道，并支持勾选「同步发送本次运行生成的附件」；后端 `PROACTIVE_IM_KINDS` 补齐 `wechat`、`qq`，为企业微信应用（`wecom_app`）、QQ（`qq`）、微信（`wechat` iLink）、飞书（`feishu`/`lark`）、钉钉（`dingtalk`）五大渠道实现出站媒体/文件上传与附件发送能力。

## 3. 非目标

- 不实现挂起等待审批、审批超时对账及“历史审批提升为长期授权”流程（用户明确选择方案 A 极简全自动模式）。
- 不引入进程内 `APScheduler` 调度器或依赖 Redis 持久化调度状态；继续统一使用 SQLite / PostgreSQL 数据库驱动 CAS。
- 不允许在自动任务中直接填写任意裸 shell 命令作为预采集脚本；脚本必须来自已发布、已授权的技能目录并经沙箱执行。
- 不将系统级后台维护任务（记忆自动归纳、知识库索引、企微通讯录同步、数据留存等）混入用户自动任务列表。
