# 租户、角色、组织与企业治理

系统租户与内置资源：`nexus_platform/system.py` 在 API 与 worker 启动时幂等创建保留的系统租户（`kind = 'system'`，固定 id，保留用户不可登录）并把 `BUILTIN_TOOL_NAMES` 登记其名下；内置技能由平台管理员导入同一租户。`authorize_resource` 对 `skill` 与 `tool` 且源租户为系统租户的资源放行（校验登记行存在、生效、本空间未停用），不要求授权行；调用未指明来源、本空间也没有自己的登记时同样回落到系统租户。智能体草稿绑定在本空间没有自己的登记时把来源归一为系统租户（外键要求绑定指向已登记资源），本空间自己的登记优先并保持来源。`tenant_builtin_disabled` 记录空间对内置资源的停用，目录、发布校验与调用授权三处读取；已发布的智能体版本的绑定保留，但调用被授权拒绝。系统租户不出现在租户列表、成员、平台汇总与空间选择中（没有成员即不可选，平台管理员列表与计数显式排除）。

## 租户与身份

平台的组织单位统一称为 Tenant（表 `tenants`，成员关系 `tenant_memberships`，API 路径 `/api/v1/tenants/...`）。迁移 `f3a7c1e2b9d4` 完成从 Workspace 的重命名：表、`*_workspace_id` 列及索引/唯一约束名均改为 tenant。SQLite 通过 `ALTER TABLE ... RENAME COLUMN` 与重建约束完成，并已通过升级、回退、再升级的回归测试；PostgreSQL 的约束和索引重命名 DO 块尚未在目标环境验证。

用户与外部身份分离：`users` 只保存平台内部用户与显示名；`user_identities(provider, scope, external_id)` 保存每个外部登录身份（Web/OIDC、企业微信、微信、QQ 等）。`scope` 为空串表示提供方没有租户级 ID，企业微信等需要按企业隔离时使用企业 ID。`identity/service.py` 的 `resolve_user` 按 (provider, scope, external_id) 解析或首次创建用户；`principal_for_user` 为已存在的内部用户选取一个可回解析的外部身份，供执行上下文复核授权。

成员状态位于 `tenant_memberships.status`（`active`、`suspended`、`revoked`），`suspended_at` 记录最近一次停用时间。`tenants/service.py` 的成员状态写入先锁企业、验证 `members:manage` 和 owner 边界，再记录 `tenant.member_status_changed`；至少保留一名 active owner。停用不删部门、资源或历史，身份与资源授权仍通过 `membership_is_active` 拒绝 suspended。邀请/申请接受与手工添加拒绝隐式恢复；企微登录保留人工停用，目录离职/移出范围仍撤销成员关系。

## 租户角色

`tenants/roles.py` 管理租户自定义角色。角色是菜单键（`authz/catalog.py` 中的 `MENUS`）与后台 API 权限键（`API_PERMISSIONS`）的集合，只能引用目录内的键，否则返回 422。表：`tenant_roles`、`tenant_role_menu_grants`、`tenant_role_api_grants`、`tenant_user_roles`（迁移 `a6c2d8e4f1b7`）。`tenant_user_roles` 用复合外键保证成员与角色属于同一租户。

有效权限为成员的全部角色授权并集；owner 与 admin 隐式拥有完整目录。非活跃成员没有任何权限。管理角色需要 `roles:manage`，且只能授予操作者自己拥有的菜单与 API 权限，防止越权。API 位于 `/api/v1/tenants/{id}/roles`、`/members/{id}/roles/{role}`、`/me/permissions`、`/role-assignments` 与 `/agent-grants`（后两者供管理界面回显）。

成员管理、模型配置与凭据、工具启用、审计查询分别要求 `members:manage`、`models:manage`、`tools:manage`、`audit:read`（owner/admin 隐式拥有）。创建个人智能体需要 `agents:write`，创建企业智能体与企业知识库分别需要 `enterprise_agents:manage`、`enterprise_kbs:manage`（owner、admin 默认持有）。

## 组织与人员

