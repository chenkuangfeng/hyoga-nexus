# API 设计

入口 `main.py` 装配平台、智能体编辑器与模型设置等 router，身份和数据库通过依赖注入取得。

模型设置前缀：`/api/v1/tenants/{tenant_id}/model-settings`。

| 路径 | 方法 | 用途 |
| --- | --- | --- |
| 空路径 | GET | 查询有权供应商、模型、默认与空间管理能力 |
| `/providers` | POST | 创建供应商与加密 Key |
| `/providers/{id}` | PUT / DELETE | 修改/轮换或停用 |
| `/providers/{id}/models` | POST | 添加模型 |
| `/providers/{id}/models/{profile_id}` | PUT / DELETE | 原地更新模型配置或停用 |
| `/default` | PUT | 设置/清除 personal 或 tenant 默认 |
| `/agents` | POST | 显式模型或默认模型创建 Native 智能体（立即启用） |
| `/providers/{id}/models/{profile_id}/test` | POST | 测试已保存的配置 |
| `/test` | POST | 测试未保存的模型配置 |

管理端 `POST /api/v1/tenants/{tenant_id}/admin/model-settings/models` 接收模型字段与嵌套的 `provider` 接入配置。在一个事务内创建企业共享服务商、加密凭据及模型档案，成功响应返回档案 ID。

管理端 `POST /api/v1/tenants/{tenant_id}/admin/model-settings/providers/{id}/models/{profile_id}/copy` 复制当前企业共享模型并返回新档案 ID。模型创建、编辑及目录响应使用 `name` 表示上游模型 ID，`display_name` 表示展示名。

管理端 `PUT /api/v1/tenants/{tenant_id}/admin/model-settings/providers/{id}/models/{profile_id}/configuration` 提交模型字段和 `provider` 接入配置，原地更新当前模型档案。修改地址要求新 Key。同一路径的 `DELETE` 检查当前引用，返回 `model_in_use` 和分类计数，未被引用的模型从目录移除。

管理端对同一模型的 `POST .../debug` 使用当前保存的模型配置运行对话、向量化或重排请求，与连接测试共享限流和出站策略。响应返回对话文本、向量维度和样例或重排分数。同一模型的 `POST .../debug-media` 接收 10 MiB 以内的图像或音频样例并返回描述或转写。审计仅记录元数据。

Key 字段使用 SecretStr，仅写入加密服务；请求校验不回传原始输入。测试间隔每供应商至少 10 秒（事务锁），总超时 15 秒，无自动重试。对话测试限制输出 32 Token，向量化测试发送一条文本，重排测试发送单条候选。测试返回状态和安全文案；视觉和语音返回不支持。网络策略由 Runtime 共用 transport 执行。

向量化连接测试对请求拒绝返回 `model_request_rejected`，提示确认配置支持 `/embeddings` 并使用服务商的向量模型 ID。认证失败、限流和超时使用对应的稳定错误码。

数据库依赖与就绪检查通过 platform 数据库工厂读取工作目录 `configs/nexus.toml`，不加载 `.env`；非法或缺失配置保持既有 503 语义，健康检查不依赖数据库。配置解析错误不包含秘密。

智能体编辑器（`http/agent_editor.py`，前缀 `/api/v1/tenants/{tenant_id}`）：

| 路径 | 方法 | 用途 |
| --- | --- | --- |
| `/agent-tools` | GET | 内置工具目录（分组、风险等级、只读、需审批、空间是否启用）、调用者的默认工具与是否可启用工具；成员可读，非成员 404 |
| `/agents/{agent_id}` | DELETE | 归档智能体（需 `agents:write` 与该智能体的 `manage`），审计 `agent.archived`；已归档智能体不出现在列表，新建会话与提交 Run 返回 409，已有会话消息仍可读取 |
| `/agents/{agent_id}/copy` | POST | 把智能体配置复制为新的活跃智能体，不复制共享，绑定与模型按调用者重新授权 |

智能体配置的 `budgets.generation` 只接受 `temperature`（0–2）与 `reasoning_effort`（`off/auto/minimal/low/medium/high/xhigh/max`），其他键或越界值返回 422。Native 运行准备阶段与故障转移模型以智能体值覆盖模型档案的同名选项（`auto` 沿用模型档案，`off` 不发送思考参数）；上下文压缩使用的摘要模型不受影响。

## 企业成员状态管理

管理端列表 `GET /api/v1/tenants/{tenant_id}/admin/members` 返回 active 与 suspended 成员；状态写入 `PATCH /api/v1/tenants/{tenant_id}/admin/members/{member_id}/status` 接收 `{ "status": "active" | "suspended" }`，返回 `MemberView`（含 `suspended_at`）。两者都要求 `members:manage`。停用与恢复会保留角色、部门和历史；真实状态变化生成 `tenant.member_status_changed` 审计。永久移除仍使用 DELETE 并写为 revoked。

## 实时事件

- SSE 路径：鉴权后立即 `db.close()`，之后的重放与状态检查各开短会话（`stream_run_events` 的 `page`、`status` 回调）；通道由 `get_run_channels` 提供（进程内已安装的非 database 通道优先，否则按应用的会话工厂构建 database 通道）。
- 临时事件以 `ephemeral: true` 下发，`sequence` 为其前最后一个持久事件的序号，没有 SSE `id`；`stream.resync` 通知客户端丢弃未入库文本。
- 嵌入模式在 lifespan 内创建引擎与会话工厂、安装通道并启动 `EmbeddedWorkers`，关闭时先停线程再重置通道。

## 企业组织来源

