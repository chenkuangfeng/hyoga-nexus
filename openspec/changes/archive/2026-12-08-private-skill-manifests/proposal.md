# 变更提案：自定义（私有）技能支持并优先使用 `requirements.txt` / `package.json`

## 动机

平台发布与构建流水线（`private.save` → `service._publish_version` → `skills/install.py`）已支持为含 `requirements.txt` / `package.json` 的技能版本构建彼此隔离的独立虚拟环境（`runtime/skill_envs/<profile>/<hash>-<fp>/`），但私有技能草稿白名单与 `/drafts` 同步检查仅允许 `SKILL.md` 及 `refs/`、`scripts/`、`assets/`、`templates/`，导致自定义技能无法在草稿阶段声明 `requirements.txt` / `package.json`。

## 范围

- 私有技能草稿（`private.py`）与 `/drafts/<name>/` 磁盘读写同步（`nexus_sandbox.skills`）允许根目录依赖清单文件：`requirements.txt`、`package.json`、`package-lock.json`。
- `nexus_skills.verify` 在既有 `requirements.txt` 严格校验基础上补充 `package.json` 基础 JSON 对象校验。
- 更新 `manage_skill` 工具描述，明确指引模型编写带第三方依赖的自定义技能脚本时优先通过根目录 `requirements.txt` / `package.json` 声明依赖，由平台构建独立虚拟环境，而非在脚本内临时安装包。
- 补充单元测试、同步文档与 OpenSpec 活规格。

## 非目标

- 不放开其他根目录任意文件写入（仍拒绝越界与非白名单路径）。
- 不绕过既有 `requirements.txt` 恶意选项拦截（`-e`、`-r`、`--index-url`、URL）、安全扫描与人工审批流程。
