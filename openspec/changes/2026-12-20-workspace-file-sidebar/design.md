# 工作空间右侧栏与运行态剥离设计

## 物理目录分层与访问边界

宿主机用户根 `tenants/<tenant>/users/<user>/` 划分为两个平级目录：

| 宿主机目录 | 职责与挂载契约 | 右侧栏可见性与配额 |
| --- | --- | --- |
| `workspace/` | 纯用户工作空间，挂载为沙箱 `/workspace`；`workspace/data/` 同时暴露为 `$NEXUS_DATA_DIR`。推荐语义子目录为 `projects/`、`data/`、`uploads/`，用户也可在 `/` 根下自由维护文件与文件夹。 | 直接作为右侧栏虚拟根 `/`，全部普通文件可读写，真实字节计入个人配额 |
| `runtime/` | 内部运行态：`home/`（沙箱 `$HOME`）、`tmp/runs/<run_id>/`、`tmp/skills/<session>/`（挂载为 `/drafts`）、`skills/<name@hash12>/`（私有技能投射缓存）、`sessions/<session>/outputs/`（挂载为 `/outputs`）、`.codex/`、`publications/`。 | 不在右侧栏暴露，不计入个人工作空间文件配额 |

兼容与防护规则：
- `WorkspaceLayout.migrate_legacy()` 在持有用户变更租约时，将旧布局遗留在 `workspace/` 下的非链接目录 `sessions`、`home`、`skills`、`tmp`（若 `runtime/` 下对应目录尚不存在）原子迁移至 `runtime/`，并将旧 `workspace/project`（若 `workspace/projects` 尚不存在）迁移为 `workspace/projects`。
- `MANAGED_DIRECTORIES = frozenset({"skills", "sessions", "home", "tmp"})` 继续作为沙箱 `/workspace` 首段保留名拦截模型伪造路径；`BwrapBackend` 与 `DockerBackend` 仅当宿主 `workspace/` 下仍存在同名遗留项时才挂载只读 tmpfs 遮罩，避免在干净工作空间内反向创建空挂载点目录。
- `WorkspaceBrowser` 默认隐藏 `.jobs`、`.DS_Store`、`__pycache__` 及遗留受管目录名；符号链接保持只读且目标必须位于 `workspace/` 内。
- 模型执行侧（沙箱文件工具与 Codex 权限配置）继续保护 `AGENTS.md` / `AGENTS.override.md` 不被模型静默篡改；右侧栏面向已认证的工作空间所有者本人，允许正常查看、创建、编辑、重命名和删除。

Native 系统提示词 `## Workspace` 与上述结构对齐，明确说明 `/workspace`（含 `/workspace/projects`、`/workspace/data`、`/workspace/uploads` 及根目录自定义文件）直接呈现在用户右侧栏，本轮最终交付物写入 `/outputs`。

## 文件操作与配额

`nexus_sandbox.workspace_browser.WorkspaceBrowser` 负责宿主 `workspace/` 文件操作：

- 路径解析复用 `nexus_sandbox.paths.resolve`，拒绝 `..`、NUL、Windows 非法字符、真实路径越界、硬链接和跨根符号链接。
- 写入、新建、上传、移动、复制与删除均持有与 Worker 相同的用户级变更租约 `leases.session_name(tenant_id, f"user-{user_dir}")`，写入采用同目录临时文件加 `os.replace` 原子替换。
- 保存、新建、复制和上传前按 `workspace/` 真实用户文件字节检查配额（忽略运行噪音目录）；读取和文本保存沿用 `MAX_READ_BYTES` / `MAX_WRITE_BYTES`，上传与产物另存沿用 `MAX_FILE_BYTES`。
- 修订号使用 `mtime_ns:size`。编辑保存、移动与复制源校验均携带修订号，冲突返回 `workspace_file_conflict`（HTTP `409`）。
- 删除支持普通文件与**空目录**：根目录 `/` 与符号链接拒绝删除；非空目录返回 `workspace_directory_not_empty`（HTTP `409`），提示先清空目录内容。
- 下载仅返回普通文件字节，强制 `Content-Disposition: attachment` 与 `X-Content-Type-Options: nosniff`。

## API 契约

### 1. 工作空间文件接口（前缀 `/api/v1/tenants/{tenant_id}/workspace`）

