# 设计：参考 pi 优化智能体工具常驻暴露面 (2026-11-29-tool-surface-optimization)

## 架构与策略调整

### 1. 常驻核心工具集（Non-deferrable Tools）重新收敛

在 `nexus_tools.builtins.registration` 中维护的 `_DEFERRABLE_BUILTINS` 集合决定了渐进加载触发后哪些工具被折叠进 `tool_search`/`tool_describe`/`tool_call` 桥接，哪些工具直接作为首选暴露给大模型。

调整前后对比：

| 工具名称 | 调整前状态 | 调整后状态 | 调整理由 |
| :--- | :--- | :--- | :--- |
| `sandbox_edit_file` | Deferrable（延迟） | **Non-deferrable（常驻）** | 契合 `pi` 的 `edit` 理念，精准替换代码块，省 Token 且安全 |
| `sandbox_list_files` | Non-deferrable（常驻） | **Deferrable（延迟）** | 契合 `pi` 的 `bash` 理念，工作区列文件由 `sandbox_exec` 兜底 |
| `read_memory` | Non-deferrable（常驻） | **Deferrable（延迟）** | 常驻保留 `search_memory` 即可，避免读和搜工具并存冗余 |

### 2. 优化后智能体默认工具面

对于一个未绑定独立知识库的默认 Native 智能体，直接传递给模型的工具列表变为：
* **工作区四大件（匹配 pi）**：`sandbox_exec`、`sandbox_read_file`、`sandbox_write_file`、`sandbox_edit_file`
* **基础交互与流控**：`ask_user`、`todo`、`update_working_checkpoint`、`read_tool_output`
* **记忆与技能入口**：`search_memory`、`skill_search`、`load_skill`、`exec_skill`
* **动态桥接工具**：`tool_search`、`tool_describe`、`tool_call`

### 3. 向后兼容性保障

- 注册中心所有 38 个工具的注册逻辑、参数 Schema、权限审批门控不变；
- 延迟加载的工具在模型需要时仍可经由 `tool_search` 发现并通过 `tool_call` 顺利执行；
- 智能体配置与前端无需迁移。
