# 设计文档：技能工作区与执行环境（沙箱）解耦

## 1. 两层职责拆分

- **第 1 层：`SkillWorkspace`（`nexus_sandbox.skills`）**
  - 轻量只读/读写路径句柄，只持有 `skills_dir: Path`（`<workspace_root>/tenants/<tenant>/agents/<agent>/users/<user>/skills`），构造时不建目录、不初始化任何后端或容器。
  - 方法：`drafts_dir`、`sync_draft(name, files)`、`read_draft(name)`、`project(name, content_hash, files)`。
  - 工厂函数 `skill_workspace_for(workspace_root, tenant_dir, agent_dir, user_dir)` 复用路径段安全校验，拒绝 `..`、`/`、`\`、控制字符和超长段。
  - Worker 在 `sandbox_runtime.skill_workspace_for(...)` 解析根目录时优先读取 `[sandbox].workspace_root`（即使 `enabled = false`），配置缺失或无效时回退至 `default_workspace_root()`。

- **第 2 层：执行环境会话（`SandboxSession`，可选）**
  - 仍仅在需要通用文件/终端工具组或绑定 `run_skill` 且所选执行档位（`local` / `docker` / `bwrap` / `ssh` / `managed`）可用时创建。
  - 负责命令执行、挂载映射（Docker/bwrap 映射 `/skills` 与 `/drafts`，Local 映射宿主机路径）与脚本运行环境。

## 2. 工具与运行存储协作

- `RunServices(..., sandbox=None, ..., skill_workspace=None)`：
  - `skill_manage` / `skill_save` 读取和同步草稿优先走 `skill_workspace`，未传入时回退 `sandbox`（兼容既有测试）；
  - `skill_save` 投射 `ready` 版本时，有 `sandbox` 则调 `sandbox.project_skill(...)`，否则调 `skill_workspace.project(...)`。
- `DurableRuntimeStore.load_skill` / `read_skill_file` / `_with_skill_dir`：
  - 新增可选参数 `skill_workspace=None`；
  - 有 `sandbox` 时走 `sandbox.project_skill(...)` 获取执行环境内可见路径并替换 `${NEXUS_SKILL_DIR}`；
  - 无 `sandbox` 但有 `skill_workspace` 且技能包含附属文件时，仍通过 `skill_workspace.project(...)` 落盘到 `skills/<name>@<hash前12位>/`，不向模型暴露宿主机路径，仅附带 `Skill files:` 清单与 `read_skill_file` 指引。
- `SubagentRunner` 同样接收并透传 `skill_workspace` 到子 `RunServices`。

## 3. 执行环境表述统一

- `run_skill` 工具描述明确说明在智能体配置的执行环境（如 `local`、`docker`、`bwrap`）中运行。
- `_failure()` 对 `skill_sandbox_required` 保留稳定 `error_code='skill_sandbox_required'`，同时附带清晰说明，指出只需可用的执行环境档位（包括启用 `allow_local` 的 `local` 档位、或已验收的 `docker`/`bwrap` 档位）。
