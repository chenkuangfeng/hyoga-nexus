## MODIFIED Requirements

### Requirement: 共享工作区 data 目录读写与技能自定义数据目录
用户工作区下的 `/workspace/data` MUST 允许已授权的文件工具、终端命令、工作区浏览器与受控技能脚本直接读写和编辑，技能持久数据 SHALL NOT 被强制限制在 `data/skills/<skill_id>` 子目录内。

#### Scenario: 模型与技能共同读写自定义数据目录
- **WHEN** 智能体具备工作区读写或技能脚本执行权限
- **THEN** 文件工具与终端可直接创建、读取和编辑 `/workspace/data` 下的任意自定义子目录与文件；`run_skill` 的 `$NEXUS_DATA_DIR` 指向用户根 `data` 目录，技能可按需在 `data` 下组织和共享自定义目录，而 `sessions`、`home`、`skills`、`tmp` 仍受管屏蔽。
