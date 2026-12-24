# API 设计

入口 `main.py` 装配平台、智能体编辑器与模型设置等 router，身份和数据库通过依赖注入取得。

数据库依赖与就绪检查通过 platform 数据库工厂读取工作目录 `configs/nexus.toml`，不加载 `.env`；非法或缺失配置保持既有 503 语义，健康检查不依赖数据库。配置解析错误不包含秘密。

## 专题导航

- [模型设置、调试与发现](design/models.md)
- [智能体、企业与知识库](design/agents.md)
- [运行配置、事件、会话与渠道](design/runs.md)

## 工作区文件、会话批量删除与个人技能只读预览

`http/workspace_files.py` 提供 `/api/v1/tenants/{tenant_id}/workspace` 下的目录浏览、文本读取、乐观修订保存、普通文件与空目录删除、下载、文件整理（`create`/`mkdir`/`move`/`copy`/`favorite`/`visit`）、上传（支持可选查询参数 `auto_rename=true` 在用户变更租约内原子递增重命名，默认 `false` 保持重名 `409 workspace_file_conflict`）、会话产物另存（`save-artifact`）和概览/配额（`overview`）接口。接口要求当前空间有效成员身份，仅解析调用者本人在该空间的纯用户 `WorkspaceLayout.workspace`（按需在租约下迁移旧版运行目录至 `runtime/` 与 `project -> projects`），并复用 `WorkspaceBrowser` 的路径校验、修订号、配额和用户级变更租约；`main.py` 将工作区错误码（含 `workspace_directory_not_empty` 409）映射为 400/403/404/409/413/428，不暴露宿主路径。`http/platform.py` 提供 `POST /api/v1/tenants/{tenant_id}/sessions/batch-delete`（1–50 条去重、默认 `force=true`），校验空间成员身份后逐条调用既有 `delete_session()`，独立返回 `deleted`/`pending`/`failed` 明细且不暴露跨空间或他人会话信息。`http/skills.py` 补充 `GET /api/v1/tenants/{tenant_id}/my-skills/{skill_id}/files`，按成员身份与所有者边界只读返回本人私有技能最新版本（含构建中与失败态）的 `SKILL.md`、附属文件与构建错误摘要。
