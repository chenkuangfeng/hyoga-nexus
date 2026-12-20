# 实施与验收（待确认）

- [ ] 1. 新增 `workspace_layout` 路径模块：用户级 Codex 目录、技能目录、会话目录与删除函数；把 `codex` 加入保留名；补路径与名称冲突测试。
- [ ] 2. 把 `.codex_homes/<tenant_uuid>/users/<principal_uuid>` 迁移到 `tenants/<tenant_dir>/users/<user_dir>/codex`；新增 `workspace_migrate` 命令（dry-run、幂等、跨盘校验），运行期保留旧路径回退。
- [ ] 3. 更新成员移除、会话删除与后台清理：新路径删除，迁移期同时覆盖旧路径；验证成员移除、会话删除和重复执行。
- [ ] 4. 抽出共享 `SkillProjector`；Codex 原生终端改为从共享投影构建按 Run 过滤的视图（硬链接或只读绑定），保留脚本可见性规则，删除从数据库重复发布整套技能的路径；补挂载、只读属性、脚本过滤与同名版本测试。
- [ ] 5. 同步 `workspace-agent-layout`、Codex 适配器规格与模块文档；更新 `configs/README.md`、示例配置中的目录说明。
- [ ] 6. 用真实 CLI 回归原生终端技能挂载、`run_skill`、会话删除与成员移除；记录迁移前后目录树和未迁移回退结果。
