# @nexus-web/enterprise

企业管理应用使用 Vite，base 为 `/enterprise/`，与员工工作台独立构建。提供登录、强制改密、可折叠管理外壳与企业切换，以及企业信息、成员与邀请、组织、角色、策略、智能体、知识库、模型、工具与技能、MCP、存储/检索、渠道、用量、运行状态和审计管理。具体可见页面受服务端入口与 API 权限控制；未接入的契约和完整验收状态在对应章节及企业化任务中标明。

`src/router.ts` 刷新服务端成员身份，管理外壳按当前企业的 `entries` 显示管理入口状态；缺失管理入口时显示无权限。共享登录与改密来自 `@nexus-web/core`，不导入工作台。后端接口仍负责每次请求的真实授权。未知路径使用公共 404 页面，不再显示为管理首页。邀请和无企业身份的开户流程跳转到员工应用，并保留原始查询参数。

管理端主框架不提供返回工作台或关闭入口。邀请/开户转交在开发时使用同主机 5173 端口，生产部署使用同源根路径。API 使用部署前缀下的 `/api/v1/`，不附加静态页面的 `/enterprise/`。

在 `apps/web/` 运行 `pnpm dev:enterprise`（5174/enterprise/）、`pnpm --filter @nexus-web/enterprise build` 、`pnpm --filter @nexus-web/enterprise test` 或 `pnpm --filter @nexus-web/enterprise preview`。产物为 `enterprise/dist`。

浏览器回归：在 Web 根目录执行 `corepack pnpm test:browser:enterprise`，覆盖真实登录页和解析配置确认保存等首批路径；使用模拟 API，不替代真实服务验收。准备步骤与报告位置见 [回归说明](../e2e/README.md)。

构建和类型检查命令由 Web 根的串行工具执行；本应用 type-check 会先校验 core，再逐个运行覆盖全部源文件的原生引用工程。生成声明仅存于本包 node_modules 缓存。生产构建后可在 Web 根运行 `corepack pnpm test:browser:preview enterprise` 验证真实产物；完整流程见 [Web 设计](../docs/design.md)。

系统设置沿用员工常规设置的标题、说明和控件布局。主题色即时应用，和主题模式一样按当前用户保存在浏览器。

## 专题导航

- [布局、企业信息、策略与审计](docs/access.md)
- [成员、组织与角色](docs/organization.md)
- [智能体与知识库管理](docs/resources.md)
- [模型、MCP、渠道与工具](docs/integrations.md)
- [文件、向量、图谱和解析引擎](docs/storage.md)
- [用量、运行状况与沙箱](docs/runtime.md)
