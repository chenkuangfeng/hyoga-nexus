# Design: 企业存储引擎支持类型对齐 WeKnora

## 参考实现

本地 WeKnora `internal/storageallowlist/allowlist.go` 固定顺序：

`local, minio, cos, tos, s3, oss, ks3, obs`

字段与探测语义参考 `internal/types/storagebackend.go`、`internal/application/service/storagebackend.go` 与
`internal/application/service/file/*.go`。前端字段条件参考 `frontend/src/views/settings/StorageBackendSettings.vue`。

## 类型目录

`GET /api/v1/tenants/{tenant}/admin/knowledge/storage-backend-types` 返回：

```json
{
  "items": [{
    "type": "s3",
    "display_name": "Amazon S3",
    "status": "available",
    "stage": "K1",
    "verified": false,
    "fields": [{
      "name": "endpoint",
      "type": "string",
      "required": true,
      "sensitive": false,
      "description": "Endpoint",
      "group": "connection",
      "visible_when": [],
      "required_when": []
    }]
  }]
}
```

`visible_when` / `required_when` 是条件列表，每项为 `{"field": "mode", "equals": "docker"}` 或
`{"field": "mode", "not_equals": "docker"}`。MinIO 的远程连接字段在 `mode=docker` 时隐藏并取消必填。

字段分组：

- `basic`：MinIO 部署模式；
- `connection`：Endpoint、Region、Access Key、Secret Key、Bucket、App ID；
- `advanced`：Path Prefix、Use SSL、Force Path Style、Use Temporary Bucket、临时桶与临时 Region。

## 配置与校验

统一配置键沿用 WeKnora：`mode, endpoint, region, access_key_id, secret_access_key, bucket_name, path_prefix,
app_id, use_ssl, force_path_style, use_temp_bucket, temp_bucket_name, temp_region`。本地额外兼容 `root`。

- `local`：无远程必填字段；`root` 或部署 `files_dir + path_prefix` 决定目录。
- `minio`：`docker` 模式从 `MINIO_*` 环境变量取连接参数；其他模式必填 Endpoint、Access Key、Secret Key、Bucket。
- `cos`：必填 Region、Access Key、Secret Key、Bucket；App ID 可选。
- `tos/s3/oss/ks3/obs`：必填 Endpoint、Region、Access Key、Secret Key、Bucket。
- `path_prefix` 必须是相对路径，禁止绝对路径和 `..`。

`access_key_id` 与 `secret_access_key` 加入平台敏感字段集合，保存前按记录 ID 加密，列表和编辑回显为 `******`。

## BlobStore 实现

扩展 `nexus_knowledge.providers`：

- S3 兼容 provider（`minio/s3/ks3/obs`）使用 `boto3`；
- `cos` 使用 `cos-python-sdk-v5`；
- `tos` 使用 `tos`；
- `oss` 使用 `oss2`。

同步 SDK 调用通过 `asyncio.to_thread` 包装。所有 provider 暴露相同的 `put/get/delete/ping`：

- `put` 写入 `path_prefix + key`；
- `get` 缺失对象返回 `BlobStoreError('not_found')`；
- `delete` 对缺失对象视为成功；
- `ping` 只读检查 bucket 存在且可访问，不创建 bucket。

连接探测失败、SDK 缺失或对象存储返回 404/403 等错误时，统一转换为不含密钥的稳定 `BlobStoreError`。

## 创建与更新

创建接口改为异步：先校验管理员、provider、配置与网络出口策略，再执行连接探测，成功后在同一逻辑流程中落库。
探测失败返回 422，不写记录。更新接口仍只接受 `name`，provider 与连接配置不可变。创建和重命名继续检查同企业同名冲突。

## 前端

页面从类型目录生成表单，不硬编码未实现 provider。字段按 `basic`、`connection`、`advanced` 分区渲染；敏感字段使用密码输入；
布尔字段使用开关；条件字段按 `visible_when` / `required_when` 动态显隐和校验。编辑时所有 provider 与配置字段禁用，只提交名称。
卡片副标题继续保持 `endpoint || bucket_name || path_prefix || 本地存储`，不显示服务器目录或密钥。

标题下只保留 `adminStorage.description` 一段描述，不新增提示或说明。

## 兼容性

既有本地后端若保存了 `root`，继续按绝对目录打开；新建本地后端使用 `path_prefix`。旧客户端发送未识别字段时，
服务端只接受当前 provider 字段与本地兼容字段，避免把未知键当普通配置存储。
