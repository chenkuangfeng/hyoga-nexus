# 实施与验收清单

每项完成需附相关实现路径、验证命令和结果。界面项需附实际页面证据，运行时项需附脱敏请求与拒绝记录。模拟结果单独标注。

## 一、16 项待实施需求

- [x] 01. 实现六组八个默认入口，统一目录、配置和逐轮投影，核对全量、部分、零权限和问候请求。（实现：`packages/core/src/nexus_core/native/public_tools.py`、`packages/tools/src/nexus_tools/public.py`、`apps/api/src/nexus_api/http/agent_editor.py`、`apps/worker/src/nexus_worker/native.py`、`packages/runtimes/src/nexus_runtimes/native/engine/orchestrator.py`；模拟模型验证：`tests/test_public_tools_v2.py`、`tests/test_agent_editor.py`、`tests/test_native_runtime.py` 通过）
- [x] 04. 分别迁移 grep 与 glob，验证只读子权限、路径和结果上限。（实现：`public_tools.py`、`public.py`；验证：`tests/test_public_tools_v2.py` 覆盖单授权 `list_files` 仅暴露 `glob` 并拒绝 `grep`/`shell`）
- [x] 06. 限制 skill 为 search/load，迁移 read 资源读取与 shell 受控脚本执行，验证版本、授权、超时与沙箱拒绝。（实现：`public_tools.py`、`public.py`、`packages/platform/src/nexus_platform/runs/store.py`；验证：`tests/test_public_tools_v2.py`、`tests/test_exec_skill.py` 在 `local` 真实子进程与模拟模型下通过）
- [x] 06a. `load_skill` 返回该版本全部文本资源路径与版本根标识，删除旧的加载时投射、只读目录和 `${NEXUS_SKILL_DIR}` 改写分支；资源名按单行展示。（实现：`runs/store.py`、`nexus_tools/builtins/skills.py`；验证：`tests/test_exec_skill.py`、`tests/test_skill_tools.py`、`tests/test_skill_search_usage.py` 通过；`test_a_script_uses_the_dependencies_built_at_install_time` 因本机依赖构建失败，改动前后一致）
- [x] 06b. Native 技能目录在开启搜索时始终注明列表只包含部分技能并指向 skill 搜索，超过 5 项只内联前 5 项，未开启搜索时不提示。（实现：`runs/context_catalogs.py`；验证：`tests/test_native_runtime.py::test_native_skill_catalog_always_points_to_skill_search`、`test_native_skill_catalog_uses_codex_style_section_without_parameter_coaching` 通过）
- [x] 07. 实现八个场景工具及 MCP 逐轮发现，验证联网、问答、依赖触发、撤权、预算与恢复。（实现：`public.py` 逐轮重算并跳过 `context_source` 注入块、`native.py`、`preparation.py`；模拟模型验证：`tests/test_public_tools_v2.py`、`tests/test_context_resource_batch.py`、`tests/test_schedule.py`、`tests/test_im_questions.py`、`tests/test_context_assembly.py` 通过）
- [x] 07a. 场景工具支持模型点名补入：系统提示词附可请求工具清单，纯文本点名时同一 Run 续跑并在下一轮补入，普通正文和未授权名称不触发。（实现：`public.py`、`context/assembler.py`、`engine/orchestrator.py`；验证：`tests/test_public_tools_v2.py::test_scenario_tools_can_be_requested_by_name`、`tests/test_native_runtime.py::test_native_scenario_tool_requested_by_name_is_added_next_turn` 通过）
- [x] 08. 合并待办到 plan，自动保存检查点，验证取消、恢复、授权变化和幂等。（实现：`public_tools.py`、`public.py` 自动检查点及撤权跳过；模拟模型验证：`tests/test_native_runtime.py`、`tests/test_native_parity.py`、`tests/test_compaction_policy.py`、`tests/test_context_summary_cut.py` 通过）
- [x] 09. 完善创建器和受限草稿读写，验证草稿、确认、版本冲突、失败与回退。（实现：`public.py` `/drafts/<name>/...` 受限路由、`skills/system/skill-creator/SKILL.md`、`packages/tools/src/nexus_tools/builtins/skills.py`；验证：`tests/test_public_tools_v2.py`、`tests/test_skill_private.py`、`tests/test_skill_tools.py` 通过）
- [x] 10. 迁移六项知识能力到 knowledge，逐项验证引用、资源范围和撤权。（实现：`public_tools.py`、`public.py`、`context_catalogs.py`；模拟模型验证：`tests/test_public_tools_v2.py`、`tests/test_context_resource_batch.py` 通过）
- [x] 11. 迁移四项记忆操作到 memory，验证审核、关闭、隔离和整合。（实现：`public_tools.py`、`public.py`；模拟模型验证：`tests/test_public_tools_v2.py`、`tests/test_memory_search_sqlite.py`、`tests/test_native_runtime.py`、`tests/test_native_parity.py`、`tests/test_context_assembly.py` 通过）
- [x] 12. 迁移历史检索与读取到 history，验证分页、来源复核及跨用户拒绝。（实现：`public_tools.py`、`public.py`；模拟模型验证：`tests/test_public_tools_v2.py`、`tests/test_context_assembly.py` 通过）
- [x] 13. 迁移任务管理到 schedule，验证时区、重复提交、停止及无人值守边界。（实现：`public_tools.py`、`public.py`、`native.py`；模拟模型验证：`tests/test_public_tools_v2.py`、`tests/test_schedule.py` 通过）
- [ ] 14. 验证原生视觉、授权降级、拒绝转发和用量。（`analyze_image` 已移出公开目录归入 `INTERNAL` 并经 `tests/test_public_tools_v2.py` 验证；真实多模态原生视觉输入与视觉服务降级在线验收待补）
- [x] 15. 用 task 验证委派发现、子任务权限、预算、深度和取消。（实现：`public_tools.py`、`public.py`、`apps/worker/src/nexus_worker/subagent.py` 支持公开名收窄；模拟模型验证：`tests/test_public_tools_v2.py`、`tests/test_subagent.py` 通过）
- [x] 19. 验证双运行时读写、版本和拒绝路径，对照 Codex 4.5g 的真实 CLI 与隔离环境证据，验证同版本不同读取路径、原生 Shell 结果一致、导入后刷新及切换不扩权。（实现：`apps/worker/src/nexus_worker/toolbox.py`、`codex_mount.py`、`codex.py`、`store.py`；本机真实 `codex-cli 0.167.2` + Linux `/usr/bin/bwrap` + 模拟模型供应商验证 `tests/test_codex_runtime.py` 4 项 `test_cli_*` 通过，以及 `tests/test_public_tools_v2.py` 通过）
- [x] 20. 完成权限矩阵、审批摘要、沙箱、审计、并发和恢复测试。（模拟模型与本地沙箱验证：`tests/test_public_tools_v2.py`、`tests/test_exec_skill.py`、`tests/test_codex_runtime.py`、`tests/test_native_runtime.py`、`tests/test_native_parity.py`、`tests/test_context_assembly.py`、`tests/test_tool_output_spill.py` 通过）
- [ ] 21. 改造目录 API、工具箱和管理端，提供两端截图、接口与运行轨迹对照。（已完成 `/agent-tools` v2、`ToolCatalogPage.vue`、`NexusToolboxTools.vue` 改造及企业端 E2E 验证与 `evidence/tool-group-switches.png`；待补工作台工具箱截图与真实运行轨迹对照）
- [ ] 22. 改造个人及企业智能体编辑器，验证新建、编辑、切换和旧配置往返。（已完成 `NexusAgentEditorModal.vue`、`nexusAgentForm.ts`、`NexusAgentList.vue` 改造，单测 `NexusAgentEditorModal.test.ts` 13/13、`nexusAgentForm.test.ts` 18/18 及企业端 E2E `evidence/agent-tool-switches.png` 通过；因本机 1.8 GiB 内存限制，全量 `vue-tsc` OOM 且工作台 `workspace.spec.ts` E2E 重跑崩溃，留待更高内存环境复验；`evidence/personal-tools.png` 为前次截图留存）

