# 权限、授权与审批

**身份**：`Principal` 由认证适配器提供（`issuer + subject`）。首次访问映射为本地用户；禁用用户拒绝访问。开发模式使用固定单一主体，不信任请求头中的用户标识。

**空间与成员**：Tenant 是资源所属范围（参考 WeKnora Tenant）。`MembershipRecord` 保存角色；非成员返回 404，角色不足返回 403。

**组织与空间绑定**：组织是一棵树（集团为根，子公司与部门为节点，层级不限）。人员就是 `users`，可属于多个节点，其中只有一个主节点。平台管理员（`users.is_platform_admin`）管理树、人员与空间绑定。空间绑定到节点后，空间成员可以看到该节点的子树与去重后的人员；人员不会因此成为空间成员，加入须由空间管理员从绑定子树中显式选人（`members:manage`）。组织侧审计写入 `org_audit_records`，因为组织可以不绑定任何空间。

**资源归属**：智能体与知识库分为个人与企业两种归属，由创建入口决定（工作台创建个人资源，`/tenants/{id}/admin/...` 创建企业资源）。个人资源只由创建者维护；企业智能体只由持有 `enterprise_agents:manage` 的成员维护，企业知识库由持有 `enterprise_kbs:manage` 的成员管理，并可指定知识库管理员维护内容（`knowledge_base_maintainers`）。角色分配与共享只授予使用权（`view`、`run`）。空间 owner、admin 对个人资源只有治理权：查看、归档或删除、转为企业资源。企业智能体不能绑定个人知识库，个人智能体只能绑定创建者本人的个人知识库与企业知识库。

**企业即租户**：租户只有企业（`enterprise`）与保留的系统租户（`system`）两种；自助注册即创建一家企业，注册人为 owner，企业名称与编码不填时自动生成。企业元数据返回真实可空编码，管理端只读展示与复制；基本信息编辑不修改编码。一个账号可属于多家企业，登录默认进入上次使用的企业，否则进入最早加入的企业。

**部门与成员授权**：智能体可分配给部门（可含下级）与成员，只授予使用权；知识库可设为 `scoped`，由部门与成员受众读取。按检查时的组织关系判断。他人可用的智能体只能绑定其使用者都能读取的知识库：`tenant` 库总可以；`scoped` 库要求智能体的使用者正好是被库受众覆盖的部门与成员受众（有角色授权或共享空间共享时不行）；收窄库会让已绑定的智能体失效时拒绝（`kb_in_use`）。

**用量与配额**（`usage/service.py`）：Run 结束时把其 `model.completed` 事件中的用量按日加入 `usage_ledger`；企业、部门（含下级成员）、成员可设月度 Token 上限（输入加输出），提交 Run 时超限返回 429 `quota_exhausted`。

**数据治理**（`governance/retention.py`）：设置了 `retention_days` 的企业，超期且没有进行中 Run 的会话由 worker 清除内容（消息、Run 事件、产物），会话保留为 `purged` 空壳；审计记录可按日期导出为带哈希链的 JSON Lines（`audit:read`）。

**企业策略**（`enterprise_policies`，`tenants/policies.py`）：只收紧平台已有的检查，缺省行即默认值。`self_build_agents`（`all` / `org_units` / `none`，owner、admin 不受限，viewer 不能自建）决定谁能创建个人智能体；`personal_models`（默认关闭）决定成员能否使用个人模型与 Key，关闭后下一次选择或执行即被拒绝；`external_sharing`（默认关闭）决定能否共享到含其他企业的共享空间；`personal_wecom_channels`、`personal_external_channels` 供 IM 渠道使用；`retention_days` 供数据治理使用。读取接口 `GET /tenants/{id}/admin/policy` 对全体成员开放，修改 `PATCH` 需要 `policy:manage`。

**部门批量角色分配**：成员管理与角色管理权限同时满足，且目标角色 menus/apis 为操作者有效授权的子集时，才可给启用部门的直接活跃非 owner 成员批量分配；与单成员分配共用授予范围校验。操作在企业锁与同一事务中完成，已有分配跳过，不含下级与未来成员；页面额外通过组织管理权限读取完整部门路径。

**内置角色**：每家企业创建时写入 `security_admin`（`policy:manage`、`tools:manage`、`audit:read`）与 `auditor`（`audit:read`），`tenant_roles.builtin` 为真，可以分配，不能改授权。`policy:manage`、`audit:read_content` 属于治理权限，admin 默认不持有。

**知识库可见范围**：`knowledge_bases.visibility` 为 `private` 或 `tenant`。新建个人库默认 `private`（只有创建者与 owner、admin 可读），新建企业库默认 `tenant`；企业库设为 `private` 时只有管理者、知识库管理员与 owner、admin 可读。他人可用的智能体（企业智能体、有角色授权或共享空间共享的个人智能体）只能绑定 `tenant` 库，发布、分配与共享时检查；被这类智能体绑定或已共享到共享空间的库不能改为 `private`（`kb_in_use`）；只有 `tenant` 库能共享到共享空间。

**三类授权严格分离**：

| 类型 | 含义 | 范围 |
|---|---|---|
| ResourceGrant | 空间之间显式共享资源 | 资源层 |
| ActionGrant | 用户对某类动作的可记忆授权，绑定 session 或 automation 作用域、配置哈希、风险等级、过期与撤销 | 动作层（表 `action_grants`） |
| ActionApproval | 单次审批决定 | 单个调用 |

Tenant 角色与资源共享不能替代 ActionGrant 或审批。共享智能体不扩大其底层资源的权限。

**执行时复核**：每次工具调用、检索和资源读取都重新查询成员、资源状态、绑定与授权。撤权在下一次调用时生效。

**审批流程**：高风险调用生成 `approval.requested`，进入 `waiting_approval`；决定后经 `approval.resolved` 继续或拒绝；决定与依据写入审计。

**会话放行**：审批时可选「本会话允许」，在 `action_grants` 写入 `scope='session'` 的 ActionGrant，绑定会话、智能体版本和工具名。`destructive` 工具和参数守卫触发的审批不能放行；放行在每次调用时查询，撤销立即生效。接口 `GET/DELETE /api/v1/tenants/{tenant_id}/native/sessions/{session_id}/tool-grants`，只允许会话所有者访问；对话页顶栏列出已放行的工具并可撤销。

**危险命令检测**：作为审批触发条件，不作为唯一防线；检测结果与授权共同决定。

**审计**：工具调用、授权判断、审批、模型请求与资源访问都写入审计，包括主体、空间、Run、结果状态与时间。秘密不进入审计与事件。

## 参考实现

WeKnora `approval/`（gate、grants，会话级授权）、`types/agent_grant.go`（授权与配置哈希绑定）、`application/service/agent_share_scope.go`（共享智能体不扩大底层资源）；Hermes `tools/approval.py`（危险命令检测）；Octop `agents/security/`（`policy_store.py` 全局安全策略、`hitl_session.py` 会话内放行且不跳过追问、`tool_guard_rules.py` 工具守卫规则）。

WeKnora（Tenant、Session 忙碌控制、`suspend.go`、`approval/`、`agent_grant.go`）；Hermes Agent（`tools/approval.py`）；Octop（`infra/db/lease.py` 同行租约、`agents/middleware/token_quota.py` 用户 Token 额度、`agents/experts/publish.py` 专家共享）。队列使用 PostgreSQL Outbox，不参考 Redis 实现。
