# 设计

本文件写 E0–E4 的设计（含前端工程结构、企微多应用与 IM 渠道）、两个应用的功能清单与部署级配置的去向，以及 E5–E7 的要点。各阶段开始前补齐接口与表结构，并经用户确认。

## 1. 租户模型

```text
部署（共享数据库、共享表，按 tenant_id 隔离）
  ├─ 企业 A（tenants.kind = 'enterprise'）
  │    ├─ enterprise_policies
  │    ├─ 企微：tenant_wecom_corps（一个 corp_id）→ tenant_wecom_apps（多个自建应用：workspace / admin / agent）
  │    ├─ 组织树（org_units / user_org_units，source = manual | wecom）
  │    ├─ 成员（tenant_memberships，source 增加 wecom）与角色（含 security_admin、auditor）
  │    ├─ 企业资源：ownership = enterprise 的智能体、知识库（企业管理员维护；知识库可指定知识库管理员）
  │    ├─ 个人资源：ownership = personal 的智能体、知识库（创建者维护）
  │    ├─ 每个成员的会话、记忆、产物（本人隔离）
  │    └─ IM 渠道（每个绑定一个智能体）
  ├─ 企业 B（只有一个成员，与企业 A 没有任何区别）
  └─ 共享空间（跨企业协作，受各企业的 external_sharing 约束）
```

- **多租户方式**：共享库、共享表，用行级的 `tenant_id` 隔离，复合外键保证引用不跨企业。PostgreSQL RLS 暂不启用，见第 9 节。
- **只收紧**：平台守卫 ⊇ 企业策略 ⊇ 空间角色与资源授权。
- **执行时复核**：归属、维护权、策略、组织关系、成员状态在每次请求和每次工具调用时重新查询，不进入 Run 快照。

## 2. E0 资源归属与维护权

### 2.1 数据

- `agents.ownership`、`knowledge_bases.ownership`：`personal` 或 `enterprise`，非空。迁移时现有数据一律设为 `enterprise`。
- 新表 `knowledge_base_maintainers(tenant_id, kb_id, user_id, granted_by, granted_at)`，主键 `(kb_id, user_id)`，复合外键保证 kb 与成员同属一个企业。只对 `ownership = 'enterprise'` 的库有效。
- `authz/catalog.py` 新增 API 权限 `enterprise_agents:manage`、`enterprise_kbs:manage`，owner、admin 默认持有，可以授予自定义角色。

### 2.2 判断函数

`agents/access.py`：

```python
def can_maintain_agent(db, agent, user_id) -> bool:
    """personal：调用者是创建者；enterprise：调用者持有 enterprise_agents:manage（含 owner、admin）。"""

def can_use_agent(db, agent, user_id) -> bool:
    """可以维护，或者经分配、共享获得使用权（角色；E5 起含部门、成员；共享空间）。"""
```

`knowledge/access.py`：

```python
def can_manage_kb(db, kb, user_id) -> bool:
    """设置、可见范围、删除、共享、维护人员。personal：创建者；enterprise：enterprise_kbs:manage。"""

def can_maintain_kb_content(db, kb, user_id) -> bool:
    """文档、分块、问答。can_manage_kb，或者（enterprise 且）在 knowledge_base_maintainers 中。"""
```

- 企业 owner、admin 对个人资源只有治理操作：查看、停用、删除、转为企业资源（已确认），不能编辑内容。
- 智能体级授权（`tenant_agent_grants`）只保留 `view`、`run`。迁移把现有的 `edit`、`publish`、`manage` 降为 `run`，`AGENT_PERMISSIONS` 与 `AGENT_IMPLIED` 同步收窄；编辑、发布、管理一律走 `can_maintain_agent`。
- 绑定检查（智能体草稿保存与发布时）：
  - 企业智能体只能绑定企业知识库；
  - 个人智能体可以绑定自己的个人知识库，以及 `visibility = 'tenant'` 的企业知识库；
  - 绑定的知识库可见范围必须覆盖智能体的使用范围，否则返回 422 `binding_scope_narrower`。
- 创建入口：工作台的创建接口固定写入 `personal`（受企业策略 `self_build_agents` 约束）；管理后台的创建接口固定写入 `enterprise`（需要 `enterprise_*:manage`）。归属不由请求参数决定。
- 审计：维护操作的 detail 记录 `ownership` 与判断依据（`creator`、`enterprise_admin`、`kb_maintainer`）。

## 3. E1 租户与个人区

### 3.1 注册即创建企业，删除个人空间

- 迁移：删除 `kind = 'personal'` 的租户及其全部数据（开发库，不回填）；`ck_tenants_kind` 只允许 `enterprise` 与 `system`。
- `auth/accounts.py` `register`：去掉 `space_kind`，一律创建企业；企业名称缺省为“{显示名}的企业”，编码缺省为随机生成且全局唯一。
- 删除个人空间相关的分支（`tenants/service.py`、`models/provider_settings.py`、`http/auth.py`、`http/model_settings.py`）与测试。
- 登录默认进入 `last_active_tenant_id`，没有时进入最早加入的企业；不属于任何企业的账号进入“创建或加入企业”页。

### 3.2 知识库可见范围

- `knowledge_bases.visibility`：`private` 或 `tenant`，非空；迁移时现有知识库设为 `tenant`；新建个人知识库默认 `private`，新建企业知识库默认 `tenant`。
- `can_read`：`tenant` 对全体成员放行；`private` 只对 `can_maintain_kb_content` 成立的人与企业 owner、admin 放行。只有 `tenant` 的库才能共享到共享空间。
- 从 `tenant` 改为 `private` 时，如有其他人可用的智能体绑定了这个库，拒绝修改（409 `kb_in_use`）并列出这些智能体。

### 3.3 企业策略

`enterprise_policies(tenant_id PK, self_build_agents, self_build_org_unit_ids JSON, personal_models, external_sharing, personal_wecom_channels, personal_external_channels, retention_days, updated_by, updated_at)`；企业创建时写入默认行。读取对所有成员开放，修改需要 `policy:manage`。检查点：创建个人智能体（`self_build_agents`，企业 owner、admin 不受限）；模型选择、发布与 Run 准备（`personal_models`）；共享到共享空间（`external_sharing`）。

### 3.4 企业级管理角色

- `policy:manage`、`audit:read_content` 纳入 `GOVERNANCE_APIS`。
- `tenant_roles.builtin`；企业创建时写入 `security_admin`（`policy:manage`、`tools:manage`、`audit:read`）与 `auditor`（`audit:read`），已有企业由迁移补齐；内置角色不能删除、不能改名。
- 只有 `audit:read_content` 能看到对话正文与工具参数，每次查看写入审计。

### 3.5 删除跨企业接口

删除 `http/platform.py` 中的 `/admin/tenants`、`/admin/summary`、`/admin/agents`、`/admin/sessions`，以及 `list_all_tenants`、`platform_summary`、`list_all_agents_for_platform_admin`、`list_sessions_for_platform_admin` 与测试。

### 3.6 PostgreSQL 门禁

路线图 2.9 的全部项目，加上本提案新增的列与表，在 PostgreSQL 上完成迁移往返和并发测试后，E1 才算验收。

## 4. E2 前端工程结构

### 4.1 目录

```text
apps/web/                         pnpm workspace 根（不是应用）
├── package.json                  workspace 脚本与共用开发依赖，private
├── pnpm-workspace.yaml           packages: [core, workspace, admin]；catalog 统一依赖版本
├── pnpm-lock.yaml                唯一锁文件
├── tsconfig.base.json            共用编译选项
├── README.md、docs/              父模块文档（汇总三个项目）
├── core/                         @nexus-web/core：共用部分，源码包，不构建、不部署
│   └── src/
│       ├── api/                  axios 实例、令牌与 X-Tenant-ID、错误归一；各领域接口函数与类型
│       ├── stores/               auth（当前用户、entries）、tenant（当前企业与切换）、ui 偏好
│       ├── composables/          权限判断、分页、上传、SSE、主题等 hooks
│       ├── components/           两个应用都用到的组件（登录表单、扫码登录、企业切换器、布局骨架、空状态、错误页、
│       │                         文档预览、Markdown 渲染、智能体编辑器、知识库编辑器、IM 渠道面板……）
│       ├── directives/、utils/、types/
│       ├── i18n/                 createAppI18n() 与公共文案；应用文案由各应用合并
│       └── styles/               设计令牌、TDesign 主题、全局样式
├── workspace/                    @nexus-web/workspace：员工工作台（Vite 应用）
│   ├── index.html                工作台入口（含单智能体模式路由 /agents/:agentId/chat）
│   ├── embed.html                对外嵌入页入口（第二个 Vite 入口）
│   └── src/
└── enterprise/                   @nexus-web/enterprise：企业管理应用（Vite 应用，base 为 /enterprise/）
    ├── index.html
    └── src/
```

智能体编辑器与知识库编辑器放在 `core`：工作台用它编辑个人资源，管理后台用它编辑企业资源；组件按接口返回的 `can_maintain`、`ownership` 决定哪些控件可用，不在组件内推断权限。

### 4.2 依赖规则

- `core` 不得导入 `workspace` 或 `enterprise`；两个应用互不导入。由 `apps/web/scripts/check-boundaries.test.ts` 扫描 import 路径。
- 只有两个应用都用到的代码，或者属于平台基础能力（请求层、认证、企业切换、权限、主题、i18n）的代码，才放进 `core`。
- 接口函数与类型统一放在 `core/src/api`。
- 依赖版本用 `catalog:` 统一；`core` 以 peerDependencies 声明 Vue、TDesign、pinia、vue-router、vue-i18n，避免出现两份实例。
- `core` 以源码形式被引用（`"@nexus-web/core": "workspace:*"`），由各应用的 Vite 编译，并排除在依赖预构建之外。

### 4.3 两个应用

| | 员工工作台 `workspace` | 企业管理应用 `enterprise` |
|---|---|---|
| 面向 | 企业全体员工 | 当前企业空间的 owner 和管理员 |
| 形态 | 桌面与手机 | 只做桌面 |
| 部署路径 | `/`；单智能体模式 `/agents/:agentId/chat`；嵌入页 `/embed/:channelId` | `/enterprise/` |
| 企微应用用途 | `workspace`、`agent` | `admin` |
| 进入条件 | `entries.workspace`；单智能体模式另需该智能体的使用权 | `entries.enterprise`；不满足时显示无权限页 |

