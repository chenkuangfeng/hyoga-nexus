# 模型服务、版本和凭据

`models/provider_settings.py` 提供模型设置应用服务；持久化按领域组织于 `persistence/models/`，通过原 `nexus_platform.persistence.models` 路径导出。`model_providers` 表保存空间与可选用户归属，`provider_models` 关联既有不可变模型版本，`model_defaults` 按空间和用户/空间范围保存默认。

`provider_credentials` 保存与凭据引用和供应商绑定的认证密文；密文内绑定凭据 ID，防止跨引用替换。部署端在 `configs/nexus.toml` 的 `[security].credential_encryption_key` 配置主密钥，不存入数据库。worker 使用 StoredCredentialResolver，部署凭据（`[model_credentials]`）继续走原解析器。

修改 API 地址必须提供新 Key，产生新的凭据引用与模型版本；旧版本保留原地址和原凭据。同一地址替换 Key 属于轮换，已有版本下一次解析使用新值；已经取得凭据并发出的请求不会被撤回。停用在下一次授权/模型回合生效，不声称能终止供应商已经接收的请求。

权限在设置查询/修改、Agent 创建与发布、Session/Run 创建、worker 准备与每次模型回合检查。模型设置之外的旧模型编辑接口拒绝操作受管理模型或引用其加密凭据，避免旁路。

新接入的企业服务商及首个模型在同一 `models:manage` 授权事务内保存。失败时一并回滚服务商、加密凭据、模型档案及审计。

追加模型版本时沿用上一版本的模型选项。模型设置界面为对话模型提供思考强度选择；显式提交空字符串思考强度会清除该选项，使用服务商默认设置。

企业模型编辑接入与追加版本在同一事务执行。地址变化要求替换 Key。新接入只关联当前模型，旧接入及凭据继续供引用历史版本的执行解析。企业模型目录的删除操作先检查智能体、知识库与记忆设置的当前引用，只返回分类计数。

企业模型复制从当前版本读取模型类型、上游模型 ID 和选项，在同一服务商锁内创建新档案及第一个版本，并记录 `provider.model_copied`。副本共享服务商凭据引用，默认值和已发布智能体维持原有绑定。展示名保存在版本选项中，历史档案用上游模型 ID 作为展示名。

## 企业模型发现

企业模型发现复用 provider_settings.context/provider_access 的模型管理授权和加密凭据。地址未变可读取当前企业共享供应商的已存 Key，修改地址必须提供替换 Key；不允许企业发现接口读取个人或其他企业供应商。审计 provider.models_discovered 只记录目标，不记录 Key、地址或返回目录；发现本身不保存模型及供应商草稿。
