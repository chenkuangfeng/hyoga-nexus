# Design: 知识库上传管理界面 WeKnora 对齐

## 参考来源

- 固定版本 WeKnora `frontend/src/views/knowledge/KnowledgeBase.vue`：页头、页签与空态布局。
- 固定版本 WeKnora `frontend/src/views/knowledge/components/UploadConfirmDialog.vue`：上传确认弹窗外壳、文件区、设置侧栏、内容区与页脚。
- Nexus 现有 `apps/web/workspace/src/components/upload-tasks/UploadTasksPanel.vue`：上传任务面板的状态、尺寸、色彩和动效。
- Nexus 现有共享文档组件：`KbDocumentToolbar.vue`、`DocumentListView.vue`、`KbFolderTree.vue`。

## 页面结构

企业内容页保持现有业务与路由，只把页头和页签改为 WeKnora 的层级：

```text
document-header
└── document-header-title
    ├── document-title-row
    │   ├── breadcrumb
    │   ├── separator
    │   └── kb-view-tabs
    ├── document-subtitle
    └── document-hint (Wiki 来源说明)
```

页签沿用 WeKnora 的 `secondarycontainer` 底、白色 active 卡片、品牌色文字和 28px 高度。错误提示仍用状态驱动；上传进度使用右下角任务面板，不再占用标题下方布局。

## 上传确认弹窗

弹窗统一使用 WeKnora 的 `92vw / max-width:1160px / height:85vh / max-height:750px` 外壳。企业端 `useLibraryDefaults` 只改变右侧内容，不改变弹窗外壳：

- 左侧文件区继续显示批次、目标目录、文件列表和继续添加入口。
- 中间设置侧栏在默认模式只显示一个静态“解析配置”项。
- 右侧内容区显示“解析配置 / 使用知识库默认配置”，并用只读设置行展示知识库分块大小、分块重叠和当前标签状态。
- 底部继续保留取消与确认按钮；关闭按钮增加品牌色 `focus-visible` 轮廓。

企业知识库响应可在基础 DTO 中解析可选的 `chunking_config.chunk_size` 与 `chunking_config.chunk_overlap`；缺少时显示破折号，不推断其他配置。上传仍提交空 `processConfig`，由后端按知识库默认值解析。

## 共享列表修复

`DocumentListView.vue` 中更多按钮和错误文本的选择器恢复为独立规则：悬停、菜单打开或选中行只控制 `.row-more-btn` 的不透明度；`.row-file-error` 独立设置错误色和换行。

## 兼容与边界

- 窄屏下弹窗继续按 WeKnora 的 `max-width:800px` 规则堆叠，文件区、设置侧栏和内容区不重叠，页脚按钮保持可见。
- 页签、关闭按钮、设置项保持键盘焦点可见；图标均标记为装饰或配可读标签。
- 不新增第二套组件库，不跨应用导入 workspace 组件。