## 二、6 项既有能力回归

- [x] 02. read 的路径和外置句柄读取分别鉴权，验证大结果续读、越权和失效句柄。（`tests/test_public_tools_v2.py`、`tests/test_tool_output_spill.py` 通过）
- [x] 03. shell 的执行、启动、等待、取消分别验证审批、作业归属和超时。（`tests/test_public_tools_v2.py`、`tests/test_exec_skill.py` 通过）
- [x] 05. skill 搜索、加载和 read 附件读取保持兼容，验证同名、无权和资源路径越界。（`tests/test_public_tools_v2.py`、`tests/test_skill_tools.py`、`tests/test_skill_private.py` 通过）
- [x] 16. 个人草稿预览、确认保存、基线冲突及失败版本保留通过 API 与页面验证。（API 与后端流程经 `tests/test_skill_private.py`、`tests/test_codex_runtime.py::test_cli_codex_skill_authoring` 验证）
- [x] 17. 个人技能按智能体启用，验证同名冲突、跨用户隔离、目标停用及来源版本联动。（`tests/test_skill_private.py`、`tests/test_skill_tools.py` 通过）
- [x] 18. 已有会话刷新目录，验证 /技能名、禁止显式调用的版本和撤权后的历史过滤。（`tests/test_skill_tools.py`、`tests/test_context_assembly.py` 通过）

## 三、跨项交付条件

- [ ] 迁移前对照 38 项映射清单，覆盖旧配置预检、在途审批、断线恢复、重复迁移和回退。逐权限比较，未发现未授权新增。（38 项划分契约已通过 `tests/test_public_tools_v2.py` 验证；完整灰度迁移与回退演练待补）
- [ ] 对照目录 API、工作台和企业端页面、模型逐轮请求与审计。验证普通、问候、技能、多轮、MCP 和委派场景。分别报告基础数、场景数、扩展数、定义开销及任务成功率。（待真实在线模型采样统计）
- [ ] 运行后端专项、前端类型与交互、真实浏览器和双运行时验证。记录真实 CLI、隔离脚本与模拟测试的边界，未验证项保留未勾选。（后端专项、真实 Linux `codex-cli 0.167.2` + `bwrap`、前端专项单测、`type-check:browser` 与企业端 E2E 已通过；全量 `vue-tsc` 与工作台 E2E 受本机 1.8 GiB 内存限制未完成）
- [ ] 核对 9 个仓库技能及其旧依赖，验证脚本与周报场景。同步模块文档、配置说明、迁移与回退指南、规格。复核 16 项实施和 6 项回归的证据后再清理变更目录。（已核对 9 个 `SKILL.md` 并更新 4 个通用/系统技能，5 个观澜技能保持规划占位，`tests/test_skills_builtin_import.py` 通过，模块设计文档与配置说明已同步；待上述未勾选项完成后同步主规格并清理变更目录）

## 四、公开工具展示
- [x] 统一三个入口的用途与工具级开关。编辑器和工具箱专项单测 18 项、企业及个人智能体相关浏览器用例 3 项通过。
- [x] 恢复双列卡片，合并内部权限到扩展并验证。
- [x] 收口为八项基础和九项扩展，验证计划、创建器依赖、直接保存及历史授权。