- **单智能体模式**：只显示该智能体的对话（会话列表、对话区、产物），没有其他导航，适合企微里“一个智能体一个应用”的场景。
- 登录页（邮箱密码、企微扫码）与改密页来自 `core`。默认同域名部署，两个应用共用登录状态。
- `/auth/me` 增加 `entries`：`workspace`（当前企业的有效成员）、`enterprise`（当前企业空间 owner 或管理员）。路由守卫只读取 `entries`。
- 管理类接口统一加前缀 `/api/v1/tenants/{id}/admin/...`，旧路径保留一个版本周期；权限判断在每个接口内。

### 4.4 命令、构建与部署

| 命令（在 `apps/web/` 执行） | 作用 |
|---|---|
| `pnpm install --frozen-lockfile` | 安装三个项目的依赖 |
| `pnpm dev:workspace` | 工作台开发服务（5173，`/api` 代理到 API） |
| `pnpm dev:enterprise` | 企业管理开发服务（5174，base `/enterprise/`） |
| `pnpm build` | 分别产出 `workspace/dist` 与 `enterprise/dist` |
| `pnpm type-check`、`pnpm test`、`pnpm test:browser` | 类型检查、单元测试与边界检查、两个应用的浏览器测试 |

部署：反向代理把 `/enterprise/` 指向 `enterprise/dist`，`/embed/` 指向 `workspace/dist/embed.html`，`/wecom/` 与 `/api` 指向 API 服务，其余指向 `workspace/dist`。

### 4.5 删除清单

| 删除项 | 位置（现 `apps/web/src`） |
|---|---|
| 平台管理 | `views/system/`、`/platform-admin` 路由与 `requiresSystemAdmin` 守卫、设置中的 `system-global`、`model-catalog`、`runtime-queues`、`platform-api-keys`、`system-audit-log` |
| 助手 | `components/assistant/`、`views/settings/AssistantSettings.vue`、主布局中的助手启动器 |
| Ollama、WeKnora Cloud | `views/settings/OllamaSettings.vue`、`WeKnoraCloudSettings.vue` 与设置项 |
| CLI、Chrome 插件、Claw 技能 | `views/integrations/CliIntegrationLanding.vue`、`ChromeExtensionLanding.vue`、`ClawSkillLanding.vue`、`config/integrations.ts` 中的对应项 |
| WeKnora API Key | `views/integrations/ApiIntegrationSettings.vue` 与集成页的 `api` 项 |
| 集成页 | 整个“集成”页取消：`im` 改为智能体的“渠道”页（保留并改造 `components/IMChannelPanel.vue`），`embed` 并入同一“渠道”页，`mcpserver` 移入工作台个人设置 |
| 本地浏览器连接 | 工具箱 `browserconnection` 项、`BrowserConnectionSettings.vue` |
| 桌面壳 | `src/wailsjs/`、`/auth/auto-setup` 调用 |
| 个人空间 | 注册页的空间类型选择、空间选择页的“创建个人空间” |
| 连带内容 | 以上功能独占的依赖（逐个确认无其他引用后移除）、各语言包中的文案键与测试 |

## 5. 功能清单

状态列：**已有** = 后端与页面都已接通；**E0–E7** = 本提案对应阶段新增或改造；**待实现** = 页面已存在，后端未接通，不在本提案范围。

### 5.1 员工工作台

导航分为“对话”“我的”“企业分配”“个人设置”四组。

| 模块 | 功能 | 状态 |
|---|---|---|
| 登录与企业 | 邮箱密码登录、首次改密；切换企业；接受邀请、凭邀请链接加入、按企业编码申请加入；新建企业 | 已有，E1 去掉个人空间 |
| | 企微内免登（`workspace`、`agent` 用途应用）、企微扫码登录、首次进入自动开户 | E3 |
| 对话 | 流式回复、思考摘要、引用与证据、附件、工具调用过程、本人确认与“本会话允许”、取消与追问、会话分叉、会话管理、本次生成的文件、运行停滞提示、解除阻塞 | 已有 |
| 单智能体模式 | 企微 `agent` 用途应用打开后直接进入该智能体的对话，只显示会话列表、对话区与产物 | E2、E3 |
| 我的智能体（个人） | 创建、编辑、试运行、发布、停用、删除；共享给角色或共享空间（对方只能使用） | 已有，E0 改为只有创建者可维护，E1 受企业策略约束 |
| | 渠道：企微智能机器人（按策略提交审核）、微信扫码绑定、QQ 扫码绑定；查看渠道状态与审核结果 | E4 |
| | 共享给部门、成员 | E5 |
| 我的知识库（个人） | 创建、可见范围（私有 / 全企业）、文档上传与解析、分块与问答编辑、检索测试、Wiki | 已有，E0、E1 改造 |
| 我维护的企业知识库 | 被指定为知识库管理员的企业知识库：维护文档、分块与问答（不能改设置、可见范围、删除） | E0 |
| 企业分配 | 企业分配给我的智能体（只能使用）；全企业可见的知识库与共享空间共享来的知识库（只读检索）；知识搜索；我所在的共享空间 | 已有，E0 改为只读 |
| 我的技能、记忆、产物、自动化 | 安装与提交技能；记忆草稿审核与编辑；产物预览、下载、删除；定时任务 | 已有 |
| 个人设置 | 个人资料、修改密码、企微绑定、语言与主题、技能环境变量、个人 MCP endpoint 令牌 | 已有 |
| | 个人模型与 Key（仅在 `personal_models` 开启时显示） | 已有，E1 受策略约束 |
| | 我的用量（只读） | E6 |

### 5.2 企业管理后台

按所需权限显示菜单。

| 模块 | 功能 | 所需权限 | 状态 |
|---|---|---|---|
| 企业信息 | 名称、编码、描述；删除企业 | owner | 已有 |
| 成员 | 列表、按邮箱添加或邀请、邀请链接、加入申请审批、改角色、移除 | `members:manage` | 已有 |
| 部门架构 | 子公司与部门的维护、成员的部门归属 | `org:manage` | 已有 |
| | 企微同步的部门（只读）与同步状态 | `org:manage` | E3 |
| 角色与权限 | 自定义角色（菜单与 API 权限）、按部门批量分配 | `roles:manage` | 已有 |
| | 内置角色 `security_admin`、`auditor`；新权限 `enterprise_agents:manage`、`enterprise_kbs:manage` | `roles:manage` | E0、E1 |
| 企业策略 | 自建范围、个人模型、外部共享、个人企微机器人（审核 / 开放 / 禁止）、个人微信与 QQ 渠道、留存天数 | `policy:manage` | E1（渠道两项 E4 生效） |
| 企业微信 | 企业绑定（corp_id、通讯录密钥、回调参数）；自建应用列表（用途、agentid、密钥、绑定的智能体、主页地址一键复制、是否用于扫码登录）；通讯录同步 | `org:manage` | E3 |
| 企业智能体 | 创建、编辑、试运行、发布、停用、删除；分配给角色（E5 起含部门、成员）；企微渠道配置 | `enterprise_agents:manage` | E0（复用现有编辑器），E4（渠道） |
| 渠道审核与总览 | 个人企微机器人的待审核列表（通过、驳回）；全企业渠道总览（类型、所属智能体、创建者、状态），可停用任一渠道 | `enterprise_agents:manage` | E4 |
| 企业知识库 | 创建、设置、可见范围、删除、共享到共享空间；指定知识库管理员；维护内容 | `enterprise_kbs:manage` | E0 |
| 个人资源治理 | 全企业的个人智能体与个人知识库清单；查看、停用、删除、转为企业资源 | owner、admin | E0 |
| 模型 | 企业模型供应商与 Key、连接测试、各类型默认模型 | `models:manage` | 已有 |
| 工具与技能 | 内置工具与技能启停、工具风险等级；技能导入与审核；MCP 服务（登记、发现、启用、风险策略、OAuth）；联网搜索、对话历史、企业级记忆开关 | `tools:manage` | 已有 |
| 存储与检索 | 向量库、原文件存储后端、解析引擎、连接测试 | owner、admin | 已有（从设置页移入），E2 补网络出口策略 |
| 共享空间 | 创建与管理、邀请其他企业、成员企业级别 | owner、admin | 已有，E1 受 `external_sharing` 约束 |
| 运行状况 | 结果未知的会话列表与解除 | owner、admin | 已有（接口），E2 补页面 |
| 用量与配额 | 按部门、成员、智能体、模型的用量；三级月度上限 | `models:manage` | E6 |
| 审计 | 查询；查看正文（另需权限并留痕）；导出 | `audit:read`、`audit:read_content` | 已有（查询），E1、E7 |

### 管理界面布局与内容样式

管理端采用与 workspace 一致的主框架、可折叠图标侧栏与左下角账户菜单，具体见 E2.5.10；不提供返回工作台或关闭入口。内容页面继续复用 core 的设置标题、标准设置行、列表工具按钮、表格框和主题，不产生应用间导入。权限、API、表单提交和确认规则保持不变。

### E2.5.8 企微组织同步归属与只读保护（2026-11-15 已确认）

**来源规则**：组织节点视为同步管理，当且仅当 `source = wecom` 或 `external_id IS NOT NULL`。后者覆盖手工根映射企微顶级部门的混合情形。树与节点 DTO 增加只读布尔值 `sync_managed`，避免客户端自行从 `source` 猜测；`source` 保留节点的创建来源。服务端 `update_unit` 对同步管理节点拒绝名称、父级和状态修改；`delete_unit` 拒绝删除。手工节点可继续改名、移动、启停和删除；同步节点下允许新增手工子节点，父节点需启用。所有拒绝在任何写入前发生。

**成员归属来源**：`user_org_units` 增加受约束 `source`：`manual`、`wecom`、`mixed`。迁移按 `wecom_members.department_ids` 与有外部 ID 的节点匹配，能精确确认的现有关联标为 `wecom`；其余保守标为 `manual`，防止迁移静默删除管理人员工归属。同步与人工来源同时存在时为 `mixed`。企微对账只移除 `wecom` 贡献（mixed 降为 manual），只新增/恢复 wecom 贡献（manual 升为 mixed），不覆盖手工主部门；手工删除 mixed 关联只去掉 manual 贡献（降为 wecom），纯 wecom 关联由 API 返回冲突。手工分配同一企微归属时升为 mixed；成员详情 DTO 返回来源，管理端显示来源并只允许撤销手工贡献。`is_primary` 仍是单一成员属性，写入任何主部门变更前保持现有唯一性约束，来源删除若留下另一来源则保留主部门标记。

**管理接口与同步状态**：所有成员归属写端点及节点 CRUD 在服务层复核来源，不能依赖 UI 禁用。复用现有 `GET /api/v1/tenants/{id}/admin/wecom` 返回的 `sync_status`（never/requested/ok/failed）、`sync_error`、`synced_at` 及 `POST /admin/wecom/sync`；WeComPage 展示刷新后的队列/完成/失败状态，提供有限间隔轮询，切换企业、账号、权限和卸载后停止旧轮询。不新增调度开关、同步频率或企微可见范围设置；当前 24 小时后台同步与同步应用可读范围维持原行为。权限仍为 `org:manage`，失败不伪报成功。

