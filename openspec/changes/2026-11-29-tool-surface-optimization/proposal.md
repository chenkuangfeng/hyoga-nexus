# 提案：参考 pi 优化智能体工具常驻暴露面 (2026-11-29-tool-surface-optimization)

## 背景

参考开源 coding agent 项目 `pi`（Mario Zechner 开发）的核心设计哲学——**正交原子化与 Bash 兜底**，智能体在工作区内的核心生产力依赖于清晰的 4 大操作：
1. `bash`（终端命令执行 / 环境交互）
2. `read`（文件读取）
3. `edit`（精确文本/代码局部替换）
4. `write`（新建文件）

当前系统内置 38 个工具，在开启渐进式加载（`tool_search_min_tokens`，默认 2500）时，默认会将部分工具延迟为桥接工具。然而目前的常驻暴露策略存在以下问题：
1. **核心编辑工具被延迟**：`sandbox_edit_file`（精确文本替换）目前被归入 `_DEFERRABLE_BUILTINS`，导致模型无法直接调用，只能被迫全量 `sandbox_write_file` 覆写，浪费 Token 且易发生截断与格式损坏；
2. **重叠工具占据常驻槽位**：`sandbox_list_files` 占据了常驻槽位，而列出文件和目录完全可通过 `sandbox_exec`（`ls`/`find`）完成；
3. **记忆工具冗余**：`read_memory` 与 `search_memory` 同时常驻，造成模型选择困惑。

## 目标

1. **补齐工作区四件套**：将 `sandbox_edit_file` 提拔为常驻高频工具（Non-deferrable），让大模型在不需要三步桥接的情况下直接使用局部精确修改；
2. **精炼常驻工具集**：将 `sandbox_list_files` 与 `read_memory` 移入 `_DEFERRABLE_BUILTINS`，降低直接暴露给模型的工具数量与复杂度，引导模型优先使用终端命令与记忆搜索；
3. **向后兼容**：不改变任何已有工具的名称、接口协议与权限校验，历史智能体版本及前端工具绑定不受任何影响。
