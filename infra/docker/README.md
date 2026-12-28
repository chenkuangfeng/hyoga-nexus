# 本地 Docker 依赖

`compose.local.yml` 提供本地开发用的 PostgreSQL 17 与 Redis 7。PostgreSQL 首次初始化会执行 `init/01-guanlan.sql`，为观澜创建独立角色和库；已有 `postgres-data` 卷不会重复执行，需要时手工运行等价 SQL。容器只监听 `127.0.0.1`，账号与密码仅用于本机，不能直接用于共享或生产部署。

## 服务

| 服务 | 地址 | 说明 |
| --- | --- | --- |
| PostgreSQL | `127.0.0.1:5432` | `nexus`、`guanlan` 两个独立数据库共用一个容器，数据在 `postgres-data` 卷 |
| Redis | `127.0.0.1:6379` | 开启 AOF 且不淘汰键，数据在 `redis-data` 卷 |

对应配置：

```toml
# configs/nexus.toml：主项目使用 nexus 库
[database]
url = "postgresql+psycopg://nexus:nexus@127.0.0.1:5432/nexus"

[run_events]
backend = "redis"
redis_url = "redis://127.0.0.1:6379/0"
```

```dotenv
# guanlan/.env：观澜使用 guanlan 库
GUANLAN_DATABASE_URL=postgresql://guanlan:guanlan@127.0.0.1:5432/guanlan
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

容器就绪后分别升级两个数据库：

```bash
# 主项目（仓库根目录）
uv run alembic -c alembic.ini upgrade head

# 观澜（guanlan 目录）
cd guanlan
uv run alembic upgrade head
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
