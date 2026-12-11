# Design: 向量库连接凭据字段分离

## 字段目录

`packages/knowledge/src/nexus_knowledge/index/schemas.py` 是设置页表单的唯一字段来源：

- PostgreSQL：`host`、`port`、`database`、`username`、`password`。`host`、`port`、`database`、
  `username`、`password` 均为必填，`password` 标记为敏感字段，端口默认 `5432`。
- Milvus：`url`、`database`、`username`、`password`、`verify_tls`。`password` 标记为敏感字段，
  数据库默认 `default`，TLS 默认开启。
- Elasticsearch 已提供独立的 `username` / `password`，保持不变。

## 引擎兼容

- `PostgresVectorIndex` 优先读取旧 `dsn`；没有 `dsn` 时使用结构化字段构造
  `postgresql://user:password@host:port/database`，用户名、密码和数据库名分别做 URL 编码。
- `MilvusVectorIndex` 优先读取旧 `token`；没有 `token` 时由 `username` / `password` 组装
  `user:password` 认证信息。
- 旧记录继续可测试、可被知识库使用；页面编辑态将未在当前字段目录中的已保存键以只读行回显，敏感键继续掩码。

## 网络与去重

- `check_store` 同时识别结构化 `host`，继续执行私网地址出口策略。
- `_endpoint_key` 合并 URL/DSN 中的主机、端口、路径与结构化 `host` / `port` / `database`，
  避免同一主机不同端口或数据库被误判为重复，也避免反向漏判。
- 卡片副标题使用结构化主机和端口，未提供端口时回退 URL/DSN 中的端口。

## 安全

- `password` 继续由平台按记录 ID 加密，列表仅返回 `MASK`；用户名不加密但也不属于敏感字段。
- 服务端错误仍只返回稳定错误码或截断后的非敏感消息。
- 前端不把用户名和密码拼接到任何展示文本中。
