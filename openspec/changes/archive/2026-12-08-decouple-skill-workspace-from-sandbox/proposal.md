# 变更提案：解耦技能工作区与执行环境（沙箱）会话

## 动机

目前 Worker 仅在通用 `sandbox` 工具组开启或绑定 `run_skill` 且执行环境可用时才创建 `SandboxSession`，而技能的草稿目录同步（`skills/drafts/<name>/`）与已保存版本落盘（`skills/<name>@<hash>/`）全部挂在 `SandboxSession` 上。这造成两层耦合：
1. 当智能体关闭通用终端/文件工具组、或部署未启用 `[sandbox]` 时，技能的草稿与正式版本无法同步到 `<workspace_root>/tenants/.../skills/`。
2. 技能侧的提示与报错混用“沙箱”指代“执行环境”，容易误解为技能必须依赖容器沙箱，而实际上带脚本技能只需智能体所选执行环境档位（如 `local`、`docker`、`bwrap`、`ssh`、`managed`）可用即可。

## 范围

- 在 `nexus_sandbox.skills` 抽出无执行器依赖的轻量 `SkillWorkspace`（持有 `skills_dir: Path`，提供 `sync_draft` / `read_draft` / `project`）及路径安全构造工厂 `skill_workspace_for(...)`。
- 在 Worker 入口（`sandbox_runtime.py`、`native.py`、`subagent.py`）无条件按 `(workspace_root, tenant, agent, user)` 构造 `SkillWorkspace`（纯路径对象、懒创建、不依赖 `[sandbox].enabled` 或通用终端工具组开关），与执行环境会话 `sandbox` 独立传入 `RunServices`。
- `RunServices` 与 `DurableRuntimeStore.load_skill` / `read_skill_file` 优先使用 `skill_workspace` 进行草稿同步与只读落盘，仅在需要命令可见路径或运行脚本时依赖执行环境会话（`local` / `docker` / `bwrap` 等）。
- 将技能工具描述与 `skill_sandbox_required` 面向模型的说明明确为“执行环境（如 `local`、`docker`、`bwrap` 等）”，保持稳定错误码与配置键向后兼容。

## 非目标

- 不更改数据库作为技能事实源的定位，不修改 `[sandbox]` 配置键或已有错误码字符串。
- 不改变通用文件/终端工具组的授权与门控规则。
