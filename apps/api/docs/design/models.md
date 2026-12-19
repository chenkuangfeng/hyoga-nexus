# 模型设置、调试与发现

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

POST /api/v1/tenants/{tenant_id}/admin/model-settings/discover-models 提供企业草稿模型发现，需要 models:manage。输入 base_url、protocol 和可选 api_key/provider_id；只允许本企业共享 Provider，未替换 Key 时地址必须与已存值一致。授权、解密和审计在短事务内完成，网络查询在事务外执行。返回 ok、models（模型 ID 数组）、truncated，失败附稳定 code/message，不返回供应商原始内容，不保存草稿或创建模型。