**同步原子性与审计**：一次目录落库对节点和成员归属保持同一事务。组织 API 的手工变更沿用 `org_audit_records`；企微同步继续写 `wecom.directory_synced` 汇总审计，状态轮询不产生审计。配置或权限检查失败不得部分应用本轮同步。

### 部门组织界面的当前实现边界

管理端 `/enterprise/organization` 消费既有 `/org-units` 契约，不新增权限：树、节点及归属操作需要 `org:manage`，全企业成员候选另需 `members:manage`。节点 `sync_managed=true` 时结构只读，成员归属按独立来源维护，启用节点下可新增手工子部门；首次归属的主部门标记采用服务器刷新结果。根不可移动/删除，移动排除自身及子树，危险操作确认，切换选择或身份后旧响应与确认失效。

组织服务按 `sync_managed` 保护节点写入；成员归属区分 manual/wecom/mixed 来源，详见 E2.5.8。管理端按来源显示撤销操作，并通过现有企微设置页刷新同步状态。

### 5.3 对外嵌入页 `/embed/:channelId`

给企业外部访客使用，属于工作台项目的第二个入口，本质上是“绑定一个智能体的渠道”之一，在智能体的“渠道”页配置。前端页面已存在（WeKnora 副本），后端整体为**待实现**，另提案。清单：单个绑定的智能体、流式回复与引用、访客会话保存在浏览器本地、外观由渠道配置、只能绑定无需人工确认的工具、只能读全企业可见的知识库、域名白名单、限流、不写入员工记忆、访客会话属于企业并计入用量与审计。

### 5.4 部署级配置（取消平台管理界面后的去向）

| 原平台管理或设置页中的项 | 去向 | 理由 |
|---|---|---|
| 向量库、存储后端、解析引擎 | 企业管理后台 | 已按企业保存，只影响本企业 |
| 内置向量库与原文件目录（`[knowledge]`） | `configs/nexus.toml` | 宿主机路径 |
| 沙箱档位与隔离验收（`[sandbox]`、`--sandbox-check`） | 配置文件与命令行 | 宿主机安全 |
| 联网搜索后端与密钥（`[web]`） | 配置文件 | 全部署共用 |
| 模型网络出口、连接池、并发与限流 | 配置文件 | 共享资源 |
| 注册开关、认证与主密钥（`[auth]`、`[security]`） | 配置文件与环境变量 | 部署安全 |
| 平台管理员、内置技能导入、全局 unknown 解除 | 命令行（`set-platform-admin`、`import-builtin-skills`、`list-unknown` / `resolve-unknown`） | 已有 |
| 平台概览、跨企业清单 | 删除（3.5） | 平台运维不应看到企业数据 |
| 模型目录、任务队列、平台 API Key、系统审计、系统设置页面 | 删除 | 未接后端的 WeKnora 副本 |
| `[wecom]` | 删除，改为各企业在管理后台配置（第 6 节） | 每家企业自己的企微 |

外部向量库与存储后端的连接复用模型调用的目的地址策略：只允许公网 HTTPS、检查 DNS 解析结果并固定 IP、禁用重定向；私有地址只有列入 `[model_network]` 白名单时才允许。

## 6. E3 企业微信：企业、多应用与登录

### 6.1 数据

```text
tenant_wecom_corps(tenant_id PK, corp_id UNIQUE, contacts_secret_ciphertext, callback_token_ciphertext,
                   encoding_aes_key_ciphertext, sync_status, synced_at, updated_by, updated_at)
tenant_wecom_apps(id PK, tenant_id, wecom_agentid, secret_ciphertext, name,
                  purpose CHECK IN ('workspace','admin','agent'), nexus_agent_id NULL,
                  qr_login BOOL, status, created_by, created_at, updated_at)
  UNIQUE (tenant_id, wecom_agentid)
  UNIQUE (nexus_agent_id) WHERE purpose = 'agent'      -- 一个智能体最多一个应用
  CHECK  ((purpose = 'agent') = (nexus_agent_id IS NOT NULL))
  至多一行 qr_login = true（部分唯一索引）
```

- 字段名用 `wecom_agentid` 表示企微应用的 agentid，`nexus_agent_id` 表示 Nexus 智能体，避免混淆。
- 密钥用现有 Fernet 主密钥加密，不进事件与审计。`purpose = 'agent'` 的应用只能绑定本企业的智能体；该智能体被删除或停用时，应用状态改为 `disabled`。

### 6.2 企微内免登

1. 管理后台为每个应用生成主页地址 `https://<host>/wecom/apps/{app_id}/entry`，管理员把它填到企微应用的“应用主页”。
2. `GET /wecom/apps/{app_id}/entry`：生成一次性 `state`，跳转到企微网页授权（使用该应用的 `wecom_agentid`）。
3. 回调 `GET /wecom/apps/{app_id}/callback?code=&state=`：校验 `state`，用该应用的密钥换取 `userid`，按 `(wecom, corp_id, userid)` 找到账号；未绑定且已同步的成员自动开户（`contributor`）；签发会话，并把当前企业设为该应用所属的企业。
4. 按用途跳转：`workspace` → `/`；`admin` → `/enterprise/`（无企业管理入口时显示无权限页）；`agent` → `/agents/{nexus_agent_id}/chat`（无使用权时显示无权限页）。

企微可见范围只决定谁能看到应用，所有权限仍以 Nexus 的判断为准。

### 6.3 扫码登录

- 登录页的“企微扫码”先让用户输入企业编码（或从上次登录记住），找到该企业 `qr_login = true` 的应用，生成扫码登录地址；回调流程与 6.2 第 3 步相同，登录后进入工作台。
- 一个企业没有标记扫码应用时，默认使用第一个 `workspace` 应用；没有任何 `workspace` 应用时，登录页不显示企微扫码。

### 6.4 通讯录同步与离职

- 回调：每企业一个 URL `/api/v1/integrations/wecom/{tenant_id}/callback`，先验签解密，再分发到“通讯录变更”与“消息”（E4）。
- 同步顺序：部门 → 成员 → 主部门 → 停用差集；每天全量一次，加上回调增量。
- 离职：成员被删除或移出同步范围时，把 `tenant_memberships.status` 设为 `revoked` 并写入审计；资产不动。
- `WeComDirectory` 协议按企业、按应用构造实例（凭据来自上述两表），HTTP 实现放在 `connectors/wecom`，platform 只依赖协议。
- 实施前（E3.0）核对企微官方文档：自建应用网页授权与扫码登录的参数、通讯录读取所需的密钥与可读范围（通讯录同步密钥与应用密钥各自能读到哪些字段，是否只限应用可见范围）、成员姓名等敏感字段的获取条件、回调验签方式。结果记入本节；字段缺失时降级为“只用 userid，姓名由员工首次登录时补全”。
- 核对结果（2026-11-12，官方文档 90200、90208、90968）：`/cgi-bin/user/simplelist` 与 `/cgi-bin/department/list` 只返回调用应用可见范围内的数据，名称字段须管理员授权才返回；2022-08-15 起通讯录同步助手配置的新 IP 不能再调用这两个读取接口，因此同步改用自建应用自己的密钥；回调签名为 `sha1(sort(token, timestamp, nonce, msg_encrypt))`，`AESKey = base64(EncodingAESKey + "=")`、AES-256-CBC、IV 取密钥前 16 字节、PKCS#7 补齐到 32 字节，明文为 16 字节随机串、4 字节网络序长度、消息与 corpid。

## 7. E4 IM 渠道

参考实现：WeKnora `internal/im/`（`wecom/ws_adapter.go` 企微智能机器人长连接、`wechat/` iLink 扫码与长轮询、`qqbot/` QQ 官方机器人、`service.go` 与 `qaqueue.go` 的会话与排队、`channel_security.go`）；octop-gateway `channels/weixin/`、`channels/qq/`（含 `login_qr.py` 扫码绑定）、`manager.py`（按会话合批）、`constraints.py`（平台限制与限流）；deer-flow `app/channels/`（`wechat_qr_login.py`、`leadership.py` 连接归属）。实施前按 `AGENTS.md` 比较这些实现后选型。

### 7.1 数据

```text
agent_channels(id PK, tenant_id, agent_id, kind CHECK IN ('wecom_bot','wecom_app','wechat','qq'),
               owner_user_id,            -- 创建渠道的人；微信、QQ 渠道的唯一对话者
               config_ciphertext,        -- wecom_bot：bot id 与 secret；wechat：iLink token 与 bot 账号；
                                         -- qq：AppID 与 AppSecret；wecom_app：引用 tenant_wecom_apps.id
               bound_external_id NULL,   -- 微信、QQ：绑定者在该平台的用户 id（认领后写入）
               claim_code_hash NULL,     -- QQ：首次对话的绑定码（一次性、限时）
               status CHECK IN ('pending_review','active','rejected','disabled','expired'),
               reviewed_by NULL, reviewed_at NULL, review_note NULL,
               lease_owner NULL, lease_until NULL,   -- 长连接 / 长轮询的持有者
               created_at, updated_at)
channel_identities / channel_session_bindings：沿用架构 2.14 的 ChannelIdentity、ChannelSessionBinding，
  会话键为 (channel_id, 平台会话 id, user_id)
```

### 7.2 创建与状态

| 渠道 | 谁能创建 | 初始状态 |
|---|---|---|
| `wecom_bot`、`wecom_app`（企业智能体） | `enterprise_agents:manage` | `active` |
| `wecom_bot`（个人智能体） | 智能体创建者 | `personal_wecom_channels`：`review` → `pending_review`；`open` → `active`；`disabled` → 拒绝创建 |
| `wechat`、`qq`（个人智能体） | 智能体创建者 | `personal_external_channels = true` 时，扫码或认领完成后为 `active`；否则拒绝创建 |

- 审核：管理后台“渠道审核”列出 `pending_review`，可以查看智能体（只读）、渠道配置（不含密钥），然后通过或驳回（填写原因）。通过、驳回、停用都写入审计并通知创建者（工作台消息）。
- 策略收紧时（例如改为 `disabled`、关闭 `personal_external_channels`），已启用的对应渠道转为 `disabled`。
- 微信 iLink 令牌失效时转为 `expired`，在渠道页提示重新扫码。
- 智能体停用或删除、渠道创建者离职（成员身份撤销）时，渠道转为 `disabled`。

### 7.3 连接管理

