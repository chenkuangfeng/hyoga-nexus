# 双应用资源编辑、工具、技能与记忆

## 双应用资源入口及编辑容器

工作台 Settings 只导入 GeneralSettings、UserProfile、NexusMemorySettings 与旧书签迁移说明，所有角色都不提供空间、模型、工具等设置导航。UserMenu 使用 UI store 弹出设置，保留底层路由；SettingsModalShell 提供焦点循环和关闭后焦点恢复。工作台目录直接读取可见知识库和智能体，使用请求代次隔离身份切换；资源变更通知合并后刷新。知识库内容页位于 `core/src/views/knowledge/KnowledgeBase.vue`，员工工作台与企业内容路由共同加载；页面通过 `scope` 生成列表、详情和 FAQ 导航，并以服务端 `can_edit`、`can_manage` 控制内容维护与治理按钮，旧的共享授权和角色判断只作为字段缺失时的兼容回退。普通 POST knowledge/bases 校验成员身份后返回 Forbidden；admin 创建接口保留 enterprise_kbs:manage 授权，无数据库迁移、不改变已有库归属。

useEditorPresentation 在 core 提供管理端注入的 modal/route/drawer 偏好。EditorDialog、SettingDrawer 与 SettingsModalShell 消费该偏好；没有注入的员工或嵌入页面保留自身行为。路由模式通过 editor 查询参数增加历史，浏览器返回发出关闭；关闭删除该参数。仅编辑位置查询变化不重新加载管理权限，账号/企业变化仍使上下文失效。编辑位置使用组件独立标识，关闭、卸载及迟到导航只清理自身位置，不能影响随后打开的其他编辑器。界面偏好属于当前用户当前浏览器，不作为服务端权限事实。

会话页 NexusChatPage 顶部显示左对齐的“对话 / 轨迹 / 产物”标签。轨迹按 Run 最近活动倒序分组，每个 Run 有独立的折叠按钮，标题分别显示会话内的 Run 编号与主模型轮数。模型请求行分别显示请求序号与 Runtime 轮次，同轮重试及辅助请求不重复计轮。组内按时间正序排列，首条输入与追加消息均可单独查看。模型请求独立成行并列账，工具通过 call id 配对单次结果；记忆从请求快照的 user_memory 块提取并按 Run 去重。表格固定活动、内容、时间、Token 四列和 30px 行高；未选中时铺满区域，选中后显示五类聚焦详情，长内容在面板内部滚动。产物标签复用受认证预览与下载；嵌入式聊天保留紧凑对话。

| 页面/组件 | WeKnora e1f9a6166 来源 | Nexus 必要适配 |
| --- | --- | --- |
| 企业智能体与知识库目录 | views/agent/AgentList.vue、views/knowledge/KnowledgeBaseList.vue、components/ResourceListToolbar.vue、components/css/resource-card.less | `ResourceManagementDirectory` 沿用标题同行操作、左侧目录范围与右侧搜索、20px/28px 内容留白、260px 最小卡宽及 10px 间距。名称排序在当前已加载目录执行，范围及数量来自企业接口。`ResourceDirectoryCard` 保留类型图标、右上更多操作与底部指标，企业管理动作沿用现有授权 |
| 企业知识库内容 | views/knowledge/KnowledgeBase.vue | 员工工作台与企业端共用 `core` 页面，企业宿主只传入 `scope="enterprise"`。使用面包屑、知识库切换、标题行分段页签及内容工具栏；Wiki 来源说明使用标题下轻量提示。文档、问答、Wiki、图谱和图片库继续使用同一套 Nexus 交互，按钮由服务端 `can_edit`、`can_manage` 控制 |
| ModelsPage | views/settings/ModelSettings.vue | 同行标题操作、类型标签、搜索与紧凑卡片。卡片可编辑、复制和删除，连接测试位于编辑抽屉。 |
| ModelEditorDialog | components/ModelEditorDialog.vue、components/settings/SettingDrawer.vue | 以模型为单位编辑接入，复用企业模型版本、加密凭据和草稿测试契约。 |
| ModelDebugDrawer | components/ModelDebugDrawer.vue | 使用已保存版本执行文本、图像或音频调试。 |
| SkillsPage | ToolCatalogPage.vue、views/settings/SkillSettings.vue | 采用与工具管理一致的分组标题、开关与卡片网格样式，按「系统技能 / 我的技能 / 待审核技能」三组展示；保留内置技能批量/单项启停、安装、版本扫描/导出、个人私有技能管理与抽屉内纯文本投稿审核 |
| NexusToolboxMcp | ToolCatalogPage.vue、views/settings/McpSettings.vue | 采用与工具管理一致的分组标题、整组/单项开关与卡片网格样式，保留搜索、新增、编辑、删除、发现及逐工具授权、风险与审批规则 |
| EndpointsPage | views/integrations/McpServerIntegrationSettings.vue、components/css/channel-panel-list.less | 保留发布卡片及操作菜单；签发、轮换、撤销及一次性令牌使用 Nexus 契约 |
| GraphStoresPage | components/css/provider-card.less、views/knowledge/settings/GraphSettings.vue | 原版图谱设置属于单知识库，没有企业图存储登记页；企业页沿用提供方卡片和配置容器，不伪造图抽取功能 |
| SpaceMemorySettings | views/settings/MemoryWorkspaceSettings.vue | 使用既有空间记忆契约、企业模型目录与显式保存；身份变化丢弃旧请求，无定时延迟写入 |

