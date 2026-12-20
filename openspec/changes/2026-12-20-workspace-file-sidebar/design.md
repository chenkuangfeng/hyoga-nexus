# 工作区文件右侧栏设计

## 路径与只读规则

工作区文件以工作区根为虚拟根，API 路径统一使用以 `/` 开头的相对路径，例如 `/project/report.md`、`/sessions/<会话>/outputs/a.txt`。根路径 `/` 表示 `WorkspaceLayout.workspace`。

| 路径 | 访问 |
| --- | --- |
| `sessions/`、`home/`、`skills/` 及其子树 | 只读 |
| 任意层级的 `AGENTS.md`、`AGENTS.override.md` | 只读 |
| 符号链接 | 只读，目标必须仍在工作区内 |
| `data/`、`tmp/`、`project/` 和自定义目录中的文件 | 可读写、可删除 |

只读判定由 `nexus_core.workspace` 提供固定清单，Sandbox 的文件浏览器与 API 共用，前端不自行计算。受管目录继续参与配额统计，但删除和保存请求在服务端拒绝。

## 文件操作

`nexus_sandbox.workspace_browser.WorkspaceBrowser` 负责宿主文件操作：

- 路径解析复用 `nexus_sandbox.paths.resolve`，新增 `deny_managed=False` 仅供浏览器显式启用；仍然拒绝 `..`、NUL、Windows 非法字符、真实路径越界和跨根链接。
- 写入在目标目录内使用临时文件加 `os.replace` 原子替换，并持有与 Worker 相同的用户级变更租约 `leases.session_name(tenant_id, "user-<user_dir>")`。
- 保存前按工作区配额检查新增字节；读取和写入沿用 `MAX_READ_BYTES` / `MAX_WRITE_BYTES` 上限。
- 列表返回目录项、文件项和链接项。目录不递归；返回项数上限 1000，超出时标记截断。
- 修订号使用 `mtime_ns:size`。保存请求必须携带读取时的修订号；文件已变化返回 `workspace_file_conflict`。
- 删除只接受普通文件；目录、链接目标和越界路径拒绝。
- 下载只返回普通文件字节，响应使用 `Content-Disposition: attachment` 与 `nosniff`，不在浏览器内联渲染。

二进制文件不进入文本预览：读取返回 `binary=true` 与空正文，界面改为下载入口；图片可由前端下载后生成本地 Blob URL 预览。

## API

前缀 `/api/v1/tenants/{tenant_id}/workspace`，全部要求当前空间有效成员身份，并只解析调用者自己的用户工作区。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/files?path=/` | 列出目录项与只读状态 |
| GET | `/files/content?path=...&start_line=1&max_lines=2000` | 读取文本窗口、修订号和只读状态 |
| PUT | `/files/content` | 保存完整文本，携带 `revision` |
| DELETE | `/files?path=...` | 删除普通文件 |
| GET | `/files/download?path=...` | 下载文件字节 |

列表响应包含 `path`、`parent`、`readonly`、`readonly_reason`、`truncated` 和 `entries`。每个条目包含 `name`、`path`、`kind`（`dir`/`file`/`symlink`）、`size`、`modified_at`、`readonly` 和 `readonly_reason`。

错误码映射：路径非法 `400`，不存在 `404`，只读 `403`，修订冲突 `409`，超大文件 `413`，二进制预览 `415`。保存、删除和下载写入审计 `workspace_file.saved`、`workspace_file.deleted`、`workspace_file.downloaded`。

## 前端

- 外壳 `views/platform/index.vue` 在路由区之后追加 `WorkspaceSidebar`，作为与左侧栏并列的第三个 flex 子项。折叠宽度 48px，展开默认 340px，可在 280–480px 之间拖动；展开/折叠和宽度保存在工作台本地偏好。
- 桌面默认展开，窗口宽度小于 1100px 时首次自动折叠；折叠后保留可聚焦的展开按钮。展开时左缘使用现有 `PanelResizeHandle`。
- 面板内部两级视图：目录浏览（面包屑、刷新、条目列表）与文件详情（返回、大小/修改时间、下载、编辑、删除）。只读条目显示锁标识并禁用写操作；服务端拒绝时显示明确错误。
- 文本详情使用等宽文本域编辑，保存时携带修订号；冲突提示重新加载。删除使用确认对话框，成功后返回上级目录并刷新。图片使用下载 Blob 预览；其他二进制仅提供下载。
- 列表在展开、重新可见、手动刷新和变更成功后加载；展开状态下每 10 秒静默刷新目录列表，详情编辑期间暂停。请求序号防止旧响应覆盖新目录。
- 新增 API 客户端在 `core/src/api/workspace-files.ts`，面板状态在 `workspace/src/stores/workspacePanel.ts`，展示组件在 `workspace/src/components/workspace/`。文案进入六种语言；窄屏仅保留折叠栏，键盘可完成展开、目录跳转、打开和返回。

## 验证

- 后端：路径越界、软链接逃逸、只读目录与指令文件、冲突保存、超限、配额、删除目录拒绝、并发租约和下载响应头。
- 前端：目录加载与过期响应、只读禁用、编辑保存冲突、删除确认、下载、折叠/展开与宽度持久化。
- 浏览器：工作台内打开右侧栏、进入子目录、预览和下载普通文件、只读目录不可编辑；窄屏不产生横向滚动。