- worker 内新增渠道连接管理器：周期性领取 `active` 且租约过期的渠道（`lease_owner`、`lease_until`，与 Run 租约同一模式），为每个渠道维持一个长连接（企微智能机器人 WebSocket、QQ 网关 WebSocket）或长轮询（微信 iLink）；续租失败立即断开，保证同一渠道同一时刻只有一个持有者。
- 每个 worker 的渠道连接数上限由 `[channels].max_connections_per_worker` 配置；重连使用指数退避与抖动。
- 网络出口：只允许连接各平台的固定域名（企微、iLink、QQ），不经过模型出口白名单的私有地址例外。

### 7.4 消息处理

1. 收到消息，按平台消息 id 去重。
2. 确定身份：
   - 企微渠道：发送者 `userid` → `(wecom, corp_id, userid)` → Nexus 成员；找不到或已离职回复“未开通”；
   - 微信、QQ 渠道：发送者必须等于 `bound_external_id`，否则不处理；QQ 渠道未认领时，只接受绑定码消息，校验通过后写入 `bound_external_id`；身份即 `owner_user_id`。
3. 检查 `can_use_agent`（个人智能体的创建者总是满足），以及渠道状态为 `active`、所属企业策略仍允许。
4. 找到或创建（渠道、会话、成员）的会话，以该成员身份提交 Run（与工作台相同的准入、预算、授权与审计）。
5. 流式结果按平台限制合并后回复；超长内容截断并附工作台链接。需要人工确认的工具调用，回复“请到工作台确认”并附链接。
6. 只在平台明确拒绝时重试投递。

实施前（E4.0）核对：企微智能机器人长连接的协议与限流、单聊与群聊 @ 的消息格式；腾讯 iLink Bot 接口的扫码流程、令牌有效期与使用条款；QQ 官方机器人对个人开发者的开放范围、扫码创建绑定流程、私聊（C2C）的主动与被动回复限制。结论记入本节；某个平台条件不满足时，该渠道标记为 `unverified`，不在界面上提供。

## 8. E5–E7（要点）

- **E5**：新增 `agent_principal_grants(tenant_id, agent_id, principal_kind, principal_id, include_descendants)`（只授予使用），`principal_kind` 取 `org_unit` 或 `user`；知识库可见范围增加按部门、成员开放；知识库管理员可按部门、角色指定（已确认，E5 实施）。部门展开用递归 CTE，每个请求内缓存一次。
- **E6**：`usage_ledger(tenant_id, user_id, org_unit_id, agent_id, channel_id, model_version_id, day, input, output, cache_read, cache_creation)` 从 `usage.updated` 累加；准入时检查企业、部门、个人三级的月度上限，超出返回 429 `quota_exhausted`。
- **E7**：worker 每天按 `retention_days` 清理会话、运行事件与产物；审计按日导出为 JSONL，并写入哈希链字段。

## 9. 多租户隔离的后续加固（不在本提案实施）

- PostgreSQL RLS：以 `app.tenant_id` 会话变量为条件，作为应用层隔离之外的第二道防线。
- 按企业单独设定并发与速率上限，随平台运营另提。

### E2.5.10 管理端主框架对齐 workspace（2026-11-14 已确认）

- 以 `workspace/src/components/menu.vue` 和 `UserMenu.vue` 为直接视觉与交互基线，对齐侧栏尺寸、背景、品牌区、菜单间距、激活态、折叠按钮及底部用户区；本方案取代主框架沿用设置页外壳的设计。内容区保留现有设置组件与业务页面。
- admin 不导入 workspace。比较固定版本 WeKnora `e1f9a6166` 与当前 workspace 的 menu.vue 后，沿用当前 workspace 的视觉栅格。工作台菜单及账户组件耦合会话、邀请与资源状态，管理端只需四项治理导航，因此外壳和账户编排保留在 AdminLayout；复用 core 的认证、主题、图标及类型化 API，不新增无实际消费者的公共壳组件。
- 展开时展示菜单图标和文字、账户头像及可读身份与企业名；折叠时保留图标、头像、可访问名称和提示。账户入口固定侧栏底部，菜单超长时独立滚动，用户入口不随菜单滚走。
- 企业切换迁入底部用户菜单，使用当前 memberships 和既有切换逻辑。切换期间阻止重复操作、作废旧 context，重新获取身份与权限并返回概览；失败提供反馈。保留退出操作，移除当前外壳的关闭/返回工作台入口；admin 与 workspace 为两个独立应用，管理端主框架不提供返回工作台操作。无管理权限时维持拒绝访问状态。
- 折叠偏好采用 admin 独立本地键，避免与工作台宽度及状态互相覆盖；侧栏和内容区分别约束滚动，窄窗口保证折叠入口、用户菜单和企业选择可操作。
- 折叠与账户按钮支持键盘、可见焦点、aria-label/aria-expanded；用户弹层支持 Escape 和外部点击关闭，关闭后焦点回到触发入口。图标继续使用本地可用资源。
- 验证涵盖折叠/展开、路由高亮、权限菜单、底部用户菜单、企业切换成功与失败、退出、过期响应隔离；运行类型检查、相关测试及双应用构建，并在浏览器检查桌面/窄窗口、明暗主题和键盘操作。构建或真实 API 验收受限时据实记录。

### E2.5.3 企业信息迁移批

在已确认的 E2 管理业务迁移范围内，新增 `/enterprise/enterprise`，导航和页面仅向当前企业 owner 开放。参考固定版本 WeKnora `TenantInfo.vue` 的设置行、内联编辑、删除危险区和企业名确认；沿用 Nexus 现有 GET/PATCH `/tenants/current` 和 DELETE `/tenants/{id}`，不变更 API、权限或数据模型。现有 PATCH 服务端允许 owner/admin，页面遵循本提案 owner 范围，最终授权仍由服务端复核。

名称限制 1–160 字符、描述不超过 500 字符，与服务端一致；仅提交变化字段，空描述明确清除。详情响应运行时校验类型及企业 ID。保存成功更新当前企业可读名称和成员身份列表；作用域和权限代次变化清空快照、草稿及删除确认，迟到响应不得写入新作用域。读取/保存/删除失败分别保留可重试反馈；删除确认输入当前企业名称，提交中禁止关闭和重复操作。删除成功清除本地身份与管理上下文，在 admin 内进入登录页，不跳转工作台。

TenantView 返回既有可空企业编码，管理端只读展示和复制，见 E2.5.3.2。编码修改未开放；工作台旧企业管理页面清理继续跟踪 E2.5.3 后续任务。

### E2.5.3 角色与权限迁移批

在已确认的管理业务迁移范围内，新增 `/enterprise/roles`，以服务端 `roles:manage` 控制导航与页面。对照固定版本 WeKnora `OrganizationSettingsModal.vue` 的成员列表、角色选择及授权确认交互；其组织级角色与 Nexus 企业自定义授权模型不同，因此复用列表与表单组织方式，按 Nexus 现有 roles HTTP/service 实现：权限目录、当前操作者权限、角色列表、自定义角色创建/权限替换、成员角色分配与撤销。无角色删除/改名接口，不提供此类操作；内置角色只读可分配，菜单及 API 授权不得超出操作者已有权限，最终仍由服务端复核。

角色目录与当前授权读取成功前禁止写入，不把读取失败当空权限。成员候选通过现有活跃成员接口按名称展示，需要额外 `members:manage`；无该权限仍可管理角色，成员授权区显示不可用原因，不允许手填 ID。owner 已有全部权限，不作为新增分配候选。角色和成员授权写入前确认；写入后刷新身份与权限，防止撤销自身管理权后继续操作。切换企业/账号/权限代次、刷新和卸载时清空表单及确认，迟到请求不得更新新作用域。写入失败保留草稿，明确反馈；写入成功后权限刷新失败不误报原写入失败。

本批不改后端契约、权限模型，不含角色到智能体的授权、部门批量分配及工作台旧管理代码清理；这些仍在原变更后续任务中推进。

### E2.5.3.5 部门批量角色分配（已确认）

#### 现状与修复边界

现有 POST `/api/v1/tenants/{tenant_id}/org-units/{unit_id}/role-assignments` 输入 `{ role_id }`，返回 `{ assigned: user_id[], skipped: user_id[] }`。服务调用 `membership._manager` 检查成员管理权限，在锁定企业后检查启用部门与同企业角色，再为直接关联的活跃非 owner 成员添加角色，跳过已有分配。与 `roles.assign_role` 不同，它没有角色管理权限及授予范围校验。

修复复用角色服务的授权原则：调用者同时具有 `members:manage` 和 `roles:manage`，且目标角色 menus/apis 均为当前有效授权的子集。校验在同一写事务、企业锁内，且在任何成员分配写入之前完成。应复用已有角色授权校验职责，避免两套规则随时间分叉；必要的包内公共辅助函数说明用途与约束，不泄漏到 core。保留跨企业角色/部门不可访问、停用部门拒绝、owner 跳过、已有角色跳过、全事务和审计行为。内置角色与单成员分配一致：满足授权子集条件时可分配。

#### 页面交互

角色页增加独立的部门分配区，复用 `organizationRows` 的完整路径区分同名部门，组织树仅在具有 `org:manage` 时读取。已有 `roles:manage`、`members:manage` 及当前角色数据成功读取后，才允许按启用部门和自身可授予角色选择；组织读取失败单独反馈，不阻断角色维护与单成员分配。不允许手填内部 ID。

明确提示“仅当前部门直接成员，不含下级；本次分配不会随未来部门成员变动自动更新”。确认展示部门路径和角色名称；不用 `member_count` 冒充实际新增人数，执行完成按服务端 assigned/skipped 数组显示新增/已分配跳过数量，owner 排除不计入这两个数量。空部门和重复提交都以服务端结果反馈；写入失败保留选择并允许重试。复用既有授权写入后的身份校准，避免自身因新角色而进入过期权限状态；确认及迟到结果受企业、账号与权限代次隔离。

#### 验证

后端覆盖仅有成员管理权限的拒绝、缺少成员管理权限的拒绝、角色管理者不能授予超出自身权限、同等/子集权限成功、直接成员范围不含子部门、owner 跳过、重复幂等、跨企业/停用节点拒绝、403 无部分写入及审计。前端覆盖树读取失败与权限缺失禁用、同名路径、停用部门、角色候选范围、确认失效、请求隔离、结果计数及身份重读；执行相关测试、类型检查、构建与模拟/真实 API 浏览器验证并如实记录限制。

### E2.5.3.5 角色到企业智能体使用授权（已确认）

在角色页新增独立的企业智能体授权区，消费既有 GET `/tenants/{id}/agents`、GET `/agent-grants` 与 PUT `/roles/{role}/agents/{agent}`。仅提供 `view`、`run`，空数组撤销该角色在该智能体上的授权；PUT 整体替换且事前确认，不提供 edit/publish/manage。角色与资源名称来自真实查询，不手填 ID。

