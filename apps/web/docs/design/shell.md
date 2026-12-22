# 应用边界、路由与登录

员工工作台外壳为 `workspace/src/views/platform/index.vue`，左侧为 `workspace/src/components/menu.vue`，右侧为业务路由与共享的设置、上传任务、命令面板等组件，路由之后是全局工作区文件右侧栏 `workspace/src/components/workspace/WorkspaceSidebar.vue`。路由在 `workspace/src/router/index.ts`，登录入口为 `/login`，会话地址为 `/platform/chat/:chatid`。认证与当前企业由 `core/src/stores/auth.ts` 统一管理，左侧栏偏好由 `core/src/stores/ui.ts` 管理，右侧栏偏好由工作台 `workspace/src/stores/workspacePanel.ts` 管理。未知地址使用公共 404 页面；独立企业管理应用部署于 `/enterprise/`。生产反向代理需分别为 `/`、`/enterprise/` 和 `/embed/` 配置静态回退，并将 `/api/`、`/wecom/` 转给 API。

## pnpm workspace

`core`、`workspace`、`enterprise` 使用唯一锁文件与 `pnpm-workspace.yaml` 的 catalog。`tsconfig.base.json` 开启严格类型检查；两个 Vite 配置调用根 `createWebConfig` 工厂，统一 API 代理、PDF WASM 复制和依赖拆包。工作台保留主页面和 embed 两个入口，管理应用 base 为 `/enterprise/`。

员工应用使用 `workspace/src`、`workspace/public`；公共 API、认证、主题、编辑器及渠道组件抽到 `core/src`，公共包不引用应用。应用用 `@nexus-web/core/...` 访问公共源码，Vite 排除其依赖预构建并统一 Vue 实例。登录、改密保留原有组件与流程，管理应用登录后进入本应用首页。

工作台恢复浏览器缓存的会话时，首次进入受保护路由前通过 `GET /api/v1/auth/me` 校验身份与所选空间。工作台和管理端共用失效处理：该接口对当前选择的空间返回 404 时清理本地会话，并由路由返回登录页。开发模式会重新免密登录并保存服务端返回的空间 ID，密码模式显示登录表单。

命令面板在打开时加载知识库和智能体候选，会话候选直接读取侧栏缓存。工作台首屏挂载面板时不为这两个候选列表发请求。

当前企业空间的 owner 和管理员由服务端获得 `enterprise` 应用入口。工作台沿用 WeKnora `UserMenu.vue` 的底部菜单布局，在设置下方显示「企业管理」链接。链接在新标签页打开，原工作台保留当前路由和页面状态。生产反向代理和工作台开发代理均提供同源 `/enterprise/`，独立应用读取同一浏览器会话及所选企业，并重新请求 `/auth/me` 校验入口资格。治理操作继续使用原 API 权限。

工作台沿用 WeKnora `menu.vue` 的侧栏图标布局。知识库和智能体的未选中图标由 `core` 静态导入，当前项使用工作台图标蒙版显示品牌色。侧栏折叠后保留图标、可访问名称和键盘导航。

`stores/entries.ts` 按当前企业查询应用入口；不存在的企业、缺失 entries 的旧缓存返回空入口。`scripts/check-boundaries.ts` 检查静态导入、导出和动态导入的方向。管理端智能体目录承接渠道入口，MCP endpoint 归发布集成；员工端不挂载这些页面。管理端已接入权限外壳、企业/组织/成员/角色治理、策略、智能体与知识库管理、模型与 MCP、存储/检索、工具与技能、渠道、用量、运行状态及审计页面。智能体与知识库完整编辑器及 IM 面板由 core 复用。embed 服务端契约与 MCP 个人 endpoint 尚未完成；双应用完整构建/浏览器验收和工作台产物隔离仍待 E2.8。

认证恢复只使用已有令牌，不尝试桌面自动初始化。注册表单按是否持有邀请令牌分流：自助注册发送企业名称与编码，邀请注册只发送邀请与账号字段。两应用共用 404 页面，旧设置参数归一到 `general` 并移除旧 `panel` 参数。工作台改密路由先经过认证，临时密码账号先改密，避免初始化豁免绕过认证。

管理应用只承载本应用的路由；邀请与无企业身份的开户入口以原始 `fullPath` 转交员工应用，保留邀请参数。两个应用的未知路径使用共用 404 组件。

普通聊天的工具结果卡片和资源刷新通知继续沿用原契约。`workspace/src/stores/pageDrafts.ts` 只管理 `open_page` 结果交给模型/MCP 编辑器的一次性草稿；不存储会话、面板布局或凭据，账号/企业切换时同步清空。同一身份的令牌刷新不丢弃待编辑草稿。智能体和自动化使用的写入授权级别契约保留。

## 企业管理主框架与内容样式

企业管理主框架以当前 workspace 的 `menu.vue` 与 `UserMenu.vue` 为视觉基线，在 `enterprise/src/EnterpriseLayout.vue` 实现独立外壳：260px 可折叠侧栏（折叠 48px）、顶部品牌和折叠按钮、图标导航、固定左下角用户入口。账户弹层提供当前成员身份的企业切换及退出，不提供关闭或返回工作台入口。折叠偏好使用独立本地键，窄窗口展开为 220px；导航区独立滚动，主内容独立滚动。折叠控件与账户入口支持键盘及可读标签，弹层支持 Escape、外部点击关闭与焦点恢复。

工作台菜单包含会话、邀请和资源逻辑，管理端不引入这些依赖，也不互相导入应用组件。认证、企业权限、主题 CSS、TDesign 覆盖、`settings-section.less` 与 `settings-table.less` 由 core 复用；`SettingsModalShell` 继续服务工作台设置与编辑器，管理端业务内容保留公共设置行与表格风格。

概览与策略沿用常规设置行：左侧标签/说明、右侧控件，设置组采用分隔线。成员列表沿用设置页标题、紧凑工具按钮、搜索框及带边框表格；部门页沿用原组织页的双栏尺寸、面板、节点和操作间距。标题使用统一字号令牌，普通内容内边距 40px/48px，成员列表 20px/28px；窄屏内容缩小内边距，设置控件可换行。此次调整不改变 API、权限、表单提交及确认逻辑。

## 工作区文件右侧栏

`WorkspaceSidebar.vue` 与左侧导航并列，展开宽度默认 340px、可拖至 280–480px，折叠后保留 48px 入口。展开状态和宽度保存在 `workspace_panel_collapsed` / `workspace_panel_width`，桌面首次默认展开，1100px 以下首次折叠。面板读取当前登录用户的完整工作区：`sessions/`、`home/`、`skills/` 和项目指令文件只读，其余文件可预览、下载、编辑和删除。目录列表每 10 秒静默刷新（编辑或详情期间暂停），展开、窗口重新可见、手动刷新和删除成功后立即刷新；请求序号丢弃过期响应。API 客户端见 `core/src/api/workspace-files.ts`，服务端只解析调用者本人在当前空间的工作区，详见[工作区文件浏览增量规格](../../../../openspec/changes/2026-12-20-workspace-file-sidebar/specs/workspace-file-browser/spec.md)。
