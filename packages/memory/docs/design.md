# 记忆包设计

## 职责与边界

- 规则：草稿只能由所有者审核发布；发布、编辑、恢复都追加版本，不改写历史；归档只隐藏条目，不删除来源。
- 提议：`propose()` 先经 `text.screen` 拒绝威胁、脱敏敏感值，再做指纹去重、墓碑检查、预算检查与编辑基线检查；拒绝与重复是结果而非异常，模型据此调整。纠正提议需附可验证的用户原话证据。
- 事实身份：提议可保存主体、属性、范围和意图。只有明确指定条目及版本，或 `correct` 意图携带证据且完整事实键唯一匹配时才转为编辑草稿；主题匹配、内容包含和语义相似只用于去重或候选提示，不会静默覆盖。与条目重合度 ≥ 0.3 且只有一方含否定词时，在 `annotations.conflict` 标注。
- 草稿元数据：主题、事实身份（主体/属性/范围）、更新意图、重要度（1–5）、置信度、有效期、原文证据。发布时将事实身份保存到条目；拒绝时墓碑记录主题，供抽取提示列出"用户拒绝过的主题"。
- 索引：`index()` 只列出启用、未归档、未过期的条目，输出上限 6000 字符，超限时按行截断并注明省略数量；排序为重要度降序、最近使用优先（未使用的最后）、最近发布优先，截断时先丢掉最不常用的条目。正文由模型按授权逐条读取，读取结果以 `<user_memory>` 包裹。
- 会话快照：索引快照生成容量行和有界条目目录，不含记忆正文。Agent 可单独启用 Profile 正文常驻注入（最多 1000 字），默认关闭；Profile 正文按当前 Agent 设置动态装配，旧会话快照不能绕过开关。关闭时 Profile 仍可由 `search_memory` / `read_memory` 按需访问。历史快照中的 Profile 块也会按当前设置过滤。
- 检索：`search()` 为关键词检索，只返回指针与片段；可用性（启停、有效期）由检索规则与仓储查询共同保证。通过阈值的命中按"0.6×相对关键词分 + 0.2×重要度 + 0.2×时效（发布或最近使用起 30 天半衰期）"重排（参考 octop-memory `rerank.py`）。
- 使用统计：`read_for_run()`、`search()` 命中和常驻注入都会调用端口 `touch()` 更新 `last_used_at`、`use_count`；自动抓取超出预算时的淘汰顺序为重要度低、久未使用、发布早。
- 停用与有效期：`set_availability()` 与归档分开，停用保留版本；索引与检索排除该条目，模型重放另受来源校验约束。
- 开关：`switches.resolve()` 合并空间、成员、智能体三级开关，三者都允许时记忆才可用；任一级关闭时，平台不注入索引、移除 `MEMORY_TOOL_NAMES` 中的工具、拒绝记忆调用、不排队自动抓取。写入方式 `explicit` 只禁止自动抓取。关闭不删除任何数据。参考 WeKnora `enabledScope`。
- 边界：不导入 SQLAlchemy 或平台包；不解析主体。调用方传入已解析的 `owner_id`。

## 依赖方向

```text
nexus_platform.memory (门面 + SqlMemoryRepository)  ──>  nexus_memory (规则 + 端口)  ──>  nexus_core
```

平台的 `runs` 只通过门面调用记忆，不直接导入仓储。门面把 `MemoryNotFound` / `MemoryConflict` 转为平台的 `NotFound` / `Conflict`，HTTP 响应不变。

## 事务

规则函数不开启或提交事务。门面在 `db.begin()` 内解析用户并调用规则，使身份检查与写入处于同一事务。行锁由端口的 `lock=True` 或 `draft_for_review` 请求。

## 测试

- `tests/test_memory_rules.py`、`tests/test_memory_stage1_rules.py`：内存仓储实现端口，覆盖审核、越权、重复审核、版本冲突、类型冲突、恢复、归档、提议筛查、去重、墓碑、预算、索引截断、读取包裹与检索，不依赖数据库。
- `tests/test_memory_text.py`：分词、威胁规则、脱敏、指纹。
- `tests/test_memory_evolution_stage2.py`：快照容量行与常驻块、索引排序、检索重排与使用统计、Run 事件（常驻、读取、检索、草稿）、空间抽取规则、淘汰顺序与迁移。
- `tests/test_memory_evolution_stage1.py`：来源筛选、证据、价值门槛、相关条目排序、有效期、主题转编辑、包含重复、冲突提示、墓碑主题、抽取请求结构、SQLite 端到端与迁移。
- `tests/test_memory_switches.py`：三级开关组合、接口授权与校验、Run 准备与工具授权、自动抓取、迁移升降级。
- `tests/test_memory_search_sqlite.py`：真实 SQLite 上的 FTS5 与回退路径一致性、版本替代、启停与有效期、时区、回滚、模型工具端到端。
- `tests/test_memory_stage1_migration.py`、`tests/test_memory_stage1_api.py`：迁移回填与升降级；启停与有效期的 HTTP 契约。
- `tests/test_native_parity.py` 仍通过 API 覆盖完整流程，包括审核、读取、恢复与归档。

## 专题导航

- [记忆层级与生命周期](design/lifecycle.md)
- [自动抓取、去重、召回与外部提供方](design/capture.md)
- [会话快照、来源失效与提示前缀](design/injection.md)