候选仅取现有列表返回的 enterprise 资源。此列表受可见性、发布状态及模型权限过滤，明确提示不是完整企业资源目录；不把 can_maintain=false 的治理可见性当作使用授权，实际每项可授予权限由现有服务端检查，拒绝时保留草稿。可见但无使用授权的操作不会绕过服务端校验。无法在当前候选解析名称的已有授权明确提示数量，不冒充零授权或清理未知数据。内置角色的菜单/API 不可编辑不代表不能分配智能体使用授权，沿用原服务端行为。

智能体区的加载、失败和重试独立于角色/成员/部门区；选中角色与智能体时读取其既有 view/run，变更后确认并整体替换，提交空数组须明确显示为撤销。撤销仅影响所选角色，其他角色或部门/成员授权仍可能让使用者保留访问。企业、账号、权限代次变化使选择、草稿、确认及迟到请求失效；复用现有写入后身份校准，成功后的刷新失败单独反馈。工作台旧管理代码隔离和完整企业资源管理仍留后续任务。

### E2.5.3.5.6 工作台旧部门管理清理批

已确认的管理业务迁移收尾中，先移除工作台 `OrgStructure.vue` 及设置导航中的部门管理项；admin 的组织页面已提供对应节点和归属流程。旧 `?section=org-structure` 和内部旧快捷调用保留迁移说明，不再加载组织树或提供写操作；有服务端 admin 入口时提供显式链接进入独立管理应用，无入口显示权限说明，不自动跨应用导航。开发链接使用同主机 5174，生产使用应用 base 下的 admin/organization；admin 继续自己校准身份及 org:manage 权限。

旧 TenantInfo 的退出企业与 TenantMembers 的审计入口尚未完整迁移，本批不删除它们，不宣称工作台已完全隔离管理代码。保留共享空间/组织页面、加入企业、企业切换及个人设置；后续补齐退出/审计承接再清理其余旧页。

### E2.5.3 审计日志迁移批

在已确认的管理业务迁移范围内，新增 `/enterprise/audit`，按服务端 `audit:read` 控制导航及页面。参考固定版本 WeKnora `TenantMembers.vue` 的审计时间/操作者/动作/目标/结果及展开详情，按 Nexus 实际返回的 metadata 实现文本详情，不伪造 actor_role、请求路径或正文。现有 GET `/tenants/{id}/audit-log?limit=` 最近优先，limit 1–500，无游标；页面提供 100/500 条读取与已加载范围内筛选，明确并非全量检索。

导出沿用 GET `/tenants/{id}/admin/audit/export?start=&end=`，UTC 自然日含首尾，开始不晚于结束，日期差最多 366 天，与服务端一致。使用认证请求层获取 NDJSON Blob 后本地下载，不把令牌放链接、不跳过服务端 audit:read。导出自带哈希链且服务端记录 audit.exported，不宣称已实现审计正文查看；audit:read_content 不替代当前列表/导出权限。

页面区分列表加载失败、空结果、筛选无匹配、导出失败和无权限，元数据仅通过文本渲染；企业/账号/权限代次变化及卸载清空详情、筛选、列表并作废旧请求和下载，避免跨企业文件交付。写入型审计接口行为不变。旧成员页仍有退出/其他未承接流程，本批不整页删除，完整工作台管理依赖清理继续保留。

### E2.5.3.5.6 个人退出企业与旧企业信息清理批

账户资料页承接当前企业的只读信息和本人退出企业操作。使用 effectiveTenantId 调用现有 GET `/tenants/current`，显示真实名称、描述、当前成员角色及状态/创建时间；不为 owner 判断读取全员名单，也不伪造企业配额。普通活跃成员沿用 POST `/tenants/{id}/leave`，无需成员管理权限。后端禁止任何 owner 直接退出，页面据服务端详情角色与当前身份提示先转移所有权，不延用旧页“多 owner 即可退出”的错误假设。

退出前确认企业名称和失去访问的影响；请求期间阻止关闭和重复提交，失败保留当前选择和错误，成功清除本地身份并在工作台自己的登录页重新登录。企业/账号/角色变化及卸载作废旧读取、确认和迟到结果。删除企业和信息编辑已由 admin 承接，删除旧 `TenantInfo.vue` 与对应导航/测试，旧 tenant 设置链接/快捷调用统一规范到 userprofile，保留账户页现有个人资料和改密流程。不改变后端契约、角色权限或退出规则。

旧成员页尚有待梳理入口，工作台完整管理代码隔离继续保留后续任务。

### E2.5.3.5.6 工作台旧成员管理清理批

核对旧 TenantMembers 的成员列表、邀请/临时密码开户、邀请链接/撤销、基础角色调整/移除、加入申请审批与审计，管理端 MembersPage、JoinRequestsPanel、AuditPage 已承接。原成员列表本身需要 members:manage，不是普通员工可读名册；旧页的静态角色矩阵不作为新的权限事实来源。

删除工作台旧成员治理页及仅由它引用的 JoinApplicationsPanel，移除 members 设置导航和未使用的成员管理快捷阈值；保留 members 旧书签/内部快捷调用的迁移说明，复用旧部门迁移组件，提供显式管理端成员与审计链接，入口按当前企业 entries.enterprise 显示，具体权限由 admin 校准。不自动跨应用跳转，不加载成员/邀请/申请/审计接口。保留共享空间、加入企业、个人邀请、账号成员身份和退出企业，以及仍被其他模块使用的 API 与角色/审计翻译。

### E2.5.5 企业成员临时停用与恢复（2026-11-15 已确认）

现有 `tenant_memberships.status` 只有 `active` 与 `revoked`；`revoked` 表示永久移除，重新加入会复用同一成员记录。增加可逆状态 `suspended`，并存储 `suspended_at`。管理端提供 `PATCH /api/v1/tenants/{tenant_id}/admin/members/{member_id}/status`，输入 `{ "status": "active" | "suspended" }`，需要 `members:manage`，返回含状态和时间的成员 DTO。列表返回 `active` 与 `suspended`，不显示 `revoked`。

停用后立即拒绝该成员的后续企业身份、成员名单、资源读取和新 Run；保留角色、部门关联、资源、审计与运行历史。已有 Run 不主动取消，其后续操作仍由既有执行时授权检查处理。恢复只把状态设回 `active`，不重置角色或部门关系。重复设置为当前状态幂等，不重复审计；实际状态转换记录 actor、目标、旧/新状态与时间。

owner 的状态变更沿用现有成员治理边界：只有 owner 可变更 owner；事务锁内确保企业始终至少有一个 active owner，不满足时返回冲突。停用不等同 DELETE：现有移除接口继续将成员设为 `revoked`。已停用账号不得通过重新邀请/手工添加路径被隐式恢复，返回稳定冲突并提示使用恢复操作。企微同步不得覆盖管理端手动 `suspended` 状态；企微明确离职/移出范围仍按既有规则设为 `revoked`。

管理端成员列表显示状态并为 suspended 行提供恢复入口；active 行提供带成员名称和访问影响说明的停用确认。状态变化后刷新成员数据；若操作者停用了自身且仍有其他 active owner，当前身份立即失效并重新校准入口。该方案增加数据库约束迁移、身份入口/企业选择过滤、审计事件与前端 API/UI；用户已于 2026-11-15 确认实施。

此批完成两个旧治理页的收尾，不代表模型、工具、存储等管理配置均迁移，也不提前宣称工作台生产产物已隔离所有管理代码；相关功能及完整构建门禁继续保留。


### E2.3 / E2.5 企业智能体管理实施细节

沿用已确认的企业资源管理范围，抽取现有 Nexus 完整智能体编辑器及其技能面板、表单辅助到 core，工作台与管理端分别组合，不互相导入。默认个人创建保持原接口；管理端显式 enterprise scope 使用现有 POST /tenants/{id}/admin/agents，编辑、发布和归档沿用既有接口，不修改后端契约。模型设置导航通过事件交给应用；后台模型管理尚未迁移时明确提示。知识库候选按现有服务端 DTO 类型校验，企业仅显示企业库；保留未列出旧绑定，不因候选不可见而清空。

后台 /agents 按 enterprise_agents:manage 提供导航与页面，列表仅显示当前企业可见 enterprise 记录，说明发布状态/模型可见性过滤；不声称完整目录。创建/编辑保留模型、提示词、工具、技能、知识库和沙箱配置，保存草稿后发布；发布失败保留草稿并允许更新重试，不能重复创建。归档确认说明停止新运行、保留已有会话；无后端契约的独立停用/恢复不实现。角色使用分配沿用 /roles，部门/成员受众、渠道、试运行等保持后续。

企业、账号、权限变化及卸载使列表、编辑器、确认与迟到结果失效；编辑器加载、技能/知识库查询、工具操作及保存发布链均固定请求企业，切换后不得继续旧链发布。加载失败与空结果分开，禁止加载失败时保存。


### E2.5 企业知识库目录与管理员指定批

沿用已确认的企业知识库管理范围，本批在 /knowledge 提供当前企业可见的 enterprise 知识库目录和知识库管理员分配，不改变后端契约。目录使用 GET /tenants/{id}/knowledge/bases，排除个人库和其他企业共享来的库，明确结果受现有可见性检查影响。类型、可见范围和文档数来自原生 DTO，不使用丢失 ownership 的旧展示适配器。

管理员列表与指定/撤销沿用 /admin/knowledge/bases/{kb}/maintainers。enterprise_kbs:manage 控制页面，资源 can_manage 控制目标，members:manage 仅决定能否读取成员名单并提供新增选择；没有成员管理权限时仍可读取管理员及撤销，不要求输入内部 ID。候选来自当前企业活跃成员，已有管理员不重复添加。确认说明只授予内容维护，不授予设置、可见范围、删除或共享管理权；撤销不覆盖其他已有授权来源。

目录、管理员及成员查询分别呈现加载/失败/空状态。切换目标、企业、账号、权限变化和卸载使旧查询、确认和写入结果失效；写入期间禁止重复提交，列表重读失败不得把已成功写入报告为写入失败。沿用后台现有表格/卡片/图标与窄屏样式。完整知识库编辑器依赖模型、存储、解析、图谱、共享、数据源等组件，已迁入 core；企业创建、设置和受众沿用原生接口。内容页按文档/FAQ/Wiki 类型维护既有内容契约，Wiki 版本冲突需重新加载后再编辑，索引/日志系统页只读；删除/共享治理仍由同一变更后续任务处理。

### E2.3 / E2.5 完整知识库编辑器迁移批

