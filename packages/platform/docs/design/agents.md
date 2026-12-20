# 智能体授权与个人技能

## 智能体授权

`agents/access.py` 按归属判断智能体权限。`agents.ownership` 为 `personal` 或 `enterprise`：个人智能体只有创建者（仍是有效成员时）能编辑、发布、管理；企业智能体只有持有 `enterprise_agents:manage` 的成员能维护（owner、admin 默认持有，可授予自定义角色），与创建者无关。`tenant_agent_grants` 按角色只授予使用权 `view`、`run`（迁移把旧的 `manage` 改为 `view` + `run`，`edit`、`publish` 改为 `view`）。owner、admin 能看到全部智能体，并对他人的个人智能体保留治理权（查看、归档、转为企业智能体），但不能编辑、发布或运行。无 `view` 的成员看不到智能体（返回 404），其他缺失权限返回 403。草稿只对维护者与 owner、admin 可见，其余成员只看到已发布版本。创建会话需要 `run`；修改草稿需要 `edit`；发布需要 `publish`。工作台入口 `POST /tenants/{id}/agents` 创建个人智能体（需 `agents:write`），管理入口 `POST /tenants/{id}/admin/agents` 创建企业智能体（需 `enterprise_agents:manage`），归属不由请求参数决定。绑定检查：企业智能体不能绑定个人知识库，个人智能体只能绑定创建者本人的个人知识库与企业知识库；转为企业智能体前须先转换其绑定的个人知识库。角色管理者只能授予自己持有的使用权，因此 owner、admin 不能把他人的个人智能体分配给别人。共享到共享空间需要维护权，列出与撤销共享另对 owner、admin 开放。

智能体绑定的工具、技能与知识库沿用已有的资源绑定（`ResourceBindingRecord`），使用时按智能体配置执行，不逐用户重新检查。每次提交 Run 时复核调用者的成员身份与该智能体的 `run` 权限（`runs/submission_access.py`），撤权后下一次提交被拒绝。

智能体状态为 `draft`、`published`、`archived`。`agents/service.py` 的 `archive_agent` 把智能体归档（软删除，需要 `agents:write` 与 `manage`）：列表、共享智能体列表与详情不再返回它；新建会话与提交 Run 返回 409，已排队的 Run 在准备阶段以 `agent_archived` 失败；已发布版本、绑定与会话消息保留。`copy_agent` 把草稿复制为调用者创建的新草稿，绑定与模型逐项重新授权，不复制版本、共享与授权。

`agents/generation.py` 定义智能体级生成参数 `budgets.generation`（`temperature` 0–2，`reasoning_effort` 为 `off/auto/minimal/low/medium/high/xhigh/max`），创建与修改草稿时校验。运行准备阶段 `merged_model_options` 以智能体值覆盖模型档案的同名选项：`auto` 沿用模型档案，`off` 移除思考参数；故障转移模型同样适用，上下文压缩的摘要模型不适用。

模型设置中的 `can_manage_tenant` 等 UI 标记、资源授权（`authz/resources.py`）仍按 owner/admin 判断，尚未迁移到目录权限。

## 个人技能的启用、预览与保存

`skills.agent_id` 保留来源。迁移 `e918c75d4a36` 添加 `skill_activations`，主键为技能 ID 和目标智能体 ID。无记录时仅来源智能体启用。用户与租户从技能记录确定，启用前校验本人所有权、目标所属空间及运行权限。在目标智能体锁内检查同名草稿和已有技能。归档、空间同名覆盖、撤权均阻止读取和历史引用。个人会话每次准备时重新计算当前目录，旧快照不会遮挡新增项。

以下路径均相对于 `/api/v1/tenants/{tenant_id}`。列表额外返回 `id` 和 `enabled_agent_ids`。以来源智能体过滤列表时保持原语义。

| 接口 | 约束 |
| --- | --- |
| `PUT /my-skills/{skill_id}/agents/{agent_id}` | 请求体为布尔字段 enabled。只改变本人可见性，不改变智能体绑定 |
| `GET /my-skill-drafts/{name}?agent_id=...` | 返回本人平台草稿的正文、附件与内容摘要 |
| `POST /my-skill-drafts/{name}/save?agent_id=...` | 提交草稿内容摘要 digest，预览可选。锁定草稿，检查来源智能体、保存权限、内容和版本基线，复用发布扫描与构建 |

Native 的 `/技能名` 只解析用户最新输入的首个词，要求技能组、加载权限及用户和模型调用标志均允许。正文以参考资料参与上下文，并记录版本依赖。启用搜索时精简目录最多展示五项。升级先执行数据库迁移再部署应用。回退先停止新写入并回退应用，删除启用表会丢失跨智能体启用和来源停用记录，保留技能和版本。

### 智能体 Codex 配置

`agents.codex` 校验 `budgets.codex`，接受 `mode=original|custom`，新建禁止提交运行限制，编辑和复制时保留已有值，拒绝 `instruction_mode`。`runs.runtime_policy.resolve` 将模式复制进运行快照。新建默认 `original`；默认模式仅剔除系统提示词，定制模式要求非空提示词。两者均保留平台绑定。启动超时允许 1–120 秒，严格隔离只允许开启，命令联网只允许关闭，省略时继承部署。升级迁移为已有版本写入模式并删除旧键。
