# 设计：内置工具重命名 (2026-12-06-tool-renaming)

## 1. 重命名映射表

原则：动词前置、不绑定执行位置、去 `exec` 歧义与黑话。

### P0（必改）

| 旧名 | 新名 | 组 | 理由 |
| --- | --- | --- | --- |
| `sandbox_exec` | `bash` | sandbox | 去前缀 + 去 exec 歧义，pi 四大件之一 |
| `sandbox_exec_async` | `job_start` | sandbox | 后台任务拆出 `job_*` 族 |
| `sandbox_job_wait` | `job_wait` | sandbox | 去前缀 |
| `sandbox_job_cancel` | `job_cancel` | sandbox | 去前缀 |
| `sandbox_list_files` | `list_files` | sandbox | 去前缀 |
| `sandbox_read_file` | `read_file` | sandbox | 去前缀 |
| `sandbox_write_file` | `write_file` | sandbox | 去前缀 |
| `sandbox_edit_file` | `edit_file` | sandbox | 去前缀 |
| `sandbox_search_files` | `search_files` | sandbox | 去前缀 |
| `exec_skill` | `run_skill` | skills | 去 exec 歧义，与 `bash` 区分（bash=任意命令，run_skill=跑技能脚本） |
| `skill_search` | `search_skills` | skills | 动词前置，与 `search_memory`/`search_knowledge` 一致 |

### P1（强烈建议）

| 旧名 | 新名 | 组 | 理由 |
| --- | --- | --- | --- |
| `update_working_checkpoint` | `save_checkpoint` | base | 过长，save 更准确 |
| `start_long_term_update` | `consolidate_memory` | memory | 原名字抽象，实为「读索引、整合可复用发现」 |
| `vision_analyze` | `analyze_image` | media | 直白 |
| `grep_chunks` | `find_chunks` | knowledge | 去 Unix 黑话，find 表示精确匹配（区别于语义 search） |

### P2（可选，一致性与面向用户）

| 旧名 | 新名 | 组 | 理由 |
| --- | --- | --- | --- |
| `skill_manage` | `manage_skill` | skills | 动词前置 |
| `skill_save` | `save_skill` | skills | 动词前置 |
| `skill_rollback` | `rollback_skill` | skills | 动词前置 |
| `cronjob_list` | `schedule_list` | schedule | 去实现术语 |
| `cronjob_manage` | `schedule_manage` | schedule | 去实现术语 |

## 2. 兼容策略（软改名）

沿用既有 `RETIRED_TOOL_NAMES` 机制：

- 20 个旧名加入 `RETIRED_TOOL_NAMES`（`nexus_core.native.policy`），新名加入 `BUILTIN_TOOL_NAMES`。
- 语义（与 `run_skill_script` 一致）：已保存的智能体版本、`enabled_tools` 里仍可引用旧名（被接受、不报错），但 Run 准备时被忽略（`preparation.py` 的 `binding.resource_id not in RETIRED_TOOL_NAMES` 过滤）。
- 已发布的智能体版本需重新绑定新名并发布，模型才能拿到改名后的工具；这是可接受的迁移代价（部署方自控）。

## 3. 需同步的按名判断逻辑

改名不止是字符串替换，以下位置按工具名做逻辑分支，必须同步：

- `nexus_core/native/policy.py`：`BUILTIN_TOOL_NAMES`、`RETIRED_TOOL_NAMES`、`SANDBOX_TOOL_NAMES`、`KNOWLEDGE_TOOL_NAMES`、`TOOL_OUTPUT_READER`。
- `nexus_platform/runs/preparation.py`：`exec_skill` / memory / knowledge 工具名的按名过滤。
- `nexus_runtimes/native/engine/dispatcher.py` 与 `recovery.py`：`update_working_checkpoint` 的按名处理。
- `nexus_runtimes/native/context/tool_history.py` 与 `tool_summaries.py`：`load_skill`/`skill_view` 等按名摘要。
- `nexus_tools/gateway`：`TOOL_OUTPUT_READER`（`read_tool_output`）外置读取路径。
- `nexus_platform/skills/*`：`exec_skill`、`load_skill`、`read_skill_file` 的可用性/绑定判断。
- 前端 `apps/web`：`agent-tool-icons.ts`、`toolbox*.ts`、`skillToolDisplay.ts`、i18n 等。

## 4. 不变项

- 工具组 `sandbox` / `skills` / `knowledge` / `media` / `schedule` 的组 id 不变（仅组内工具名变）。
- 每个工具的 schema、`risk`、`read_only`/`side_effects`、`concurrency`、`deferrable` 归属不变。
- `exec_skill` 相关的 `skill_scripts` 门禁、`execution` 声明、沙箱 profile 逻辑不变。

## 5. 迁移与验证

- 旧名保留在 `RETIRED_TOOL_NAMES`，新增 `BUILTIN_TOOL_NAMES` 的新名。
- 全量 `pytest` 分批跑（本机内存受限），前端 `pnpm type-check` 与相关单测。
- 改名映射表同步进 `packages/tools/docs/design.md` 与 `docs/architecture.md`（2.6/2.9 涉及工具名的段落）。
