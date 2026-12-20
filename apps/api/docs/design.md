# API 设计

入口 `main.py` 装配平台、智能体编辑器与模型设置等 router，身份和数据库通过依赖注入取得。

数据库依赖与就绪检查通过 platform 数据库工厂读取工作目录 `configs/nexus.toml`，不加载 `.env`；非法或缺失配置保持既有 503 语义，健康检查不依赖数据库。配置解析错误不包含秘密。

## 专题导航

- [模型设置、调试与发现](design/models.md)
- [智能体、企业与知识库](design/agents.md)
- [运行配置、事件、会话与渠道](design/runs.md)

## 工作区文件

`http/workspace_files.py` 提供 `/api/v1/tenants/{tenant_id}/workspace` 下的列目录、文本读取、保存、删除和下载接口。接口要求当前空间有效成员身份，只解析调用者本人在该空间的工作区，并复用 `WorkspaceLayout` 与 `WorkspaceBrowser` 的路径、只读、修订号、配额和变更租约。保存与删除写入审计；`main.py` 将工作区错误码映射为 400/403/404/409/413/428，不暴露宿主路径。
