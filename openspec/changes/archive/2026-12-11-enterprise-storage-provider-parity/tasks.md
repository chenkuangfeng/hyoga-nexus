# Tasks: 企业存储引擎支持类型对齐 WeKnora

- [x] 1. 记录 OpenSpec 提案、设计与规格
- [x] 2. 实现知识包存储 provider
  - [x] 2.1 增加 WeKnora 八种 provider 与字段目录
  - [x] 2.2 实现本地 `path_prefix` 与远程对象存储 `put/get/delete/ping`
  - [x] 2.3 更新能力目录与 SDK 依赖
- [x] 3. 调整平台与 API 契约
  - [x] 3.1 加密 `access_key_id` / `secret_access_key`
  - [x] 3.2 创建前实际探测连接，失败不落库
  - [x] 3.3 类型目录返回结构化字段与条件
  - [x] 3.4 网络出口策略支持无 scheme 的 endpoint
- [x] 4. 调整企业存储引擎页面
  - [x] 4.1 按类型目录动态渲染基本、连接和高级字段
  - [x] 4.2 保留卡片、菜单、添加卡片、抽屉和草稿测试
  - [x] 4.3 编辑只允许修改名称
- [x] 5. 更新类型化客户端、浏览器用例、文档与测试
- [x] 6. 归档 OpenSpec，提交并推送