将现有完整编辑器及模型选择、解析/存储/向量库/分块/图谱/图片流水线/共享/数据源/活动记录等实际依赖迁入 core，工作台原入口保留薄组合壳，传入企业与设置导航事件，不把 workspace UI store 搬进公共包。子组件通过注入的宿主导航调用模型、解析和存储设置；后台未迁移的设置目的地明确提示，不跳入员工应用。共用指引、纯辅助与展示组件使用同一实现，不复制业务实现。

企业创建调用既有 /admin/knowledge/bases，个人默认调用原创建接口；编辑沿用原 PATCH。完整 buildSubmitData 转换后合并加载时的原生 settings 快照，分块设置合并未知键，一次提交模型/分块与扩展配置，避免旧两段保存导致后段整体替换 settings 丢失配置及部分成功。已有库类型、存储后端和向量库绑定按服务端不可变约束显示只读；不改变后端契约。编辑前校验目标企业、can_manage 和管理员应用要求的 enterprise 归属。可见范围沿用原生 private/tenant；企业目录的受众面板调用现有整体替换接口设置 scoped 的成员/部门范围，新建仍不生成没有受众的 scoped 库。受众选择需分别读取成员与组织目录，缺少目录权限或读取失败时保留对应既有项并禁用该类编辑。服务端负责校验租户成员/部门以及已绑定智能体影响（`kb_in_use`）；清空范围不自动扩大可见性，设置页可显式恢复 tenant/private 后再清理失效受众记录。创建成功保留 ID 继续后续配置，读取失败允许重读同一记录，不能重试创建出副本。

身份/企业/目标/权限与卸载作废旧加载、确认、写入结果和后续请求；保存、描述生成、重建、受众设置等异步链固定企业，提交期间禁止重复写入与关闭。能力目录与共用缓存清理作用域，子面板按身份与目标重挂，不向新企业续发旧链。完整迁移保留现有功能与待实现能力标记，企业内容页面/删除治理仍在原变更后续。完整类型、构建及真实 API 浏览器验收不足继续保留 E2.8。


### E2.5.3.2 企业编码只读展示（2026-11-15 实施）

`TenantView` 增加 `code: str | None = None`，`tenant_view` 映射 `TenantRecord.code`。所有复用该 DTO 的接口一致返回字段；无数据库迁移，空值维持现状。GET `/api/v1/tenants/{tenant_id}/admin` 沿用当前有效成员校验，PATCH 仍只接受现有名称/描述字段，不开放编码修改。

core 的 EnterpriseInfo 增加可空 code；运行时只接受 string/null，缺失或非法类型报响应错误。企业信息页在既有 owner 页面边界内显示真实编码并使用 core 剪贴板工具复制；null 或空编码显示未配置并禁用复制，不能显示 UUID 代替。复制异步结果按当前企业/账号/请求代次/页面存活状态校验，失败可重试。名称与描述编辑、企业切换及其他业务行为沿用现有实现。

验证覆盖 DTO 真实字段与空值、原授权、客户端字段校验、复制成功/失败与企业切换迟到结果，另做类型和构建检查并如实记录环境限制。


### E2.2.5 / E2.5.3.3 旧模型管理孤立代码清理

设置路由已挂载 NexusModelSettings，旧 ModelSettings/ModelEditorDialog/ModelDebugDrawer 仅互相引用。移除这套孤立实现及独占的模型目录 store、Ollama/Cloud 状态、复制名称和浏览器配对辅助；保留 core 的通用模型选择器与模型引用工具、仍被解析器使用的 Cloud 状态。模型页的工具草稿和 model_id 深链接由 Nexus 页面接管：只预填无凭据字段，vllm/asr 对应 vision/speech，local 来源明确提示不支持；不创建或保存模型，仍由用户填写凭据并确认保存。

草稿按当前账号/企业读取并一次消费；模型目录查询、对话框测试及供应商→模型连续写入在身份变化或卸载后作废，不能把旧企业写链继续提交到新企业。旧实现专属测试随删除移除，混合测试保留真实共享选择器与资源编辑器覆盖，并增加 Nexus 草稿/深链接/异步隔离的行为回归。共享文案及依赖只有确认无其他消费者才删除，不以本批维护推导个人 MCP 或 embed 功能已完成。


### E2.5.3.3 工作台存储与向量库配置入口隔离

Admin 的 StoragePage 已承接本地后端列表/新增/删除/已保存测试，VectorStoresPage 已承接能力目录、配置新增/编辑/删除和连接测试；旧存储页的编辑/默认/草稿测试只调用 PlannedFeatureError，不代表可用能力。删除工作台 StorageBackendSettings/VectorStoreSettings 及普通设置导航。

保留 storage/vectorstore 旧查询参数和知识库编辑器的 openSettings 快捷调用，统一挂载 EnterpriseSectionMoved 迁移说明，按 currentEntries.enterprise 提供显式 /enterprise/storage 或 /enterprise/vector-stores 链接；没有管理入口则提示联系管理员，不自动跨应用导航、不读取目录或修改配置。迁移说明对所有有效成员可见，不受已移除写页面的旧 admin 门槛或部署能力开关阻断。标题/描述/目标使用固定枚举映射，未知键不能生成任意 URL。部门/成员和审计旧入口保持原行为。

知识库编辑器的存储/向量库读取、选择和已有绑定继续使用 core 适配器，因此不删除这些公共 API、共享字段和 providerLogo。解析器等尚无完整 Admin 承接的页面留待后续；本批不扩展存储后端契约。


### 企业解析引擎管理接入

Admin `/parsers` 使用 `/api/v1/tenants/{id}/admin/knowledge/parser-engines` 与 `parser-engine-config`；GET/PUT 为已有资源别名，PUT 替换整个配置。页面入口和写入按当前 owner/admin 基础角色，服务端继续复核。客户端校验目录、可空字符串/布尔配置及既有密钥占位 `******`；不接收已知密钥字段的明文读取响应。

覆盖既有 DocReader、MinerU 自建/云服务和 PaddleOCR-VL 自建/云服务字段。已存密钥用空输入表示保留，显式勾选清除才删除；新值只保留当前表单内存，发起提交后清空，失败需重填。全量替换以前次快照为基础，保留未编辑的字段和未知扩展，布尔值保留未设置/开启/关闭三态。提交前确认，身份/企业/权限变化、刷新或卸载作废确认及迟到结果，写入失败保留非密钥草稿。写入回执成功与目录刷新失败分开反馈。目录 Available 仅表示配置完整度，不能宣称网络连接验证成功。

不调用尚不存在的 `/system/parser-engines/check`、`docreader/reconnect` 或 WeKnora Cloud 凭据状态。工作台移除旧 ParserEngineSettings 页面及普通导航，parser 书签走统一 Admin 迁移说明；知识库解析规则选择器与 core API 保留。

配置表单仅列出现有执行器实际读取的字段。DocReader、mineru_tier 与自托管 mineru_enable_ocr 等兼容字段原样保留，不提供编辑入口，避免保存后不生效的误导。

### 双应用浏览器回归

Playwright 由 Web 根包管理，使用实际 Vue/TDesign 应用。workspace/admin 使用独立测试端口，测试项目按应用分组并单 worker 串行执行以限制内存。测试默认自行启动服务且不复用未知进程，支持单应用项目筛选。凭据与业务 API 在浏览器上下文中模拟，不接触本地数据库；未声明的 API 请求显式返回错误并使测试失败。测试 Vite 配置只限定依赖扫描/预打包，不替换路由或业务模块，默认开发/生产配置的完整验收继续单独保留。浏览器使用 Playwright 安装命令准备，受限环境可指定 Chromium 可执行文件。失败保留 trace/截图，产物不提交。

首批窄屏回归同时修复两处局部样式缺陷：共享登录卡片显式使用 border-box，避免工作台中 padding 叠加宽度；仅在整页设置路由解除背景主布局的桌面最小宽度，其他对话路由约束不变。

### 构建与类型检查内存诊断

先记录实际模块转换规模、Node 堆与系统资源，区分依赖解析、类型检查、转换和压缩阶段。仅调整有证据的依赖加载、类型引用或构建执行方式；保留所有业务源码的严格检查与现有文件预览能力。两应用串行验证，生产预览复用浏览器回归的显式模拟接口，运行时不使用测试专用依赖优化配置。不以定向检查或开发服务测试替代完整验收。

构建诊断显示 TDesign 图标根入口展开 2350 个图标，Mermaid core 入口又展开 es-toolkit 兼容层。固定版本 TDesign 补丁仅将两个类型引用改为原类型的子路径；应用中的图标使用同一组件的直接导入，不改动依赖运行时代码。Mermaid 使用发行包自带的浏览器 ESM 分发文件，保留动态加载和全部图表能力，不拷贝缩减实现。

Mermaid 采用官方浏览器 ESM 分发文件的相对模块闭包作为本地版本化资产发布，保留全部内置图表，不让 Rollup 重建已打包库的 AST。模块后缀统一为 .js 并同步相对引用，避免静态服务器对 .mjs 的 MIME 差异；不依赖 CDN。资产闭包越过分发目录即失败，使用真实发行包检查引用完整性，并在生产浏览器中验证渲染。

类型检查评估使用原生 TypeScript 项目引用：core 独立严格检查并生成临时声明，应用消费同一接口声明以减少重复加载。所有业务文件与 Vue 模板仍须检查，缓存只存 node_modules，不提交生成声明；不能借此排除源码或放宽编译选项。

进一步诊断表明预览库的既有 ESM 发行包仍会占用主 Rollup 的大型 AST。构建阶段先串行使用 esbuild 预打包 TDesign、完整高亮器、KaTeX、SheetJS、VueOffice 和 PDF.js，再作为带内容摘要的同源 ESM 资产发布；保留所有导出和语言/格式支持。两应用与各预打包库共用唯一的官方 Vue 生产运行时和 VueDemi，发现第二份响应式运行时即终止构建。TDesign 完整 CSS 继续由应用 main.ts 交给 Vite，其他库出现未处理 CSS 即失败。PDF worker 保留 module worker URL 语义，wasm 仍沿用既有复制流程。

工作台 214 个 Vue 模板的虚拟代码会在单进程中累计数百 MB。类型工程按原 tsconfig 的全部文件构建依赖图，强连通分量保持在同一工程，依赖优先生成声明并逐个运行原生 vue-tsc。每个业务源文件必须恰为一个工程的根文件；相互引用不通过声明切断检查。生成声明放在各包自己的 node_modules 缓存内，保持 Vue/Pinia 等依赖的解析上下文，避免因解析失败而退化为 any。每个工程保留原严格选项、全部全局声明与模板检查，不使用 noCheck 或模板跳过选项。

### 管理导航与参考页面还原

