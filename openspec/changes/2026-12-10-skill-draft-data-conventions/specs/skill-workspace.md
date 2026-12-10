## MODIFIED Requirements

### Requirement: 技能草稿修改、保存投射与用户数据目录约定
系统 MUST 强制区分技能草稿区、已保存技能只读区与用户持久数据区：
1. 技能的修改与调试验证 MUST 仅在 `/drafts/<name>`（`$NEXUS_SKILL_DRAFTS_DIR`）下进行，不得在 `/workspace` 下修改或维护技能文件；已保存技能目录 `/skills/<name>@<content_hash[:12]>` 对沙箱 MUST 保持只读。
2. `save_skill` 保存草稿并生成就绪版本后，MUST 同步将版本文件投射到用户的 `skills/<name>@<content_hash[:12]>` 目录，并清理对应的 `/drafts/<name>` 草稿。
3. 技能运行与草稿验证过程中使用的持久业务数据 MUST 统一存放于该用户的 `data/` 目录（沙箱内挂载为 `/data`，环境变量 `$NEXUS_DATA_DIR`），并建议按 `$NEXUS_DATA_DIR/<skill_name>/` 分桶存放；`run_skill` 与 `manage_skill` 的工具说明 MUST 明确该数据路径约定。
4. 通过草稿生成并保存脚本技能时，若包含 Python 脚本（`scripts/*.py` 或 `python` shebang），MUST 同时提供根目录 `requirements.txt`（无第三方依赖时可为空文件），否则以 `skill_python_requirements_required` 拒绝保存；若包含 Node.js 脚本（`scripts/*.js` / `.mjs` / `.cjs` 或 `node` shebang），MUST 同时提供根目录 `package.json`，否则以 `skill_nodejs_package_json_required` 拒绝保存。
