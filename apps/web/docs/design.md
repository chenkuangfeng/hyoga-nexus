# Web 设计

Vue 3、TypeScript、TDesign、Pinia、vue-router、vue-i18n 和 Vite。员工工作台与企业管理端独立构建，共用 core 的 API、认证、语言和共享页面。core 不依赖应用，两个应用互不导入。工作台路径相对 `workspace/src`，企业端相对 `enterprise/src`。

菜单按当前企业入口与权限展示，服务端逐次授权。切换账号或企业时作废旧请求、确认和敏感表单。交互使用语义颜色、系统字体和 TDesign 组件，按钮有可读名称，窄屏操作可换行。需求见[功能导航](requirements.md)。

## 专题导航

- [应用边界、路由与登录](design/shell.md)
- [构建、类型检查与浏览器回归](design/build.md)
- [会话、消息渲染与操作](design/chat.md)
- [运行中追加消息与显示偏好](design/steer.md)
- [请求成本、压缩与 Runtime 轨迹](design/trace.md)
- [智能体、运行配置与能力选择](design/agents.md)
- [成员、邀请、审批与组织](design/organization.md)
- [企业信息、策略、角色与审计](design/permissions.md)
- [管理端菜单、发布集成与 WeKnora 对照](design/catalog.md)
- [模型、用量与限额](design/models.md)
- [双应用资源编辑、工具、技能与记忆](design/resources.md)
- [存储、解析与沙箱配置](design/storage.md)
- [企业知识库、文档与上传](design/knowledge.md)

## 参考实现

WeKnora 固定版本 `e1f9a6166` 的 Vue 前端，按 Nexus 身份、企业与 Runtime 契约适配。反向代理配置示例见 `apps/web/docs/nginx.example.conf`。 具体组件对照见[菜单与接口](design/catalog.md)和[双应用资源](design/resources.md)。