企业组织和用户管理共用管理端 `OrganizationTree.vue`。组织维护只读节点目录，依据直接子节点展示列表。删除是否允许仍由后端校验历史成员关联。用户管理复用已授权的成员目录作为分配候选，按节点成员接口过滤当前列表，权限或身份变化后清理筛选、编辑及待确认操作。表格和编辑交互参照 WeKnora e1f9a6166 的 `TenantMembers.vue` 与 `OrganizationSettingsModal.vue`，组织树采用 Nexus 的单根节点契约。

员工设置使用 `Settings.vue` 的原有专用尺寸和内容留白。管理端系统设置按员工 `GeneralSettings.vue` 使用标题、说明、设置行和同宽控件，两端复用 `BrandColorPicker.vue`，窄屏按可用空间换行。

### 公开工具展示与启停

工作台工具箱、企业工具目录与共享智能体编辑器复用 `core/src/utils/toolPresentation.ts`。沿用 WeKnora `views/agent/AgentEditorModal.vue` 的标题、开关和风险标签，公开工具只展示一条用途说明和一个启停入口。审批和高风险按所含操作汇总。旧目录保留分组能力。新版使用 WeKnora 工具卡片布局，基础和扩展各自按两列展示，720px 及以下单列。企业工具维护使用原有空间停用/恢复接口，批量停用前确认；失败刷新服务端状态，作用域切换停止后续请求。智能体编辑器的技能分配界面对齐工具分配格式，按分组总开关、两列技能卡片（独立开关与标签）及底部已分配技能预览呈现，切换技能同步补齐当前空间已启用的所需工具并保留不可见历史绑定。

工具箱的工具管理与 MCP 服务注册页不展示页首说明，工具管理不提供手动刷新按钮。MCP 注册隐藏说明提示并保留搜索、新增、发现及管理操作；权限提示和操作错误继续展示。共享 MCP 目录的其他入口沿用原有说明展示。

### 从当前会话整理私有技能

工作台聊天页沿用 WeKnora `views/chat/index.vue` / `components/ChatHeader.vue` 的会话标题栏布局，增加“整理为技能”操作。仅当当前会话智能体版本的工具绑定包含 `search_skills`、`manage_skill`、`save_skill`，会话已有用户消息、Run 空闲且未阻塞并且不是嵌入模式时显示。点击后以本地化指令调用原有 `sendText` 提交普通用户消息；模型被要求只从已验证的对话内容生成新私有草稿，编写完成后直接保存。保存仍经写入策略、私有技能扫描和版本/构建流水线；本功能不自动修改已发布技能或启动后台复盘。

### Workspace 我的记忆分区

`NexusMemorySettings.vue` 对照 WeKnora 固定版本 `e1f9a6166` 的 `frontend/src/views/settings/MemorySettings.vue` 列表工具栏、状态标签、记忆卡片和添加弹层；个人页不承载记忆策略配置，状态依次为生效中、待确认、自动提炼、归档。归档列表来自 owner-scoped `list_memory` 返回值；自动提炼复用主题跟踪数据。类别含事实、偏好、个人信息、长期关注、在办事项，旧 `memory` / `sop` / `profile` 数据继续兼容。智能体编辑器在模型配置之后提供独立记忆区；偏好和个人信息默认常驻，其他类别只通过主动召回或受授权的记忆工具加载。
