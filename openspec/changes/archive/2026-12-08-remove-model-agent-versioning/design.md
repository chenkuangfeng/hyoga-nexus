# 设计文档：移除模型与智能体版本控制

## 1. 数据模型与迁移设计

新增平台 Alembic 迁移（基于 `9a3b5c7d9e1f`），兼容 SQLite（使用 `batch_alter_table`）与 PostgreSQL：

### 1.1 模型相关表
- **`model_profiles`**：
  - 新增列：`model_name VARCHAR(160) NOT NULL`、`options JSON NOT NULL`、`credential_reference_id UUID NULL`、`updated_at TIMESTAMPTZ NOT NULL`。
  - 数据回填：从 `model_profile_versions` 按 `current_version_id`（若为空取最新 version）回填到 `model_profiles`。
  - 删除列：`current_version_id`。
  - 添加外键：`fk_model_profiles_credential_tenant (credential_reference_id, tenant_id) -> credential_references(id, tenant_id) ON DELETE RESTRICT`。
- **`model_defaults`**：
  - 列 `version_id` 迁移为 `model_profile_id`，按 `model_profile_versions.id -> profile_id` 转换值，外键指向 `model_profiles.id`。
- **其他引用模型版本 ID 的表**：
  - `knowledge_bases.embedding_model_version_id` -> `embedding_model_id`（同步映射 `settings` JSON 中的模型 ID）；
  - `memory_capture_settings.model_profile_version_id` -> `model_profile_id`；
  - `memory_space_settings.embedding_model_version_id` -> `embedding_model_id`；
  - `memory_embeddings.model_version_id` -> `model_profile_id`（同 `(entry_id, version, model_profile_id)` 去重保留最新）；
  - `usage_ledger.model_version_id` -> `model_profile_id`。
- **删除表**：`model_profile_versions`。

### 1.2 智能体相关表
- **`agents`**：
  - 将 `draft_runtime_type`、`draft_instructions`、`draft_model_profile_version_id`、`draft_budgets` 迁移为 `runtime_type`、`instructions`、`model_profile_id`、`budgets`。
  - 数据回填：`model_profile_id` 由 `draft_model_profile_version_id`（或 `published_version_id` 对应版本）映射为 `model_profiles.id`；同步迁移 `budgets.behavior.compaction_model_profile_version_id` -> `compaction_model_profile_id`、`vision_model_profile_version_id` -> `vision_model_profile_id`、`fallback_models` 列表、`budgets.memory.capture_model_version_id` -> `capture_model_id`；同步迁移 `native_preferences.settings.behavior`。
  - `status` 值将 `draft`、`published` 统一更新为 `active`，约束改为 `status IN ('active', 'archived')`。
  - 删除列：`published_version_id`、`version_counter`。
  - 外键：`fk_agents_model_profile_tenant (model_profile_id, tenant_id) -> model_profiles(id, tenant_id) ON DELETE RESTRICT`。
- **`agent_resource_bindings`**：
  - 先合并现有每个智能体的生效绑定（优先 `agent_draft_bindings`，否则其 `published_version_id` 在 `agent_resource_bindings` 中的行），解除 `tool_invocations.resource_binding_id` 对将被删除的旧版本绑定行的外键引用（置 `NULL`），重建为 `agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE`，唯一约束改为 `(agent_id, kind, resource_id, resource_version_id, source_tenant_id)`。
- **其他引用智能体版本 ID 的表**：
  - `sessions.agent_version_id` -> `agent_id`（通过 `agent_versions.agent_id` 回填，外键 `fk_sessions_agent_tenant (agent_id, tenant_id) -> agents(id, tenant_id) ON DELETE RESTRICT`）；
  - `conversation_preparation` 清空后将 `agent_version_id` 改为 `agent_id`（外键 `agents.id ON DELETE CASCADE`）；
  - `cron_jobs.agent_version_id` -> `agent_id`（通过 `agent_versions.agent_id` 回填）；
  - `action_grants.agent_version_id` -> `agent_id`（通过 `agent_versions.agent_id` 回填并按 `(scope, scope_id, agent_id, tool_name)` 对活跃授权去重，重建部分唯一索引 `uq_action_grants_active`）；
  - `session_skill_snapshots.agent_version_id` -> `agent_id`（通过 `agent_versions.agent_id` 回填，外键 `agents.id ON DELETE CASCADE`）；
  - `runs.config_snapshot` JSON 同步映射 `agent_version_id` -> `agent_id`、`model_profile_version_id` -> `model_profile_id`（并清理 `agent_version`、`agent_content_hash`、`model_profile_content_hash`）。