来源为本地 WeKnora e1f9a6166 frontend/src/views/settings/Settings.vue 的 navGroups、components/SettingsModalShell.vue 导航样式，以及 ParserEngineSettings.vue、StorageBackendSettings.vue、VectorStoreSettings.vue 和 components/css/provider-card.less。分组顺序为企业、智能体、知识库、模型、发布集成、数据和扩展、工具箱、权限、系统；具体子项按 2026-11-18 范围调整，技能与 MCP 注册归工具箱，MCP 发布归发布集成。权限过滤后再次隐藏空组。折叠时隐藏分组文字、保留分隔线与菜单可访问名称。菜单标题移除企业修饰词，产品名企业微信保留。原版页面采用其卡片、徽章、更多操作和 SettingDrawer，不把配置直接平铺在主页面；原版没有的 Nexus 业务保留现有实现。仅适配真实后端字段与动作，不伪造连接成功或未提供的编辑功能。

### 用量页面收尾与确认快照

E6.3 已有 UsagePage 与 enterprise-usage 客户端，本批修复其状态边界并补验收，不新增接口。确认框绑定发起时的企业、账号、权限、范围与正整数额度快照，重复确认不可生成第二条写链；目录权限变化与卸载立即使旧确认及异步结果失效。报表记录返回数据对应的分组，不以尚未提交的筛选草稿解释旧行。成员/部门可选目录失败单独提示，不伪装为真实空目录，不阻断企业范围用量和限额。页面沿用现有 Nexus 用量布局与公共设置样式；WeKnora 固定版本的 ModelSettings 用量弹窗展示的是资源引用冲突，不能当作 Token 报表复制。

### 2026-11-18 导航、编辑容器与工作台边界
来源：WeKnora e1f9a6166 `views/toolbox/Toolbox.vue`、`views/settings/{SkillSettings,McpSettings,ModelSettings,MemoryWorkspaceSettings}.vue`、`views/{agent/AgentList,knowledge/KnowledgeBaseList}.vue`、`components/css/resource-card.less`。工具箱按技能/MCP 注册拆分，同管理工具组成指定三项；不引入浏览器连接或未实现的服务。
公共资源卡片与编辑容器置于 core，管理应用保持不导入 workspace。管理端注入编辑偏好，弹窗/抽屉共享内容，替换路由时记录 editor 查询参数，返回关闭编辑；员工设置始终弹窗。主题继续复用公共 useTheme。空间记忆使用现有服务端 memory-settings 权限与 API。
员工端移除额外页面路由，旧地址回到新对话；设置只载入三个账户面板，旧迁移书签可保留显式说明但不执行治理请求。知识库创建 HTTP 入口拒绝个人创建，企业创建继续使用 admin 入口；已有库及内容维护不做删除或迁移。智能体列表不加载编辑器或管理动作。产物面板只查询当前会话、按会话键卸载预览，错误可重试，切换会话清空旧结果。

### 2026-11-18 企业组织与用户管理布局
沿用 WeKnora e1f9a6166 OrganizationSettingsModal.vue、TenantMembers.vue 的目录/表格与模态编辑，以及 Settings.vue、SettingsModalShell.vue、GeneralSettings.vue 的设置壳、content-wrapper 和设置行样式。企业组织不是参考项目的共享空间，按 Nexus 树接口适配为左树右子组织列表。组织页不再请求或展示成员目录，成员归属移到用户管理。两页复用管理应用内的组织树展示组件和既有控制器；用户页的成员候选复用已加载的企业成员，不重复读取成员目录。组织筛选采用接口的直接活跃成员，全部用户保留停用记录；同步来源只读、混合来源只撤销手工部分、主组织调整及权限隔离保持现有规则。用户编辑只提供真实接口支持的角色/状态及组织归属，不伪造管理员修改账号资料的能力。
员工设置恢复独立 overlay-class 的 1280×900 覆盖和内容留白，不改变其他编辑器尺寸，窄屏保留可用的响应式布局。主题色选择器抽到 core，由员工常规设置和管理端系统设置共同使用。品牌色、主题模式及编辑方式继续按当前账号保存在浏览器；系统设置使用与员工相同的标题、设置行、说明和 280px 控件布局。

### E2.11 企业管理端折叠菜单
参考 WeKnora e1f9a6166 的 `frontend/src/views/settings/Settings.vue` 中的子菜单展开箭头和层级缩进，在 `AdminLayout.vue` 复用现有导航行样式及 TDesign 图标。一级菜单使用带 `aria-expanded` 和 `aria-controls` 的原生按钮，点击或键盘操作只改变展开状态。整条侧栏收窄时一级按钮及已展开的二级链接以图标显示，保留可读名称和悬停提示。

展开状态保存在管理外壳内存中，初始为空，展开新菜单时收起前一个，账号、企业或管理入口变化时重置。子链接保持 `RouterLink`，路由切换及浏览器历史沿用原守卫。当前页面所属的收起菜单高亮，展开后由当前业务链接承接高亮。菜单继续使用已授权的导航数据，空菜单隐藏。

### E2.12 企业知识库与智能体管理布局
以 WeKnora `frontend/src/views/knowledge/KnowledgeBaseList.vue`、`views/agent/AgentList.vue`、`components/ResourceListToolbar.vue` 和 `components/css/resource-card.less` 为基准。管理端复用原版目录尺寸与卡片 mixin，标题同行放置排序、新建和刷新，工具栏左侧展示企业目录范围及总数，右侧搜索。卡片顶部放资源标识、名称和更多操作，底部承载现有的知识库类型、内容数量或智能体发布信息。排序基于当前已加载目录。知识库内容页参考 `KnowledgeBase.vue` 的面包屑和内容工具栏，使用现有文档、FAQ、Wiki 数据及操作。

管理端接入既有创建编辑器、受众、维护员、渠道、归档与删除动作。界面只展示当前企业目录与服务端已提供的数据，因此原版收藏、最近访问、跨空间筛选和文件夹树等信息无对应时不显示。

### 企业管理应用命名与同源会话

工作台账户菜单参照固定版本 WeKnora 的 `frontend/src/components/UserMenu.vue` 菜单行组织，在设置下方增加带可见焦点的普通链接。服务端按当前成员的空间类型和基础角色计算 `memberships[].entries` 中的 `enterprise`，工作台菜单及企业应用均以实时校准后的入口为准。无入口的用户打开独立应用时显示权限提示，具体治理请求由原接口继续鉴权。

独立包、构建目录和公开页面路径统一为 `enterprise`。生产部署以同源 `/enterprise/` 提供应用，并将旧 `/admin/` 页面书签转到新路径。开发时工作台 Vite 代理 `/enterprise/` 到企业应用 Vite，浏览器仍处于原主机和端口。现有会话和当前空间通过同源存储复用，企业应用进入时重新调用 `/auth/me` 校验。链接不包含凭据。

账户菜单的「企业管理」和旧设置书签的迁移链接在新标签页打开同源应用，原工作台保留当前路由和页面状态。

### 企业模型目录布局

参考 WeKnora `e1f9a6166` 的 `frontend/src/views/settings/ModelSettings.vue`。目录默认展示全部模型，类型标签和名称搜索共同筛选卡片。卡片可进入模型编辑，右侧提供连接测试及更多操作。网格末尾提供统一添加入口，新增表单选择当前企业服务商并预填所选模型类型。服务商操作收进标题区，默认模型和用量保留独立标签页。编辑器沿用企业管理端的二级编辑方式偏好。

### 企业模型服务商编辑器

参考 WeKnora `e1f9a6166` 的 `frontend/src/components/ModelEditorDialog.vue` 中接入配置区。企业服务商独立使用共享 `SettingDrawer` 和底部保存操作，沿用管理端二级编辑偏好。新增表单模板只填充可编辑的名称和 API 地址，切换模板清空密钥。编辑表单载入已保存的名称和地址，并根据地址是否变化提示密钥要求。表单执行字段校验，提交后继续由现有服务端校验企业权限、地址和凭据。

### 企业模型配置操作

对照 WeKnora 的 `ModelSettings.vue`、`ModelEditorDialog.vue`、`modelCopyName.ts` 与 `internal/application/service/model.go`。企业卡片菜单立即复制，副本以当前配置生成第一个版本。Nexus 中同一服务商下的模型共享凭据引用，复制在已授权且锁定的服务商事务中完成。展示名写入版本选项，通过独立字段返回，缺省显示服务商模型 ID。复制名称按服务商内现有有效配置去重。

编辑器对当前草稿执行连接测试，复用企业测试路由、凭据解析、限流与固定目的地址的 HTTP 传输。参考 Octop 的供应商探测，以及 WeKnora 按类型使用不同探测请求的流程。向量化和重排复用现有运行时适配器，验证返回形状，只显示安全的结果文案。更改测试参数后清除旧结果，切换企业后丢弃迟到响应。

对照范围还包括 WeKnora 的目录解析、交互调试、资源引用冲突、Ollama 下载、云服务来源及视觉和语音探测。这些依赖独立的能力与契约，本次仍待对齐。

### 添加模型表单与事务

参考 WeKnora `ModelEditorDialog.vue`，把服务商选择、接入字段和模型配置放在同一个表单。已配置的服务商复用原凭据，模板预填可修改的名称和地址。切换服务商、关闭表单或保存成功后清理临时 Key。新服务商和模型由同一 POST 在企业授权事务内一起保存，任一步失败回滚。共享服务商已有配置的维护动作保留在更多菜单。

### 企业端分组、工具箱与 IM 集成

以 WeKnora `Settings.vue` 和 `SettingsModalShell.vue` 的分组标题与高亮样式实现设置导航。智能体、知识库及工具箱属于应用资源入口。后台角色和权限继续决定各链接可见性。工具箱按 `Toolbox.vue` 组织标签页，现有技能、MCP 和 Nexus 工具目录路由继续可用。

以 WeKnora `IMChannelPanel.vue` 的计数、智能体筛选、卡片网格、新增卡片和抽屉组织发布集成。渠道清单和审核走现有企业接口。新增企业微信渠道依赖已绑定到所选智能体的企业微信应用，复用组织管理读取和渠道写入授权。

### 固定业务分组与渠道接入

侧栏显示配置、空间、发布集成、数据与扩展、权限、系统六组，使用现有 API 权限过滤链接。已有书签继续解析，企业微信应用登记从 IM 凭证步骤进入。IM 新增使用 WeKnora 基本设置、接入方式、知识库与凭证四步。渠道可用平台受 Nexus 的接入方式、智能体归属和企业策略约束。沙箱引擎从 `agent-tools` 读取部署配置和隔离验收结果。

## 企业模型管理界面与接入

