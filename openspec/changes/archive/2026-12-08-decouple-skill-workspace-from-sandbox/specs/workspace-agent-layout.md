# 规格增量：workspace-agent-layout

### ADDED Requirements

#### Requirement: 技能工作区独立于执行环境与终端工具组
- 技能草稿同步（`skills/drafts/<name>/`）与已保存版本落盘（`skills/<name>@<hash前12位>/`）MUST 通过轻量的 `SkillWorkspace` 直接操作 `<workspace_root>/tenants/<tenant>/agents/<agent>/users/<user>/skills/`，不依赖通用终端/文件工具组开关，也不依赖容器沙箱或 `[sandbox].enabled`。
- 只有执行命令、文件工具、运行技能脚本（`run_skill`）或构建依赖环境时才依赖智能体选定的执行环境档位（可以是 `local`、`docker`、`bwrap`、`ssh` 或 `managed`）。
- 无执行环境会话时，`load_skill` 与 `save_skill` 仍 MUST 将带附属文件的技能版本落盘至 `SkillWorkspace`，同时不向模型泄露宿主机路径。
