# 实施

- [x] 1. 记录统一后台作业 OpenSpec 提案、设计与规格
- [x] 2. 新增 `background_jobs` 模型、导出与 Alembic 迁移
- [x] 3. 实现入队、幂等、领取、心跳、完成、重试、取消与监控查询服务
- [x] 4. 实现按 lane 并发的后台调度器和 worker `run/background/all` 角色
- [x] 5. 接入知识库索引、增强、Wiki、FAQ、GraphRAG 及批次触发链
- [x] 6. 接入技能安装、记忆、会话删除、用量、自动化/渠道投递、企业微信和周期维护
- [x] 7. 增加 `[background]` 并发配置与旧 `[knowledge].index_concurrency` 兼容
- [x] 8. 增加租户管理员 Job 列表、详情、取消 API 和权限校验
- [x] 9. 增加管理端 `/jobs` 页面、导航与多语言文案
- [x] 10. 补充队列调度、取消、知识链和 API 回归测试
- [x] 11. 更新架构、worker、配置和模块文档，执行专项验证并提交推送
