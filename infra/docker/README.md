# 本地 Docker 依赖

`compose.local.yml` 提供本地开发用的 PostgreSQL 17 与 Redis 7，供 `configs/nexus.toml` 把数据库和 Run 事件通道切换为类生产配置。容器只监听 `127.0.0.1`，账号与密码仅用于本机，不能直接用于共享或生产部署。

## 服务

| 服务 | 地址 | 说明 |
| --- | --- | --- |
| PostgreSQL | `127.0.0.1:5432` | 库、用户、密码默认均为 `nexus`，数据在 `postgres-data` 卷 |
| Redis | `127.0.0.1:6379` | 开启 AOF 且不淘汰键，数据在 `redis-data` 卷 |

对应的 `configs/nexus.toml`：

```toml
[database]
url = "postgresql+psycopg://nexus:nexus@127.0.0.1:5432/nexus"

[run_events]
backend = "redis"
redis_url = "redis://127.0.0.1:6379/0"
```

`[deployment].mode` 保持 `embedded` 时，API 进程同时运行 worker，只需要启动一个 API 进程；如果改成 `split`，还要单独运行 `uv run python -m nexus_worker`。

## 启动与停止

在仓库根目录执行。当前机器未配置 `docker` 用户组时，Docker CLI 需要 `sudo`：

```bash
# 启动（首次会拉取镜像）
sudo docker compose -f infra/docker/compose.local.yml up -d

# 查看状态与日志
sudo docker compose -f infra/docker/compose.local.yml ps
sudo docker compose -f infra/docker/compose.local.yml logs -f postgres redis

# 停止（保留数据卷）；加 -v 会连同数据一起删除
sudo docker compose -f infra/docker/compose.local.yml down
sudo docker compose -f infra/docker/compose.local.yml down -v
```

容器就绪后升级数据库：

```bash
uv run alembic -c alembic.ini upgrade head
```

希望免 `sudo` 管理容器时，可以让管理员把当前用户加入 `docker` 组并重新登录（Docker 守护进程启动参数已带 `--group docker`，但该组尚未创建）：

```bash
sudo groupadd docker
sudo usermod -aG docker "$USER"
# 重新登录后生效；立即生效可执行 newgrp docker
```

## 镜像源

国内直连 Docker Hub 通常超时，compose 默认使用 `docker.m.daocloud.io` 代理官方镜像。能直连 Docker Hub 时用空值覆盖：

```bash
NEXUS_IMAGE_MIRROR= sudo -E docker compose -f infra/docker/compose.local.yml up -d
```

也可以把镜像代理写进 Docker 守护进程的 `registry-mirrors`，让所有镜像拉取生效；修改 `/var/snap/docker/current/config/daemon.json` 后需重启 `snap.docker.dockerd`。

## 数据说明

- 数据保存在 Docker 命名卷中，仓库内的 SQLite 文件 `nexus.db` 不会被修改，也不会自动导入 PostgreSQL。
- 切换到 PostgreSQL 后平台从空库开始：先执行迁移。开发认证模式会在 API 启动时创建默认 owner `9600543`；若改用 `session` 或 `external` 登录，需要另行创建账号。
- 需要回退到 SQLite 时，把 `[database].url` 换回 `sqlite:///./nexus.db`，并把 `[run_events].backend` 改回 `memory`（embedded 模式）。