全部要求当前空间有效成员身份，仅解析调用者本人的 `WorkspaceLayout.workspace`。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/files?path=/` | 列出目录项（目录优先、名称排序，上限 1000 项）与只读状态 |
| GET | `/files/content?path=...&start_line=1&max_lines=2000` | 读取文本行窗口、修订号、二进制标记和只读状态 |
| PUT | `/files/content` | 携带 `revision` 保存完整文本 |
| DELETE | `/files?path=...` | 删除普通文件或空目录，清理对应个人索引 |
| GET | `/files/download?path=...` | 以附件方式下载普通文件字节 |
| POST | `/files/actions` | 执行 `create`、`mkdir`、`copy`、`move`（含重命名）、`favorite`、`visit` |
| POST | `/files/upload?path=...` | 上传文件至指定虚拟路径（默认当前目录或 `/uploads/<文件名>`） |
| POST | `/files/save-artifact` | 将有权限读取的指定 `artifact_id` 校验摘要后另存为工作空间独立文件 |
| GET | `/overview?category=recent\|favorites\|search\|saved\|usage` | 分页查询最近访问、收藏、文件名搜索、已另存产物映射与真实配额用量 |

### 2. 只读个人技能文件预览接口（前缀 `/api/v1/tenants/{tenant_id}`）

复用现有 `GET /my-skills`（列出本人私有技能与草稿及 `latest_state` / `latest_error`）和 `GET /my-skill-drafts/{name}`（预览草稿 `skill_md` 与 `files`），新增：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/my-skills/{skill_id}/files?version=...` | 只读读取本人指定私有技能版本（缺省取最新版本，含构建中或失败版本）的元信息、`build_state`、`build_error`、`skill_md` 与附属文件字典 `files` |

## 对话引用与会话删除保护

- 消息提交支持可选 `file_refs`：
  - **授权产物引用**（`artifact_id`）：服务端解析为虚拟路径 `/references/<artifact_id>` 并记录版本 `sha256`；运行期由 `ReferenceReader` 在每次 `read_file` 时重新校验成员权限与内容摘要，只读按页返回，不投射到可写目录。
  - **本人工作区文件引用**（`path` + `revision`）：服务端解析为 `/workspace/<相对路径>`；Worker 启动前由 `ReferenceReader.check()` 校验归属与文件存在性，运行期交由沙箱原生 `/workspace/...` 读写，**不在后续 `read_file` 中锁定初始修订号**，从而保证「让 AI 修改」先 `edit_file` 再 `read_file` 复查的完整闭环。
- 产物另存成功后在 `workspace_files` 表记录 `(tenant_id, user_id, path_key) -> (path, artifact_id, revision)`。会话删除确认对话框对比本会话产物列表与仍有效的已另存 `artifact_id`，若存在未另存产物则明确列出并允许取消、跳转右侧栏另存或确认继续删除。

## 前端右侧栏架构

- 外壳 `views/platform/index.vue` 挂载 `WorkspaceSidebar`（折叠 48px，展开默认 340px，可拖拽 280–480px，窄屏 `<1100px` 抽屉覆盖且首次自动折叠）。
- 会话页 `NexusChatPage.vue` 顶栏移除独立「产物」Tab，仅保留「对话」「轨迹」；消息交付物卡片与引用芯片点击后调用 `workspacePanel.locate(...)` 自动展开右侧栏并定位目标。
- 右侧栏内部采用直观的扁平布局：
  1. **顶栏与全局搜索框**：搜索工作空间文件名（在 `[技能]` 分段下同时过滤技能与草稿名）。
  2. **当前对话折叠区**（存在活跃 `sessionId` 时显示）：汇集本会话待发/已引用的文件、当前会话 AI 交付物（带数量徽标与一键「另存」）、以及当前智能体下最新生成/草稿态技能快捷入口。
  3. **五分段切换栏**：
     - **`文件`（默认）**：直接展示 `/` 根目录文件树与面包屑，提供 `[+ 新建]`（新建文件 / 新建文件夹）与 `[上传]`，条目菜单支持引用到对话、让 AI 修改、收藏、重命名、移动、复制、下载、删除。
     - **`最近` / `收藏`**：按访问时间或收藏标记展示个人文件快捷列表。
     - **`产物`**：复用 `NexusArtifactPanel`（`all` 范围）分页浏览当前空间可见历史会话产物，标注已另存状态并提供一键另存与引用。
     - **`技能`（只读）**：展示本人草稿与已保存私有技能，直观呈现 `草稿`、`就绪 vN`、`构建中`、`构建失败` 标签（当前对话智能体归属技能优先展示）；点入单个技能后以只读目录树浏览 `SKILL.md`、`scripts/`、`references/` 等文件并预览代码、下载单文件或点击「让 AI 修改此技能」预填对话指令。
  4. **底部存储配额条**：展示 `used_bytes / quota_bytes` 真实用户文件占用。
