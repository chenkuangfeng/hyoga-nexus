# 设计：参考 pi 优化智能体工具常驻暴露面 (2026-11-29-tool-surface-optimization)

## 架构与策略调整

### 1. 常驻核心工具集（Non-deferrable Tools）重新收敛

在 `nexus_tools.builtins.registration` 中维护的 `_DEFERRABLE_BUILTINS` 集合决定了渐进加载触发后哪些工具被折叠进 `tool_search`/`tool_describe`/`tool_call` 桥接，哪些工具直接作为首选暴露给大模型。

为实现每次请求模型仅携带 8 个工具的目标，将常驻工具收敛至最核心的 5 个基座工具（`ask_user` + pi 沙箱四大件），其余所有业务工具统一纳入 `_DEFERRABLE_BUILTINS` 延迟集：

- **5 个常驻基座**：`ask_user`、`sandbox_exec`、`sandbox_read_file`、`sandbox_write_file`、`sandbox_edit_file`
- **全部其他工具延迟**：`todo`、`checkpoint`、`memory`、`skills`、`knowledge`、`sandbox_list_files` 等全部纳入延迟集。

### 2. 优化后智能体默认工具面（精确 8 个）

触发渐进加载后，大模型请求每次仅暴露以下 **8 个工具**：
1. `ask_user`（人机交互 / 澄清确认）
2. `sandbox_exec`（终端命令 / bash 兜底）
3. `sandbox_read_file`（精准读取）
4. `sandbox_edit_file`（精准打补丁 / 局部修改）
5. `sandbox_write_file`（新建文件）
6. `tool_search`（动态发现所有延迟业务工具）
7. `tool_describe`（按需查看具体延迟工具的 Schema）
8. `tool_call`（动态执行延迟业务工具）

### 3. 向后兼容性保障

- 注册中心所有 38 个工具的注册逻辑、参数 Schema、权限审批门控不变；
- 延迟加载的工具在模型需要时仍可经由 `tool_search` 发现并通过 `tool_call` 顺利执行；
- 智能体配置与前端无需迁移。