- **删除表**：`agent_draft_bindings`、`agent_versions`。

## 2. 后端服务与 API 变更

- **Core**：
  - `NativePolicy` 字段重命名：`compaction_model_profile_id`、`vision_model_profile_id`。
  - `ContextBuildInput` 字段重命名：`agent_id`。
- **Model 服务与 API**：
  - `PUT /api/v1/tenants/{tenant_id}/model-profiles/{profile_id}` 原地更新模型并返回 `ModelProfileView`（移除 `/model-profiles/{profile_id}/versions` 与 `ModelProfileVersionView`）。
  - `GET/POST/PUT /model-settings*` 返回的模型项仅包含 `id, name, display_name, model_type, options`，不再返回 `version_id` / `version`；新增/编辑/复制返回 `{"id": "<profile_id>"}`。
  - `PUT /model-settings/default` 请求体改用 `model_profile_id`。
  - `save_provider` 更新 `base_url` 时直接更新关联 `ModelProfileRecord` 的 `options['base_url']` 与 `credential_reference_id`。
- **Agent 服务与 API**：
  - 删除 `POST /api/v1/tenants/{tenant_id}/agents/{agent_id}/publish`、`AgentVersionView`、`agents:publish` 权限与 `AGENT_PERMISSIONS["publish"]`。
  - `create_agent` 与 `update_agent` 直接落库 `status='active'` 并写入 `agent_resource_bindings`，在保存事务内执行完整校验（`runtime_type == 'native'`、`NativePolicy`、压缩/视觉/记忆捕获模型授权、凭据有效性、资源授权、技能/知识库依赖、所有权与可见范围检查）。
  - `AgentView` 移除 `published_version_id`、`version_counter`、`current_version`，改用 `model_profile_id`。
  - `GET /agents` 与 `GET /agents/{id}` 直接返回活跃智能体及其绑定，不再区分草稿视图与发布视图。
- **Session / Run / Schedule / Channel / Skill / Knowledge / Memory / Usage**：
  - `POST /sessions` 入参 `agent_id`，`SessionView` 返回 `agent_id`。
  - `POST /tenants/{tenant_id}/agents/{agent_id}/prepare` 替代 `/agent-versions/{agent_version_id}/prepare`。
  - `POST /native/sessions/{session_id}/model-branch` 入参 `model_profile_id`，返回 `{"id", "agent_id", "title"}`。
  - `PUT /native/memory-capture` 入参/出参 `model_profile_id`；`PUT /native/memory-settings` 入参/出参 `embedding_model_id`。
  - `Run` 提交冻结当前 `AgentRecord`、`ResourceBindingRecord` 与 `ModelProfileRecord` 到 `config_snapshot`（含 `agent_id`、`model_profile_id`）；执行准备、工具授权、技能索引、知识库检索、用量统计均按 `agent_id` 和 `model_profile_id` 解析并实时复核权限。
  - `cron_jobs` 详情不再返回 `agent_version`。

## 3. 前端变更

- 所有 API 客户端和类型（`enterprise-models.ts`、`enterprise-agents.ts`、`nexus-agents.ts`、`native-runs.ts`、`native-run-types.ts`、`nexus-memory*.ts`、`automation.ts`、`model/nexusModelList.ts` 等）移除 `version_id`、`version`、`published_version_id`、`version_counter`、`agent_version_id`、`publish*Agent`。
- 智能体编辑器（`NexusAgentEditorModal.vue`、`nexusAgentForm.ts`）：保存直接调用创建/更新接口，移除二次发布逻辑，字段名改用 `model_profile_id`、`compaction_model_profile_id`、`vision_model_profile_id`、`capture_model_id`。
- 智能体列表（`AgentsPage.vue`、`NexusAgentList.vue`）、模型列表（`ModelsPage.vue`、`NexusModelSettings.vue`）、聊天页（`NexusChatPage.vue`）、自动化页（`Automation*.vue`）、IM 连接页（`IMConnectionManager.vue`）及记忆设置页移除版本/草稿/发布展示与过滤逻辑。
