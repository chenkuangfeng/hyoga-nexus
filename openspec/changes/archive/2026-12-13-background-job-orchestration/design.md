# 设计

## 数据模型

`background_jobs` 是 Run 之外后台作业的调度事实源。字段包括：

- `kind`、`lane`、`priority`、`dedupe_key`、`payload`；
- `state`：`pending`、`running`、`succeeded`、`failed`、`cancelled`；
- `run_at`、`attempts`、`max_attempts`、`last_error`；
- `lease_owner`、`lease_until`、`heartbeat_at`；
- `cancellation_requested_at`、`started_at`、`finished_at`、`created_at`、`updated_at`；
- 可空的 `tenant_id` 与 `resource_kind/resource_id`，用于权限过滤、资源跳转和诊断。

`dedupe_key` 只约束 `pending/running` 的作业；终态作业保留历史，同一业务对象可在之后再次入队。
入队与业务写入在同一事务内完成。handler 必须幂等，重复投递不得重复产生草稿、索引行或可见结果。
重复触发仍处于 `pending` 的同一 Job 时以最新 `run_at` 为准：批量上传会继续顺延防抖时间，手工重建则可把
同一待执行 Job 提前，不会创建第二行。

## 调度与并发

worker 分为三个角色：

- `run`：只领取 Run Outbox；
- `background`：只运行统一后台调度器与必需 supervisor；
- `all`：两者都在同一进程内运行，供 embedded 和小规模部署使用。

后台调度器按 lane 独立计数，每个 lane 从 `pending` 或租约过期的 `running` 作业中领取。领取时原子更新为
`running`、写入 owner/lease/heartbeat 并增加尝试次数；执行期间每 `heartbeat_seconds` 续租。完成后只允许当前
租约持有者写入终态或重试。租约过期的运行中作业重新变为可领取，业务 handler 依赖领域断点和幂等键恢复。

lane 轮转按固定顺序扫描，每个 lane 受自己的并发上限约束；一个 lane 阻塞不会阻止其他 lane。默认配置：

```toml
[background]
knowledge_concurrency = 2
wiki_concurrency = 1
graph_concurrency = 1
memory_concurrency = 1
maintenance_concurrency = 1
delivery_concurrency = 2
automation_concurrency = 1
lease_seconds = 60
heartbeat_seconds = 20
poll_interval_seconds = 1
```

`[knowledge].index_concurrency` 作为旧配置兼容来源：仅在 `[background].knowledge_concurrency` 未设置时生效。
`[deployment].background_concurrency` 不再决定后台作业并发；embedded 模式使用同一份 `[background]` 配置。

## 知识库触发链

1. 上传或重建文档版本时入队唯一 `knowledge.index`，资源指向版本。
2. 索引 handler 完成解析、分块、向量/关键词写入并激活版本；随后在同一提交后入队：
   - `knowledge.enrich`（启用摘要、问题、标签或 profile 时）；
   - `knowledge.wiki.synthesize`（Wiki 启用时）。
3. 索引成功后检查该知识库是否仍有 `pending/running` 索引作业或未完成版本；批次清空后才确保唯一
   `knowledge.graph.build`。已有 pending 构建时只顺延 `run_at`，不创建第二个构建。
4. Wiki 合成或人工编辑写入页面后入队 `knowledge.wiki.index`；FAQ 写入后入队 `knowledge.faq.index`。
5. 删除文档/知识库时入队清理、Wiki 撤回和 GraphRAG 重建。清理 handler 删除领域行后，关联 Job 由外键级联或
   资源不存在时安全结束。

领域表继续记录 `KnowledgeJobRecord`、`GraphBuildRecord`、`WikiPageRecord.index_state` 和
`FaqEntryRecord.index_state`。通用 Job 只负责调度；监控以 `background_jobs` 为准，知识库页面仍读取领域状态。

## 取消语义

- `pending`：直接改为 `cancelled`，不再领取。
- `running`：写 `cancellation_requested_at`，保留当前租约；handler 在安全等待点查询取消请求并停止。
- 知识库索引/增强/Wiki 合成同时把对应 `KnowledgeJobRecord` 标为取消，使领域状态机在下一阶段检查时退出。
- GraphRAG 取消同时把 `GraphBuildRecord` 置为 `cancelled`，构建内部的阶段检查和终态清理负责释放部分产物。
- 技能安装取消把版本置为失败 `install_stopped`，与现有停止入口一致。
- 其它 handler 在批次项之间检查取消；不能安全中断的单个外部调用允许完成，但后续不再推进。
- 不允许 API 直接把运行中 Job 伪造成完成；进程崩溃后的租约接管必须继续尊重取消请求。

## 管理 API 与页面

新增租户管理员接口：

- `GET /api/v1/tenants/{tenant_id}/admin/jobs?state=&kind=&lane=&offset=&limit=`
- `GET /api/v1/tenants/{tenant_id}/admin/jobs/{job_id}`
- `POST /api/v1/tenants/{tenant_id}/admin/jobs/{job_id}/cancel`

仅 `owner/admin` 可访问，服务端用 `require_membership(..., roles=ADMIN_ROLES)`，前端隐藏按钮不构成授权。
列表只返回当前租户的 Job；payload 只包含 ID、计数等诊断字段，并对常见敏感键做脱敏。列表项给出类型、lane、
状态、资源、尝试次数、创建/开始/结束时间、错误、是否可取消。详情显示脱敏 payload 与时间线。

管理端在系统分组新增 `/jobs`，采用轻量表格与筛选器，支持刷新、查看详情和确认取消；窄屏可横向滚动。

## 失败与恢复

可重试异常按指数退避回到 `pending`，达到 `max_attempts` 后 `failed`。领域 handler 已自行记录的业务失败仍保留
领域错误；通用 Job 记录稳定摘要，不保存模型输出或秘密。worker 正常停止时不再领取新 Job，等待在途作业到
`stop_timeout`；未完成作业的租约到期后由其他 worker 接管。取消请求不会因进程重启而丢失。

## 兼容与迁移

新增 Alembic 迁移创建表和索引，不改写现有表。上线后由 producer 扫描既有待处理领域行并补入
`background_jobs`，因此旧部署中尚未完成的索引、图谱、记忆或投递工作不会丢失。旧测试可继续直接调用领域
`run_due`；生产 worker 不再调用这些旧 tick，避免双重执行。