表：`org_units`（节点，`root_id` 指向所在树的根，`parent_id` 为空表示根）、`user_org_units`（人员与节点，`is_primary` 在每个用户上最多一个为真，由部分唯一索引保证）、`tenant_org_bindings`（空间与节点的多对多绑定，绑定覆盖节点子树）、`org_audit_records`（组织侧审计，`root_id` 不设外键，历史不随树消失）。迁移 `d1f5b8c2a9e4`；`users.is_platform_admin` 默认为假，由 `nexus_api.cli set-platform-admin` 设置。

服务位于 `orgs/service.py`。树的结构性修改在事务内锁定整棵树；移动节点时拒绝移入自身子树，并要求同一棵树内移动。主节点切换在同一事务中完成。删除节点要求没有子节点、人员和绑定。

空间视图按绑定节点的子树读取节点结构，并按用户去重列出人员。加入空间的接口只接受绑定子树内的人员，并需要 `members:manage`；owner 不能经此途径创建。组织管理接口只接受平台管理员，不使用租户角色，因此也不受空间的角色升级检查约束。

企业注册与归属：`auth/accounts.register` 一律创建企业（`space_kind` 只为兼容旧客户端而接受），企业编码缺省为随机生成；迁移把残留的个人空间原地改为企业并收紧 `tenants.kind`。`tenants/policies.py` 读写 `enterprise_policies` 并提供 `require_self_build`、`personal_models_allowed`、`require_external_sharing`，分别接在 `agents/service.create_agent`（个人智能体）、`models/provider_settings`（`provider_access` 与个人供应商创建）和两种共享入口上。`tenants/builtin_roles.py` 在 `create_tenant`、注册与默认企业引导时写入内置角色，`roles.update_role_grants` 拒绝修改内置角色。`knowledge/access.py` 的 `visible_in_space` 按 `visibility` 判断本企业成员的读取；`agents/service.py` 的 `check_binding_scope`、`agents_exposing_base` 保证他人可用的智能体只绑定 `tenant` 库。管理接口仅在当前企业授权范围内可用。

企业服务：`wecom/`（`client.py` 协议、`crypto.py` 回调验签与 AES、`service.py` 应用配置、免登与扫码、通讯录同步、回调；HTTP 实现在 `nexus_connectors.wecom`）；`channels/service.py`（渠道创建规则、审核、策略收紧、入站转 Run、回复、租约；微信 iLink 客户端在 `nexus_connectors.wechat`）；`authz/audiences.py`（部门与成员受众）；`usage/service.py`（用量账本、报表与月度上限，提交 Run 时经 `SubmissionAccess.require_usage_quota` 检查）；`governance/retention.py`（保留期清理与审计导出）。worker 新增 `wecom_sync.py`、`channels.py`（回复发送、微信长轮询）以及用量记录与保留清理的空闲任务。

### 部门批量角色分配的授权边界

`tenants.membership.assign_role_to_unit` 在同一事务和企业锁内要求 `members:manage` 与 `roles:manage`，通过 `tenants.roles.require_grantable_role` 校验同企业角色及权限子集。单成员分配复用该校验助手，避免批量路径绕过既有授予范围约束。校验完成前不写入任何分配；启用部门的直接活跃非 owner 成员参与，已有分配跳过，不展开子树、不创建随组织变动继承的绑定，保留批量审计与 assigned/skipped 返回形状。

## 企微组织归属来源

`orgs.service.sync_managed` 把 source=wecom 或具有 external_id 的节点视为同步管理；更新/删除接口在企业锁内返回 Conflict，启用节点下仍可创建手工子部门。迁移 `a03b51d982ef` 为 user_org_units 增加 manual/wecom/mixed 来源，按现有 wecom_members.department_ids 精确回填企微来源，其余保守保留 manual。手工增加已有企微关联升为 mixed，删除 mixed 只去掉手工贡献；企微对账做相反的来源维护。主部门标记独立于来源，重复添加不会清掉原主部门。目录落库和手工组织写入复用企业锁与事务。现有数据无法追溯同一关联曾否被人工额外确认，回填以当前通讯录匹配结果为准。