以 WeKnora e1f9a6166 的 `ModelSettings.vue`、`ModelEditorDialog.vue`、`ModelDebugDrawer.vue` 和 `internal/application/service/model.go` 为参考。企业模型首页使用类型计数、搜索、模型卡片、编辑/复制菜单、独立删除和添加卡片。新增和编辑使用右侧抽屉，包含模型类型、来源、接入配置和高级选项，底部测试当前表单。远程厂商选择采用模板，模型名称支持目录候选与手工输入。

企业模型编辑可携带可选接入配置。接入地址或名称改变、或显式提交新 Key 时，只将当前模型关联到新接入并追加版本。原接入与历史版本保留，以便已发布智能体和同接入的其他模型继续解析原凭据。地址变化必须提交新 Key，同地址可沿用旧 Key。已有接入只作为历史数据和凭据边界。企业模型调试使用服务端出站策略、通用适配器、请求限额和脱敏错误。图片和音频调试通过有界上传和既有媒体适配器处理。Ollama 拉取、WeKnoraCloud、系统内置模型和可写全局模型目录需要独立的 Nexus 服务端能力。

### 7.5 多平台个人绑定与统一会话（2026-11-29）

复用 agent_channels 的一对多智能体关系：每个用户的个人渠道即当前订阅（一个机器人凭据只能配置一个个人连接），owner_user_id 确定归属；不另建无实际用途的连接/订阅中间层。增加 personal_binding 标记，允许企业智能体的普通使用者创建个人渠道，查询只返回本人渠道；维护者可见自己和共享入口，企业管理员通过总览管理。个人渠道必须经扫码或短时一次性认领码验证发送者，禁止把用户填写的外部 ID 视为认证。企微自建应用保留企业成员身份映射。个人外部渠道均受企业策略约束，个人企微机器人继续遵循审核策略。

微信沿用 iLink；企微机器人采用官方 aibot WebSocket；钉钉采用 Stream；飞书采用加密签名 HTTPS 回调；QQ默认采用 Ed25519 签名回调与 OpenAPI，具备资格的账号可选兼容网关。只处理文字私聊，群聊与附件显式忽略。SDK 类型不进入 core/platform。连接由 worker 租约保护，失去租约关闭；发送前复核连接与实际用户权限。凭据加密保存，列表不返回，错误不记录原始响应/密钥。

会话仍使用 channel_session_bindings → sessions，消息通过 create_run 写入既有消息表；Web 可读取与继续，Web Run 不创建 channel_deliveries。Inbox 记录处理状态、加密的待处理载荷、Run 关联，先落库再确认平台接收；处理失败可继续，不因去重标记丢消息。会话映射与幂等键防止重放 Run。回复任务按租约领取，未知发送结果不盲目重试；工作台确认提示单独记录，最终结果仍可回投。绑定码高熵、十分钟有效、刷新即废弃，校验限制尝试次数。停用、解绑与权限收回均阻止继续执行和回投。

参考比较：WeKnora internal/im 的租约连接、私聊解析与钉钉 Stream-only 安全边界；octop-gateway channels 的 SDK 生命周期、QQ 网关状态转换与 iLink 协议。选择复用 Nexus 会话和投递账本，钉钉按官方 Stream 协议等价实现，飞书采用签名加密回调，避免复制完整网关与智能体循环。SDK 依赖在当前环境无法下载，未引入未锁定依赖；窄范围 WebSocket 传输见 connectors 设计。界面沿用 WeKnora frontend/src/components/IMChannelPanel.vue 的渠道卡片、配置表单与状态反馈，适配现有 TDesign 面板。

E4 QQ 补充：对照腾讯 botgo `interaction/webhook/webhook.go` 和 `interaction/signature/interaction.go`，默认使用签名 Webhook，每次请求包括 op=13 均先验签，防止未认证的签名挑战成为签名预言机。兼容网关需显式选择，回调模式不领取连接租约。

E4 共享入口补充：企微智能机器人、钉钉、飞书和 QQ 可由企业智能体维护者配置一次，共享入口不以创建者身份执行。`channel_member_bindings` 按（渠道、用户）保存一次性认领摘要、期限、尝试次数与外部身份，（渠道、外部身份）唯一。普通使用者可见共享入口并只领取本人的认领码。消息映射到已证明的成员，继续复用（渠道、聊天、成员）会话映射；未绑定或撤权成员不创建 Run。企微自建应用保留原企业成员映射。共享入口配置只由维护者管理，个人设置提供加入入口。

## 7.5 企业与个人 IM 连接统一管理

参考源码：WeKnora `frontend/src/components/IMChannelPanel.vue`、`internal/handler/im.go`、`internal/im/{types,service}.go` 和十个平台目录。平台凭据和收发位于 connectors，身份映射、配置持久化、授权及会话位于 platform，API/worker 显式装配。复用 agent_channels，不新建重复的连接实体；personal_binding 是连接归属，agent_id 是默认路由。

企业入口仅管理共享连接，个人入口仅修改本人连接；共享连接的外部账号既可由管理员映射到活跃成员，也支持员工前端领取一次性认领码自行绑定（用户追加确认）。企微消息优先解析可信企业通讯录 UserIdentity；其他外部 ID 由管理员明确登记。无法识别的账号拒绝执行，不使用创建者或合成管理员身份。旧成员绑定保留。

新增 mode、output_mode、session_mode、locale、knowledge_base_id 配置，字段校验按平台和模式执行。更新秘密采用只写输入，空值保留旧密钥，列表不回显；变更连接配置撤销租约并让旧代连接退出。切换智能体保留历史会话并仅为后续消息创建新映射，未发送旧结果不得回投至新的路由。管理员映射和停用均记录审计。配置编辑和恢复启用执行同样的权限与企业策略检查。

平台包括企微（长连接/自建应用回调）、飞书/Lark（长连接/加密回调）、Slack（Socket Mode/验签回调）、Telegram（轮询/secret-token 回调）、钉钉 Stream、Mattermost 出站 Webhook、微信 iLink、QQ 网关/签名回调、云之家签名回调。官方 SDK 仅在实际安装、锁定且生命周期可取消后使用。自定义端点逐次执行地址校验；回调认证先于解析、挑战和入站提交。

界面复用 WeKnora 原卡片样式及 SettingDrawer 的四步：基本、连接、文件知识库、凭据。企业成员映射增加独立管理抽屉。工作台企业区只读展示可用机器人和本人识别状态；个人区提供完整配置。不得展示只有字段而没有实际行为的选项；所有自动化测试与真实平台账号验收分别记录。

## IM 分类与界面说明

平台配置模块声明 PERSONAL_CHANNEL_KINDS 和 ENTERPRISE_CHANNEL_KINDS，互斥且覆盖全部已支持 kind，create_channel 在确定归属后验证。前端使用相同产品分组的类型化常量过滤新建下拉框；已有跨分类连接仅在编辑时保留当前平台选项以兼容历史配置，不开放新的跨分类创建。企业接入后的员工身份绑定流程和统一会话不变。

企业页说明列出企业渠道并指引成员在个人 IM 接入绑定；员工企业机器人和我的机器人各使用普通段落说明。integrations 下补齐智能体标签、占位、筛选与六语言说明，删除编辑时“密钥不回显；留空保留原值”信息框，服务端保密和空白保留行为不变。

## IM 手动与每日会话切换

参考 WeKnora `internal/im/cmd_clear.go`、`service.go` 的 ActionClear：在用户授权后识别命令、切换渠道映射，保留旧 Session。Nexus 支持完整消息 `/new`、`/clear`、“新建会话”，并提供 `/help`；命令不提交模型 Run。手动立即创建并切换空会话，确认中说明旧任务可在工作台查看，旧会话回复不再回投。

按 Asia/Shanghai 的日期比较映射创建日；跨日后的下一条普通消息自动建立新会话。旧会话存在排队、运行、等待输入/审批或待发送/发送中/结果未知的投递时延后，避免打断上下文或吞掉待回复。手动指令可显式跨过此保护。共用 Session 创建校验提取为显式事务内函数，渠道行锁内原子建立 Session 和映射，防止并发重复新建。Inbox 去重与幂等 Run 重放保持不变；不新增数据库结构或独立 IM 历史。

## 账号绑定呈现

沿用固定版 WeKnora `frontend/src/components/IMChannelPanel.vue` 的平台图标、渠道卡片与 TDesign 控件；Nexus 特有的本人账号认领以独立 IMAccountBindingDialog 展示，父组件继续组织 API。卡片信息和绑定操作分行，弹窗按机器人身份、绑定码、有效期、两步操作排列；说明使用普通文字。复制复用 clipboard 工具，反馈在弹窗内显示；到期时间按用户语言格式化。请求期间显示加载状态并防止重复领取，账号/租户切换后丢弃旧响应。新增文案覆盖六语言，窄屏不溢出，不更改服务端绑定语义。

## IM ask_user 文本交互（2026-12-05）

参照 Hermes tools/clarify_gateway.py 的编号/选项文本解析与开放式回复、WeKnora internal/im 的统一渠道收发；Nexus 使用已有持久 InputRequest 和 queued/waiting_input 恢复，而不是进程内 waiter。公共 channels/questions.py 负责文本提示、答案归一、已投递问题绑定；所有适配器仍调用统一 process_inbound/pending_replies。提示包含短问题码，可用 /answer <问题码> <答案> 拒绝过期回答；普通文本只回答当前已投递的未消费问题。数值越界不消费；自由文本为自定义答案。完整问题/选项超出渠道1800字节上限时回退工作台，不截断选项再猜测。

使用既有 channel.input_prompted 持久 RunEvent 保存已准备投递的 InputRequest id 和 channel id/是否可文本回答；发送状态仍由原 channel_deliveries 账本管理，不新增迁移。SQL 以未通知的当前 InputRequest 判断连续问题，即使 Run 又回到相同 waiting_input 状态也再次投递。入站在渠道锁和同一事务内复核成员/智能体/会话映射/收件人、锁原 Run，调用 RunInputService 共享的事务内消费策略，原子写入答案、事件、执行 Outbox、Inbox 已消费以及最新回复上下文。Web 与 IM 并发只消费一次；取消、换会话或其他成员不可回答。身份和 channel 撤权仍沿用既有拒绝规则，审批不接受文本代办。

流式渠道在 waiting_input 时结束当前消息，不保持生成中；用户或 Web 回答后清除旧远端卡片 id，让后续回复新建消息。企微原生流的 stream_key 由已消费 InputRequest 数量派生：同一回复阶段稳定，跨问题回答后变化，避免将新回复追加到已终结流；钉钉等待问题的卡片发送 isFinalize=true。普通 IM 收到有效答案后立即回「已收到你的回答，正在继续处理…」，最终结果仍走持久投递账本。
