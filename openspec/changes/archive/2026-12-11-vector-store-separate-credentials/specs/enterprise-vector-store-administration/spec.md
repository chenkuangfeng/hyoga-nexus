## ADDED Requirements

### Requirement: 向量库用户名与密码独立输入
企业向量库设置页 SHALL 从服务端字段目录生成连接表单。需要用户名和密码的引擎 MUST 分别提供独立输入框，
不得要求用户把用户名与密码写入同一个 `dsn`、`token` 或连接字符串字段。密码字段 MUST 使用密码输入并在服务端加密。

#### Scenario: 新建 PostgreSQL 向量库
- **WHEN** 管理员选择 PostgreSQL 并填写主机、端口、数据库、用户名和密码
- **THEN** 页面分别显示五个输入框，提交时按独立键发送配置，由服务端组装连接串并探测连接

#### Scenario: 新建 Milvus 向量库
- **WHEN** 管理员选择 Milvus 并填写地址、数据库、用户名和密码
- **THEN** 页面分别显示用户名与密码输入框，密码以密文输入并在服务端加密

#### Scenario: 兼容已保存的旧配置
- **WHEN** 已保存的 PostgreSQL 配置只有 `dsn`，或 Milvus 配置只有 `token`
- **THEN** 引擎仍可打开、测试和使用该配置，编辑抽屉以只读行回显并继续屏蔽敏感值

### Requirement: 结构化连接参与网络策略与重复检查
服务端 SHALL 对结构化 `host` 执行与 URL/DSN 相同的网络出口策略，并使用主机、端口和数据库或索引身份判断重复配置。

#### Scenario: 阻止私网主机
- **WHEN** 管理员提交指向私网或回环地址的结构化 PostgreSQL `host`
- **THEN** 服务端按现有 `model_network.private_host_allowlist` 规则拒绝
