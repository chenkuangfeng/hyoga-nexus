# 自动抓取、去重、召回与外部提供方

## 去重与维护

- 近似重复：提议时与同类型条目的分词 Jaccard ≥ 0.6，在草稿 `annotations.similar` 上标注，照常创建草稿。
- 整理（`consolidate.py`）：同类型条目两两比较，Jaccard 超过阈值（后台 0.45，手动 0.3）的用并查集聚成簇（每簇最多 6 条，后台每次最多 3 簇，手动 8 簇），由模型判断是否同一件事并给出合并内容与保留条目；`service.propose_merge()` 生成合并草稿：对保留条目的编辑草稿（`origin='background'`），`annotations.merge.archive` 列出发布时归档的条目及其版本。发布时任一条目版本已变化即冲突；已在待审合并草稿中的条目不再参与整理。参考 octop-memory `consolidate.py`、WeKnora `consolidate.go`。
- 久未使用：没有有效期、且 45 天内未使用（或未发布更新）的条目，在索引排序中重要度减 1。

## 语义与主动召回

- `semantic.py`：余弦、最近邻（阈值 0.5，最多 25 条）、倒数名次融合（k=60）、嵌入文本（"主题：正文"）。向量在应用内与本人的向量比较，不依赖向量服务。
- `search()` 可接收向量排名，与关键词排名融合；只出现在向量通道的条目也必须是可用条目。
- `recall()`：自动逐轮召回默认关闭；Agent 显式开启后，按本轮用户消息检索最多 5 条、600 字，并用 `<user_memory source="recall">` 包裹。默认由模型按需调用 `search_memory`，再调用 `read_memory` 获取完整条目。
- 抽取器可返回 `ExtractorReply(actions, usage)`，平台把用量写入抓取任务。

## 兴趣与外部提供方

- `interest` 类型只由主题计数产生（平台 `memory/interests.py`），抽取模型不能直接新增；条目只进索引，参与每轮召回。
- 外部记忆提供方的端口 `MemoryProviderPort` 在 `nexus_core.runtime.memory`；提供方只能经 `ctx.propose` 写入草稿。

## 自动抓取规则（`capture.py`）

- 来源：`select_sources()` 只把用户本人写的消息作为来源（`role='user'` 且来源属于 `USER_ORIGINS`：起始消息、`user_input`、`user_steer`）；运行时补发的 `user` 消息（`origin='runtime'`）和工具消息排除，助手文字只作只读上下文。参考 WeKnora `collectSessionSegments`。
- 相关条目：`rank_related()` 按与用户消息的分词重合度挑选最多 15 条已发布条目，不足时按最近更新补齐；抽取输出用编号 `target` 引用其中一条来生成编辑草稿。
- 校验：`validate_actions()` 要求自动抓取的每一项带 1–3 条原文证据，引用规范化后必须出现在对应的来源消息中；重要度 ≤2 且置信度 low 的项只计数不建草稿；单次最多保留 8 项。参考 octop-memory `check_evidence`。
- 抽取提示在 worker（`apps/worker/src/nexus_worker/memory_capture.py`）中，包含"不该保存"清单（参考 hermes-agent `_DO_NOT_CAPTURE_BLOCK`），关键句由测试锁定。

### Agent 提炼配置

自动提炼开关、可选的提炼模型（`capture_model_id`）和容量策略保存在 `AgentRecord.budgets.memory` 中。Run 完成时，抓取队列依据来源 Run 的 `config_snapshot` 决定是否排队、使用 Agent 主模型还是覆盖模型；写入阶段也按同一快照的容量策略执行。旧 Agent 未保存这些字段时暂时回退到 `memory_capture_settings`，个人 Agent 编辑器会将旧成员配置作为首次迁移默认值写入 Agent 配置。空间管理员的长期记忆开关与写入模式仍可阻止自动抓取。
