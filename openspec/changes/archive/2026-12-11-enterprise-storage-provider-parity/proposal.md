# Change: 企业存储引擎支持类型对齐 WeKnora

## 为什么

企业管理端存储引擎目前只实现 `local`，与本地 WeKnora 的八种存储提供方不一致。管理员无法登记 MinIO、腾讯云 COS、火山引擎 TOS、Amazon S3、阿里云 OSS、金山云 KS3 与华为云 OBS，也无法在保存前测试远程连接。

## 变更范围

- 按 WeKnora 顺序支持 `local`、`minio`、`cos`、`tos`、`s3`、`oss`、`ks3`、`obs` 八种 provider。
- 实现各 provider 的对象写入、读取、删除与连接探测；密钥沿用部署密钥按记录 ID 绑定加密，列表只返回脱敏值。
- `GET .../storage-backend-types` 返回结构化类型目录，包含字段名、分组、类型、必填、敏感、默认值和条件显示信息；计划项不再出现。
- 存储引擎页面按类型目录动态生成连接配置与高级配置，保留 WeKnora 的卡片、三点菜单、添加卡片、`SettingDrawer` 与连接测试交互。
- 创建前实际探测连接，失败不落库；草稿测试不落库；编辑仍只允许修改名称。
- 本地存储新增相对 `path_prefix`，部署目录由 `[knowledge].files_dir` 提供；既有 `root` 配置继续可读。

## 非目标

- 不新增“默认存储引擎”概念或设为默认动作。
- 不实现 WeKnora 的历史存储迁移流程。
- 不改变知识库选择存储后端、文件写入、读取和删除的调用方式。
- 不把临时桶字段做成独立文件流程；Nexus 当前没有 WeKnora `SaveBytes(temp=true)` 的对应调用。

## 影响

- `packages/knowledge` 增加对象存储 provider、字段目录与 SDK 依赖。
- `packages/platform` 增加存储配置校验、密钥字段和创建前探测。
- `apps/api` 调整存储类型目录与创建契约。
- `apps/web` 调整存储引擎页面的动态表单。
