# 智能体、企业与知识库

智能体编辑器（`http/agent_editor.py`，前缀 `/api/v1/tenants/{tenant_id}`）：

| 路径 | 方法 | 用途 |
| --- | --- | --- |
| `/agent-tools` | GET | 内置工具目录（分组、风险等级、只读、需审批、空间是否启用）、调用者的默认工具与是否可启用工具；成员可读，非成员 404 |
| `/agents/{agent_id}` | DELETE | 归档智能体（需 `agents:write` 与该智能体的 `manage`），审计 `agent.archived`；已归档智能体不出现在列表，新建会话与提交 Run 返回 409，已有会话消息仍可读取 |
| `/agents/{agent_id}/copy` | POST | 把智能体配置复制为新的活跃智能体，不复制共享，绑定与模型按调用者重新授权 |

智能体配置的 `budgets.generation` 只接受 `temperature`（0–2）与 `reasoning_effort`（`off/auto/minimal/low/medium/high/xhigh/max`），其他键或越界值返回 422。Native 运行准备阶段与故障转移模型以智能体值覆盖模型档案的同名选项（`auto` 沿用模型档案，`off` 不发送思考参数）；上下文压缩使用的摘要模型不受影响。

## 企业成员状态管理

管理端列表 `GET /api/v1/tenants/{tenant_id}/admin/members` 返回 active 与 suspended 成员；状态写入 `PATCH /api/v1/tenants/{tenant_id}/admin/members/{member_id}/status` 接收 `{ "status": "active" | "suspended" }`，返回 `MemberView`（含 `suspended_at`）。两者都要求 `members:manage`。停用与恢复会保留角色、部门和历史；真实状态变化生成 `tenant.member_status_changed` 审计。永久移除仍使用 DELETE 并写为 revoked。

## 企业组织来源

组织树与节点返回 sync_managed，source=wecom 或具有 external_id 的节点由通用更新/删除接口返回 409。归属列表和 PUT 回执增加 source（manual/wecom/mixed）；DELETE 只撤销手工贡献，mixed 保留企微关系，pure wecom 返回 409。权限维持 org:manage。现有 `/admin/wecom` 及 `/admin/wecom/sync` 提供同步状态和立即同步，不增加同步计划配置。

## 企业编码只读展示

TenantView 与 tenant_view 映射现有 tenants.code（string/null），用于当前企业、管理详情、列表和创建/更新回执。原有成员读取及管理写入授权保持一致；TenantUpdate 不提供编码修改字段，无数据库迁移。

知识库 HTTP 创建入口按应用职责隔离：普通入口完成身份与成员校验后抛出 Forbidden，不调用建库服务；管理入口固定 enterprise 归属并执行现有企业知识库管理权限检查。领域建库服务保留历史个人库与内部装配兼容性，客户端不能通过普通入口创建个人库。文档上传、分块、FAQ、Wiki 等接口继续按资源维护权限逐请求授权。

## 知识库文档目录

`GET /knowledge/bases/{kb_id}/folders` 返回目录树和文档计数，`POST` 接收 `{path}` 并创建持久目录，`PUT` 重命名目录和下级路径。文档上传 `POST /knowledge/bases/{kb_id}/documents` 接受 multipart `folder_path`。旧客户端也可在 `filename` 传递相对目录和文件名。企业管理路径在租户 ID 后增加 `/admin`，使用相同的文档维护授权。
