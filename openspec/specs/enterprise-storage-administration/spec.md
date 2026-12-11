# 企业存储引擎管理

## Requirements

### Requirement: 企业存储引擎管理严格沿用 WeKnora 交互
管理应用 SHALL 按企业知识库管理权限提供当前企业存储引擎注册表，并展示能力目录中 `available` 的提供方。
提供方顺序 MUST 为 `local, minio, cos, tos, s3, oss, ks3, obs`。页面 SHALL 使用 WeKnora
`StorageBackendSettings.vue` 的卡片、三点菜单、添加卡片和 `SettingDrawer` 结构；标题下只保留一段描述，
不显示额外信息说明或未实现模块。内置项只读，企业项卡片可通过点击或键盘打开编辑。

#### Scenario: 页面说明
- **WHEN** 管理员打开存储引擎页面
- **THEN** 页面只在“存储引擎”标题下显示一段描述，不显示额外提示、计划提供方或未实现字段

#### Scenario: 选择远程提供方
- **WHEN** 管理员打开添加抽屉并选择 MinIO、COS、TOS、S3、OSS、KS3 或 OBS
- **THEN** 抽屉按类型目录显示该提供方的连接字段和高级字段，敏感字段使用密码输入

#### Scenario: 编辑已有配置
- **WHEN** 管理员点击企业存储引擎卡片或按 Enter/Space 打开编辑抽屉
- **THEN** 页面只允许修改名称，提供方与连接配置禁用，保存只提交名称

### Requirement: 存储引擎创建与更新保持连接配置不可变
服务端 SHALL 在创建前验证管理员权限、提供方可用性、字段完整性和部署策略，并实际探测连接；探测失败 MUST
返回可读错误且不写入记录。更新接口 SHALL 只接受名称并只更新名称，不得修改提供方或连接配置。草稿测试 SHALL
接受提供方与配置，不要求名称，且不得持久化。创建与更新 SHALL 拒绝同企业内同名配置。

#### Scenario: 草稿连接测试
- **WHEN** 管理员在保存前测试当前提供方配置
- **THEN** 服务端使用提交的配置执行连接探测且不写入记录

#### Scenario: 连接不可用
- **WHEN** 管理员提交无法连接或缺少必填字段的存储配置
- **THEN** 服务端返回 422 且目录中没有新增记录

#### Scenario: 同名冲突
- **WHEN** 管理员创建或重命名到当前企业已存在的名称
- **THEN** 服务端返回 409，页面保留表单并提示冲突

#### Scenario: 更新忽略不可变字段
- **WHEN** 客户端在更新请求中携带提供方或连接配置
- **THEN** 服务端只更新名称，已保存的提供方和连接配置保持不变

### Requirement: 存储配置遵循 WeKnora provider 字段
类型目录 SHALL 为每个 provider 声明字段名、分组、类型、必填、敏感、默认值与条件显隐。MinIO SHALL 支持
`remote` / `docker` 模式；`path_prefix` MUST 是相对路径且不得包含父目录跳转。远程 provider 的密钥字段 MUST
在服务端加密并以脱敏值返回。

#### Scenario: MinIO 环境变量模式
- **WHEN** 管理员选择 MinIO 的 `docker` 模式
- **THEN** 页面隐藏 Endpoint、Access Key 和 Secret Key，服务端从环境变量读取连接参数并只要求 Bucket

#### Scenario: 密钥脱敏
- **WHEN** 管理员查看已保存的远程存储配置
- **THEN** Access Key 与 Secret Key 只显示脱敏占位，列表和详情不返回明文

#### Scenario: 非法路径前缀
- **WHEN** 管理员提交绝对路径或包含 `..` 的 `path_prefix`
- **THEN** 服务端拒绝配置且不写入记录