组织树与节点返回 sync_managed，source=wecom 或具有 external_id 的节点由通用更新/删除接口返回 409。归属列表和 PUT 回执增加 source（manual/wecom/mixed）；DELETE 只撤销手工贡献，mixed 保留企微关系，pure wecom 返回 409。权限维持 org:manage。现有 `/admin/wecom` 及 `/admin/wecom/sync` 提供同步状态和立即同步，不增加同步计划配置。

## 企业编码只读展示

TenantView 与 tenant_view 映射现有 tenants.code（string/null），用于当前企业、管理详情、列表和创建/更新回执。原有成员读取及管理写入授权保持一致；TenantUpdate 不提供编码修改字段，无数据库迁移。

知识库 HTTP 创建入口按应用职责隔离：普通入口完成身份与成员校验后抛出 Forbidden，不调用建库服务；管理入口固定 enterprise 归属并执行现有企业知识库管理权限检查。领域建库服务保留历史个人库与内部装配兼容性，客户端不能通过普通入口创建个人库。文档上传、分块、FAQ、Wiki 等接口继续按资源维护权限逐请求授权。

## 知识库文档目录

`GET /knowledge/bases/{kb_id}/folders` 返回目录树和文档计数，`POST` 接收 `{path}` 并创建持久目录，`PUT` 重命名目录和下级路径。文档上传 `POST /knowledge/bases/{kb_id}/documents` 接受 multipart `folder_path`。旧客户端也可在 `filename` 传递相对目录和文件名。企业管理路径在租户 ID 后增加 `/admin`，使用相同的文档维护授权。

## 会话删除响应

`DELETE /api/v1/tenants/{tenant_id}/sessions/{session_id}?force=true` 请求停止任务并删除会话及产物。完成为 204，处理中为 `202 {"status":"deleting"}`；所有者权限与默认非 force 行为保持不变。生命周期和清理范围见 [平台说明](../../../packages/platform/docs/session-deletion.md)。

IM 渠道接口新增 `personal_binding` 与受约束的 `config` 输入，普通成员以使用权限创建本人连接；`claim-code` 仅所有者可调用。飞书公开回调独立校验加密签名、时间窗口与应用身份；微信轮询拒绝已被替换的二维码结果。接口与数据边界见 [IM 渠道说明](../../../packages/platform/docs/im-channels.md)。

## 全局运行配置 API

`http/runtime_settings.py` 提供平台级 `GET/PUT /api/v1/platform/runtime-settings`，依赖当前 Principal，不接受客户端提供企业或管理员身份。输入为 `defaults: {budgets, behavior}`、`hard_limits` 与 `expected_version`；响应包含版本、完整默认值、硬上限及数字字段元数据。领域校验、权限、事务和审计均由 `nexus_platform.runs.global_settings` 管理；非平台管理员返回 403，版本冲突返回 409，参数不合法返回现有参数错误响应。

RunView 追加 `error_details`（受控原因及计数）；终态事件携带同一详情和平台生成的可读 `error_message`。稳定错误码保持兼容，原始供应商错误体不通过接口返回。部署时运行新的 Alembic 迁移升级 `runs.error_details`，已有记录默认 `{}`。

POST /api/v1/tenants/{tenant_id}/admin/model-settings/discover-models 提供企业草稿模型发现，需要 models:manage。输入 base_url、protocol 和可选 api_key/provider_id；只允许本企业共享 Provider，未替换 Key 时地址必须与已存值一致。授权、解密和审计在短事务内完成，网络查询在事务外执行。返回 ok、models（模型 ID 数组）、truncated，失败附稳定 code/message，不返回供应商原始内容，不保存草稿或创建模型。


空间运行配置使用 `GET/PUT /api/v1/tenants/{tenant_id}/runtime-settings`，独立于平台专属路由。逐请求验证当前空间 owner/admin；PUT 仅接受 `overrides: {budgets, behavior}` 与严格整数 `expected_version`，拒绝 `hard_limits` 等额外字段。GET 返回空间版本、全局版本、完整默认、继承默认、部分覆写、只读上限与字段 schema。角色不足返回 403，外空间按现有成员规则拒绝，版本冲突 409，非法结构/数值使用现有参数错误响应。


### 对话显示偏好接口

`PUT /api/v1/auth/me/preferences` 接受可选 `chat_display` 对象，字段为 `mode: new|all|verbose|off`、`friendly_tool_labels: boolean`、`auto_collapse: boolean`。对象允许局部更新，未知字段拒绝，布尔值严格校验；null 清除该块。返回 `success/data/preferences`，身份与 CSRF 沿用现有偏好接口。更新只影响当前账号的展示，不授予工具或数据访问权限。

### 运行轨迹和上下文来源

轨迹响应的 `context_sources` 是当前 Run 的来源分类计数。执行主体有权读取来源时返回固定分类，缺少记录可为空对象，来源不可见时返回 null。撤权后请求和响应快照为空对象，计量、状态和时间保留。事件分页和 SSE 重放在隐藏 memory.used 或 context.assembled 的载荷时仍保留原事件序号，客户端可沿原游标继续读取。

技能目录 `GET /tenants/{tenant_id}/skills` 的 `codex_unsupported_capability` 返回当前版本声明中首个 Codex 未验证或不支持的能力名，缺省为 `null`。该字段仅反映能力声明，执行方式和工具依赖仍需分别校验。

### 运行时默认选择

个人和企业 `agent-tools` 共用目录。保留 `default_tools`，新增 `runtime_defaults.native` 与 `runtime_defaults.codex` 的工具和技能名数组。`codex` 提供当前空间的 `authoring_tools`、`instruction_mode`、`strict_isolation` 与 `mcp_configured`。这些字段描述部署配置，Worker 在执行时核实 CLI。配置异常时不开放动态写入。
