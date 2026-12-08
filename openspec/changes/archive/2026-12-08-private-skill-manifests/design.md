# 设计文档：自定义技能依赖清单支持

## 1. 草稿路径白名单扩展

- `packages/platform/src/nexus_platform/skills/private.py`：
  - 新增 `MANIFEST_FILES = frozenset({'requirements.txt', 'package.json', 'package-lock.json'})`；
  - `_attachment(path)` 放行 `clean in MANIFEST_FILES` 或 `clean.startswith(ATTACHMENT_DIRS)`，其余路径继续拒绝并返回 `skill_draft_path_not_allowed`。
- `packages/sandbox/src/nexus_sandbox/skills.py`：
  - 新增 `_DRAFT_ROOT_FILES = frozenset({'SKILL.md', 'requirements.txt', 'package.json', 'package-lock.json'})`；
  - `sync_draft` 与 `read_draft` 均按 `_DRAFT_ROOT_FILES` + 允许目录白名单校验。

## 2. 清单预检与构建流程

- `packages/skills/src/nexus_skills/verify.py`：
  - `requirements.txt` 继续走 `parse_requirements` 拦截 `-r`、`-e`、`--index-url`、直接 URL 等非法行；
  - 新增 `package.json` 校验：必须可解析为 JSON 对象（`isinstance(parsed, dict)`），否则在发布前阻断并报 `package_json_invalid`。
- `save_skill` 保存含 `requirements.txt` 或 `package.json` 的私有技能草稿时，继续复用既有 `private.save` → `service._publish_version`（`has_manifest` 置为 `installing`）→ Worker `skills/install.py` 构建独立环境并自动激活的完整流水线。

## 3. 模型工具指引

- 更新 `packages/tools/src/nexus_tools/builtins/skills.py` 中 `manage_skill` 描述，优先引导模型在脚本需要第三方依赖时通过 `requirements.txt` / `package.json` 声明，由平台构建独立 venv / `node_modules`。
