# 提案：移除模型与智能体版本控制逻辑

## 背景与目标

当前平台对模型（`ModelProfileRecord` / `ModelProfileVersionRecord`）与智能体（`AgentRecord` / `AgentVersionRecord` / `AgentDraftBindingRecord` / `ResourceBindingRecord`）维护了不可变版本控制和草稿/发布两套状态与表结构：

- 编辑模型配置时追加 `model_profile_versions` 行并移动 `current_version_id`，其余引用方（默认模型、智能体、知识库、记忆、用量等）绑定到某个历史 `version_id`；
- 编辑智能体时先写入草稿字段与 `agent_draft_bindings`，再单独调用 `/publish` 生成不可变 `agent_versions` 与 `agent_resource_bindings` 快照，会话、定时任务、审批授权与预热都绑定到 `agent_version_id`。

这带来了冗余表、复杂的外键与迁移负担、草稿/发布割裂以及模型更新后引用方不会自动跟随的问题。本次变更彻底移除模型和智能体的版本控制逻辑、相关数据库表与代码：

1. **模型直接维护单份当前配置**：删除 `model_profile_versions` 表，将 `model_name`、`options`、`credential_reference_id`、`updated_at` 直接合并到 `model_profiles`，修改模型配置原地更新，所有引用方统一使用 `model_profile_id`（即 `model_profiles.id`）。
2. **智能体直接维护单份当前配置，无草稿/发布分离**：删除 `agent_versions` 与 `agent_draft_bindings` 表，将 `runtime_type`、`instructions`、`model_profile_id`、`budgets` 直接放在 `agents` 表中，`agent_resource_bindings` 直接关联 `agents.id`。智能体状态简化为 `active` / `archived`，创建与修改即时生效并执行完整配置和资源授权校验，删除 `/publish` 端点和 `agents:publish` 权限。
3. **关联表与 Run 快照统一直接引用实体 ID**：`sessions`、`conversation_preparation`、`cron_jobs`、`action_grants`、`session_skill_snapshots` 改用 `agent_id`；`model_defaults`、`knowledge_bases`、`memory_capture_settings`、`memory_space_settings`、`memory_embeddings`、`usage_ledger` 改用 `model_profile_id` / `embedding_model_id`；Run 提交时仍冻结当前生效配置的 `config_snapshot`（含 `agent_id` 与 `model_profile_id`）。

## 非目标

- 不改变技能（`skill_versions`）、知识库文档（`knowledge_document_versions`）、记忆条目（`memory_versions`）、空间运行配置乐观锁（`tenant_runtime_settings.version`）、个人 Native 偏好乐观锁（`native_preferences.version`）、会话快照（`snapshot_version`）和 Run 事件（`schema_version`）的版本机制。
- 不改变 Run 级 `config_snapshot` 冻结执行参数以及执行时重新校验权限的安全边界。
