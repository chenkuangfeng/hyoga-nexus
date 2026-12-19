# 知识库共享、目录与沙箱产物

## 知识库共享（shared_spaces/kb_shares）

`knowledge_base_shares` 记录库共享到共享空间的级别；`kb_shares.shared_levels` 按「共享级别、成员空间在共享空间的角色、本人在本空间的角色上限」取最小得到每个库的有效级别，`knowledge/access.py` 的 `can_read` 与 `readable_bases` 把它并入读取判定（与租户级 `resource_grants` 并列）。写入、设置与共享管理仍只属于所属空间，并按归属区分（见下一段）。有效级别规则与智能体共享共用 `agent_shares.effective_level`。

知识库按归属区分写权限。`knowledge_bases.ownership` 为 `personal` 或 `enterprise`。`knowledge/access.py` 提供三级判断：管理（设置、置顶、共享、维护人员）`can_manage`——个人库为创建者，企业库为 `enterprise_kbs:manage` 的持有者；内容维护（文档、分块、问答、标签、目录、Wiki、重建）`can_maintain`——管理者加上企业库在 `knowledge_base_maintainers` 中指定的知识库管理员；治理（删除、转为企业库）`can_govern`——管理者加上空间 owner、admin。对应的取库函数为 `manageable_base`、`maintainable_base`、`governable_base`。`base_view` 返回 `ownership`、`owned_by_me`、`can_manage`、`can_maintain`、`can_govern`，`can_edit` 等同 `can_maintain`，供沿用的 WeKnora 页面使用。`knowledge/ownership.py` 管理知识库管理员（只用于企业库，须是有效成员）与个人库转为企业库（只限 owner、admin）。管理入口位于 `apps/api/.../http/admin_resources.py`：`POST /tenants/{id}/admin/knowledge/bases` 创建企业库，`/admin/knowledge/bases/{kb}/maintainers` 增删查知识库管理员，`/admin/knowledge/bases/{kb}/convert-to-enterprise` 与 `/admin/agents/{agent}/convert-to-enterprise` 转换归属。

## 向量库注册（knowledge/stores）

`knowledge/stores.py` 管理空间向量库注册。创建前先校验管理员角色、能力目录、网络出口策略、名称与配置边界，并按 WeKnora `ExistsByEndpointAndIndex` 的规则拒绝同引擎同端点且同索引身份的重复项；端点只比较主机、端口与路径，去掉凭据和查询串，索引身份按引擎取 PostgreSQL `schema`、Qdrant/Milvus `collection_prefix` 或 Elasticsearch `index_prefix`。API 在写入前打开索引并执行 `ping`，失败返回 422 `invalid_configuration` 且不落库。创建后引擎、连接和索引配置不可变，更新接口只修改名称；列表继续按记录 ID 绑定加密密钥并脱敏回传。企业配置仍受 `allow_tenant_local_stores` 与公网地址策略约束，被知识库引用的记录不能删除。

## 沙箱产物（artifacts）

`artifacts/service.py` 在 Run 结束时登记沙箱 `/outputs` 下的文件：先在事务外流式复制并计算 `sha256`（`O_NOFOLLOW`，只收普通文件，复制中超限即放弃），再在一个事务里写 `artifacts` 行、`artifacts.registered` 事件与审计；上限与跳过原因见 `docs/architecture.md` 沙箱部分。读取与删除一律经会话授权：会话所有者或空间 owner / admin，其余按「不存在」处理。下载前再次确认副本位于产物根目录内、不是符号链接，副本缺失时报告不存在而不是出错。worker 侧入口是 `nexus_worker.artifacts.register_outputs`，在 Run 收尾调用且从不抛出，失败只记日志。

## 知识库文档目录

`knowledge_folders` 保存显式目录，目录查询合并记录、文档路径和隐式父级。新建与重命名需要内容维护权。同名文件的版本和内容去重按目录计算。上传提交阶段重新校验权限和重复内容，原文件仍用 UUID 组成对象键。

## 可恢复的会话永久删除

所有者确认后可停止任务并删除会话及全部产物，使用持久 `deleting` 状态、有效租约等待、文件锁与后台重试；关联记录、独立长期记忆和共享目录的边界见 [会话删除](../session-deletion.md)。

IM 五平台个人绑定与统一会话见 [IM 渠道说明](../im-channels.md)。
