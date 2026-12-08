# 变更提案：技能草稿直接在 `/drafts` 编写调试，修改从已保存技能复制到 `/drafts`

## 动机

此前文件工具与沙箱仅暴露 `/workspace` 和 `/outputs` 两个可写虚拟根，而 `/skills` 为只读挂载。模型在编写或调试带脚本的技能时，往往先在会话 `/workspace` 中创建并测试文件，再手动搬运到 `manage_skill`，既污染了会话工作区，也割裂了草稿目录 `skills/drafts/<name>/` 的实际用途。修改已有技能时，模型也缺少清晰的“从已保存技能复制到 `/drafts/<name>/` 后再改”的工作流指引。

## 范围

- 将 `/drafts`（映射到 `tenants/<tenant>/agents/<agent>/users/<user>/skills/drafts`）纳入沙箱与文件工具的可写虚拟根目录（`/workspace`、`/outputs`、`/drafts`）；`/skills` 保持只读。
- Docker、bwrap、Local 后端均支持 `/drafts` 读写访问与 `NEXUS_SKILL_DRAFTS_DIR` 环境变量；保持懒创建，且会话退出清理不删除持久草稿目录。
- `nexus_sandbox.skills` 新增 `read_draft`，在 `manage_skill` 与 `save_skill` 时自动把 `/drafts/<name>/` 中经文件工具或终端修改的内容同步进数据库草稿（严格校验路径白名单、大小与 `SKILL.md` 规范，忽略 `__pycache__`、`*.pyc` 与临时文件）。
- 修改已有私有技能时，通过 `manage_skill(action="view", name=...)` 自动从已保存版本复制到 `/drafts/<name>/`（也支持从只读 `/skills/<name>@<hash>` 复制进 `/drafts/<name>/` 后直接 `save_skill`）。
- 更新文件工具、`bash`、`manage_skill`、`save_skill` 与 `load_skill` 的提示词与返回信息，明确要求技能编写与修改在 `/drafts/<name>/` 中进行，不在 `/workspace` 中编写。

## 非目标

- 不改变数据库作为技能事实源的定位，不跳过安全扫描、人工审批或版本化流程。
- 不允许将私有草稿与内置或空间库技能同名覆盖。
