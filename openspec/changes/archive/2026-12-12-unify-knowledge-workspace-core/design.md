## 架构决策

### 单一内容页

将 `workspace/src/views/knowledge/KnowledgeBase.vue` 迁入 `core/src/views/knowledge/KnowledgeBase.vue`。页面通过 `scope` prop 区分宿主：

- `workspace`：列表 `/platform/knowledge-bases`，详情 `/platform/knowledge-bases/:kbId`。
- `enterprise`：列表 `/knowledge`，详情 `/knowledge/:kbId/content`。

页面内部的知识库切换、面包屑、FAQ 子页面导航和设置入口全部通过 scope 生成路径，不写死工作台路由。

### 依赖迁移

知识库内容页依赖的组件、hooks、stores 和工具同步迁入 `core`，保持目录结构以减少相对导入变化：

- `core/src/views/knowledge/**`
- `core/src/components/{doc-content,document-preview,knowledge-processing-timeline,KBInfoPopover,KBSwitcherDropdown,FAQTagTooltip,ContextualGuide,EmptyState,picture-preview}.vue`
- `core/src/components/source-preview/**`、`core/src/components/upload-tasks/**`
- `core/src/hooks/{useKnowledgeBase,useMarqueeSelect}.ts`
- `core/src/stores/{ui,knowledge,settings,settingsStorage,uploadConfirm,uploadTasks,uploadQueue,uploadTasksCore,uploadTasksState}.ts`
- 页面闭包使用的通用工具迁入 `core/src/utils/`。

`core` 文件内部统一使用 `@nexus-web/core/...` 引用；工作台和企业的旧引用改为 core 路径。页面闭包之外的工作台代码若引用迁移后的通用组件/工具，也改为 core 路径。

### 权限

`toWeKnoraBase` 透传服务端 `can_edit`、`can_manage`。内容页优先使用这两个字段：

- `canEdit` 控制上传、重试、重新解析、删除文档、标签、目录写入、FAQ/Wiki 编辑和重新构建。
- `canMutateKnowledge` 在服务端 `can_edit` 为真时允许内容级批量操作。
- `canDownloadKnowledge` 维持现有更严格规则。

旧的 `orgStore` 共享权限和租户角色判断仅作为没有服务端布尔值的兼容回退。服务端仍在每次写入时复核权限。

### 应用宿主

- 工作台路由直接懒加载 `core` 页面。
- 企业端保留薄包装页 `KnowledgeContentPage.vue`，只渲染 `<KnowledgeBase scope="enterprise" />`，便于企业路由继续独立加载。
- 上传确认弹窗、手工知识编辑器和上传任务面板迁入 core 后，由两个应用的外壳挂载；企业端上传任务面板使用企业知识库详情路径。
- 企业目录页、创建/编辑、维护人、受众和删除逻辑不变。

### 数据访问

内容页继续使用 `core/src/api/knowledge-base` 的共享客户端。企业管理端依赖的服务端 admin 别名与员工路径指向同一组处理函数，因此不新增第二套内容 DTO。企业目录治理仍使用 `core/src/api/enterprise-knowledge.ts`。

## 风险与处理

- **移动文件导致引用遗漏**：迁移后用 `rg` 检查 `@/views/knowledge`、`@/components/doc-content` 等旧路径，并运行类型检查。
- **权限回退不一致**：服务端布尔值优先，旧逻辑只在字段缺失时执行；补充权限专项测试。
- **上传离开页面中断**：上传任务 store 和面板迁入 core，两端外壳都挂载，保持跨路由显示。
- **路由差异**：所有页面内导航通过 scope 生成；FAQ 子组件接收列表/详情路径，避免企业端跳到工作台。
- **应用边界**：构建边界插件继续禁止跨应用导入；core 只依赖 core、公共包和第三方包。
