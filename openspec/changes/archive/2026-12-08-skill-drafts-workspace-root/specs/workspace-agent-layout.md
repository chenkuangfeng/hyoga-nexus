# 规格增量：workspace-agent-layout

### ADDED Requirements

#### Requirement: 技能草稿区 `/drafts` 独立挂载与双向同步
- 沙箱与文件工具 MUST 暴露 `/drafts` 可写虚拟根目录，映射到 `tenants/<tenant>/agents/<agent>/users/<user>/skills/drafts/`；`/skills` 保持只读挂载。
- Docker、bwrap 与 Local 执行后端 MUST 支持在 `/drafts/<name>/` 中读写与调试技能脚本，并通过环境变量 `NEXUS_SKILL_DRAFTS_DIR` 暴露草稿根目录；会话结束的空目录回收 MUST NOT 删除 `skills/drafts/`。
- 新建技能草稿 MUST 直接在 `/drafts/<name>/` 编写，修改已有私有技能 MUST 从已保存技能复制到 `/drafts/<name>/` 进行（`manage_skill(action="view", name=...)` 自动拷贝并输出草稿目录路径，亦支持在 `/drafts/<name>/` 直接编辑）。
- `manage_skill` 与 `save_skill` MUST 在执行前自动读取并校验 `/drafts/<name>/` 的磁盘改动并同步至数据库草稿，忽略运行期缓存（`__pycache__`、`*.pyc`、隐藏临时文件），保存仍完整执行安全扫描、审批与版本发布流程。
