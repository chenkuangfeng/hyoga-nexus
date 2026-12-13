# hyoga-nexus-knowledge

知识库的纯领域逻辑：解析、分块、检索融合、证据登记与引用、向量引擎端口及实现、存储后端、能力目录。
不依赖 SQLAlchemy 与平台包；持久化、授权、作业与接口在 `packages/platform/src/nexus_platform/knowledge` 和 `apps/api`。

## 模块

| 目录 | 内容 |
| --- | --- |
| `capabilities.py` | 能力目录：WeKnora 知识库全部功能逐项标注已实现或待实现及阶段，`verified` 标注是否经过真实环境验证 |
| `ingest/` | `parse`（文本、Markdown、CSV、JSON、文本型 PDF）、`chunk`（段内定长重叠，保留页码与标题路径） |
| `index/` | `VectorIndex` 端口；引擎 `sqlite`（已测试）、`postgres`、`qdrant`、`elasticsearch`、`milvus`（已实现，未经真实环境验证）；`schemas` 为设置页表单字段，PostgreSQL/Milvus 的用户名与密码分别配置 |
| `retrieval/fuse.py` | 关键词与向量的加权 RRF 融合 |
| `evidence/` | 每个 Run 的 `[ID:n]` 证据登记与引用校验 |
| `providers/blob.py`、`providers/storage_specs.py` | 原文件存储后端（`local`、MinIO、COS、TOS、S3、OSS、KS3、OBS）与提供方字段目录、条件校验 |
| `text.py` | 关键词通道的 CJK 二元分词 |
| `graph/` | 占位，GraphRAG 与图谱见 K2 |

## 使用要点

- 引擎在导入 `nexus_knowledge.index` 时注册并同时标记能力目录；存储提供方在导入 `nexus_knowledge.providers` 时标记，远程提供方因缺少真实环境标记为未验证。
- 存储键始终相对于 `path_prefix`；本地后端拒绝绝对路径与 `..`，远程后端通过 `asyncio.to_thread` 调用同步 SDK。
- 每个引擎的两个检索方法都必须接收 `Scope`（版本 ID）并在引擎内过滤，空范围直接返回空；这是 Pre-Filter 的一部分。
- 未实现的功能通过 `capabilities.require_available` 以 `CapabilityPlanned` 拒绝（API 返回 422 `capability_planned`）。

提案与进度：`openspec/changes/2026-11-06-knowledge-base`；文档：[requirements](docs/requirements.md)、[design](docs/design.md)；评估：`evals/knowledge`。

## 微软 GraphRAG

使用 Python 3.11–3.13 安装 Nexus，默认包含微软 GraphRAG。

```sh
uv sync --locked
```

新建文档知识库，在「索引与检索策略」选择 Microsoft GraphRAG 并配置抽取模型和构建缓存，在「模型配置」选择 Embedding 模型。产物语言、构建并发、抽取批次大小、单次输出上限和 GraphRAG 思考强度统一在 `configs/nexus.toml` 的 `[knowledge]` 中配置，知识库表单不再保存这些参数。`graph_language` 默认简体中文，实体描述、关系描述、描述摘要和社区报告使用该语言；实体名称保留原文。`graph_reasoning_effort = "none"` 或 `"minimal"` 可只降低 GraphRAG 推理强度，不影响普通对话和智能体；`"auto"` 跟随模型 Profile。大型语料可通过 `[knowledge].graph_build_timeout_seconds` 调整整体构建超时（缺省 `7200` 秒，`0` 关闭），并通过 `graph_model_timeout_seconds` 调整单次模型/Embedding 请求超时（缺省 `300` 秒）。上传文档后，worker 构建图谱。知识库详情的「实体」页签显示节点关系图，左侧「状态」页展示任务、刷新与重新构建；点击任务可查看最近阶段进展。将库绑定到有知识库检索工具的智能体后，可以与其他可读知识库一起检索。引用打开来源文档。

索引产物使用 Parquet，向量使用 LanceDB，构建缓存可选本地 JSON、内存或关闭。API 和 worker 须共享 `[knowledge].data_dir/graphrag`，使用同一版本的依赖。本地部署无需 Cosmos DB。

文档新增、删除或内容修改会取消正在运行的旧图谱构建，并在最新内容可用后立即排队重建；连续修改只保留一个待构建任务。上传和重解析会等待新版本完成索引后再启动，删除文档或修改分段则立即启动。

图谱浏览按当前页签只读取所需 Parquet 表，并复用有界单表缓存；重建期间继续读取上一份就绪快照。若概览提示加载失败，可直接点击刷新重试，该状态不再被当作“尚无可用图谱”。


若图谱页提示构建产物缺失，先核对 API 与 worker 指向同一个物理目录，再重新构建。跨工作目录启动可在 `[knowledge].data_dir` 配置同一绝对路径。若状态为 `model_rate_limited`，先确认抽取模型的调用额度和频率限制；单次抽取或社区报告调用会在后台按 Native 限流策略退避重试，重试耗尽后再按任务退避重新调度。

若日志出现 `finish_reason=length`、`text_chars=0` 且 `reasoning_chars` 很大，说明推理模型把输出预算全部用于思考，构建会以 `model_output_exhausted` 失败。请为 GraphRAG 选择非推理抽取模型，或在模型配置中把思考强度设为 `none`/`minimal` 后重新构建。一次构建内首次模型调用失败后，剩余分片会快速失败，不再重复等待同一个错误。

Wiki 合成的输出上限、思考强度和输出耗尽重试统一在 `configs/nexus.toml` 的 `[knowledge]` 中配置：`wiki_max_tokens`
默认 4000，`wiki_reasoning_effort` 默认 `auto`，`wiki_retry_on_output_exhaustion` 默认开启，
`wiki_retry_reasoning_effort` 默认 `minimal`。耗尽响应会按配置以更低思考强度重试一次；仍失败则任务直接失败并提示
提高输出上限、降低思考强度或更换非推理合成模型，不会按相同参数反复重试。其他限流、超时和空响应错误继续沿用任务级退避。
