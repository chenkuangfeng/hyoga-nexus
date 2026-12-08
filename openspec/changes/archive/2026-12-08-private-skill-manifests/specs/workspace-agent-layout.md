# 规格增量：workspace-agent-layout

### ADDED Requirements

#### Requirement: 自定义技能草稿支持依赖清单并构建独立环境
- 私有技能草稿（`manage_skill` 与 `/drafts/<name>/` 双向同步）MUST 允许根目录依赖清单 `requirements.txt`、`package.json` 与 `package-lock.json`，同时继续拒绝其他非白名单根目录文件。
- 发布含 `requirements.txt` / `package.json` 的自定义技能时，MUST 执行清单预检（`requirements.txt` 禁止 `-e`/`-r`/`--index-url`/URL，`package.json` 须为合法 JSON 对象），并通过既有后台构建流水线在 `runtime/skill_envs/<profile>/` 中构建该技能版本独立的虚拟环境。
