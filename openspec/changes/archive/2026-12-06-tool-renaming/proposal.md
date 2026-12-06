# 提案：内置工具重命名，去除「工具—沙箱」耦合 (2026-12-06-tool-renaming)

## 背景

内置工具名里有两类问题：

1. **`sandbox_` 前缀绑定执行位置**：`sandbox_exec`、`sandbox_read_file` 等 9 个工具把「沙箱」写进了工具名。但 `local` 已经是执行环境 backend 之一（`nexus_sandbox.settings.BACKENDS`），工具实际跑在哪个环境由智能体绑定的 profile 决定，不是工具自身的属性。前缀名误导模型、也让命名和「执行环境」抽象不一致。
2. **`exec` 歧义、名词/动词前置不一致、技术黑话**：`exec`（Python `exec()` / Unix `exec`）、`skill_search`（与 `search_memory` 风格不一致）、`grep_chunks`（Unix 黑话）、`cronjob_*`（实现术语）等。

`2026-11-29-tool-surface-optimization` 已经沿用 pi 的 `bash / read / edit / write` 四大件哲学，但明确「不改名」。本提案把改名落地，使工具名只表达动作、不表达执行位置，与「执行环境」抽象（local 也是一等 backend）对齐。

## 目标

1. 按 P0/P1/P2 三档重命名 20 个内置工具（见 design 映射表）；
2. 向后兼容：旧名进入 `RETIRED_TOOL_NAMES`，已保存的智能体版本与前端旧绑定不报错、但运行时忽略（沿用 `run_skill_script → exec_skill` 的既有迁移机制）；
3. 同步前端工具展示、按名判断的后端逻辑、测试与文档。

## 范围

- **改名 20 个工具**（P0 11 个 + P1 4 个 + P2 5 个），其余工具名不变。
- **不改**工具组名（`sandbox` 组暂保留，组名属于内部展示与门禁，随「执行环境」抽象单独提案再改）。
- **不改**工具 schema、权限、门禁、风险语义；只改名字与按名判断的引用。

## 非目标

- 不做「执行环境」抽象的门禁重构（`sandbox_accepted` → 执行环境可用性）；
- 不去除技能 `execution: sandbox/local` 声明；
- 不合并 `allow_local` / `allow_local_scripts`。

以上留待后续「执行环境统一」提案。
