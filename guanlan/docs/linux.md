# Linux 单机部署（无 Docker）

示例使用 Ubuntu 或 Debian、systemd、本机 PostgreSQL 默认 Unix 套接字和同名用户认证。以下命令在有 sudo 权限的普通用户下执行。使用专门的非 root 账号，目录路径避免空格。预构建包已含 frontend/dist，不需要 Node.js。源码部署另装 Node.js 22、pnpm 10，先在 frontend 下运行 pnpm install --frozen-lockfile 和 pnpm build。

## 准备

上传压缩包至家目录，在新目录解压。部署包不含 .env、虚拟环境和个人数据。首次安装 uv 和同步依赖需要外网；已有 uv、PostgreSQL 时跳过对应安装步骤。

```sh
sudo apt-get update
sudo apt-get install -y postgresql postgresql-client curl ca-certificates python3 python3-venv tzdata
sudo systemctl enable --now postgresql
python3 -m venv "$HOME/.guanlan-tools"
"$HOME/.guanlan-tools/bin/pip" install uv
export PATH="$HOME/.guanlan-tools/bin:$PATH"
mkdir -p "$HOME/stock"
tar -xzf "$HOME/guanlan-linux-006.tar.gz" -C "$HOME/stock"
cd "$HOME/stock/guanlan"
uv python install 3.12
uv sync --locked --no-dev
```

## 新建数据库与账号

仅首次新建。若当前 Linux 用户已有对应 PostgreSQL 角色，跳过 createuser。使用已有观澜数据库时不要重复建库或初始化所有者。

```sh
sudo -u postgres createuser --no-superuser --no-createdb --no-createrole "$(id -un)"
sudo -u postgres createdb -O "$(id -un)" guanlan
psql -h /var/run/postgresql -d guanlan -c 'select current_user'
python3 scripts/init_env.py
sed -i 's|^GUANLAN_DATABASE_URL=.*|GUANLAN_DATABASE_URL=postgresql:///guanlan?host=/var/run/postgresql|' .env
.venv/bin/alembic upgrade head
.venv/bin/python -m guanlan init
```

账号初始化交互输入 12～256 字符的工作台密码。只有一名所有者，网页登录只填密码。init_env.py 创建权限 0600 的 .env 并拒绝覆盖；在本机套接字方案中 POSTGRES_PASSWORD 无需使用。若本机禁用 peer 或使用远程库，改填 GUANLAN_DATABASE_URL=postgresql://用户名:已编码密码@数据库地址:5432/guanlan，保证角色有建表、迁移权限。远程库按部署要求配置 TLS。不要在 shell 历史中粘贴密钥。

## 常驻服务

从 guanlan 目录执行。一个系统服务包含 API、Worker 和 Scheduler，以当前普通用户运行，读取工作目录的 .env。旧版三服务升级时，先停用原后台服务（`sudo systemctl disable --now guanlan-worker guanlan-scheduler`），停止 guanlan-api，备份原服务文件并核对路径，再执行以下命令更新单元。

```sh
sudo tee "/etc/systemd/system/guanlan-api.service" >/dev/null <<UNIT
[Unit]
Description=Guanlan
After=network.target postgresql.service

[Service]
Type=simple
User=$(id -un)
WorkingDirectory=$PWD
ExecStart=$PWD/.venv/bin/python -m guanlan serve
TimeoutStopSec=300
Restart=on-failure
RestartSec=5
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now guanlan-api
curl --retry 10 --retry-connrefused --retry-delay 1 -fsS http://127.0.0.1:8710/health
```

健康检查的顶层 status 为 ok 仅表示 API 能访问数据库。登录后确认六类任务，按需配置和预览范围。行情同步需服务器能通过 HTTPS 访问主入口 proxy.finance.qq.com，沪深港备用入口为 web.ifzq.gtimg.cn。默认关闭自动采集，启用后按配置派发。

在个人电脑运行以下命令并保持连接，浏览器打开 http://127.0.0.1:8710 。不需要向公网开放 8710 或 5432。

```sh
ssh -N -L 8710:127.0.0.1:8710 用户名@服务器地址
```

隧道下使用 HTTP 时 GUANLAN_SECURE_COOKIE=false；通过 HTTPS 反向代理提供服务时设为 true。前端和 API 应保持同源。使用 sudo journalctl -u guanlan-api -n 80 排查失败。首页 404 先核对工作目录和 frontend/dist/index.html，再重启 API。

## 迁移或升级

迁移已有数据时，在旧机停止观澜服务并参考 [备份与恢复](../README.md#备份与恢复) 导出，安全转移备份与原 GUANLAN_MASTER_KEY。新机建空库并配置连接，在执行 alembic 前恢复。沿用原主密钥和网页登录密码，跳过 init，重新签发 MCP 令牌。仅复制代码不会携带清单、日线与凭据。

### 旧版升级到 006

以下适用于前述默认目录、同名用户和本机 guanlan 库。先核对服务目录及 .env 指向的实际数据库。不同部署需替换路径与备份连接。使用新版预构建包，无需在服务器编译前端。以下命令保留原服务布局，兼容旧版三个常驻服务。若有手工启动的进程请先停止。

```sh
set -eu
umask 077
cd "$HOME/stock/guanlan"
test -f .env
test -f "$HOME/guanlan-linux-006.tar.gz"
services="guanlan-api"
for unit in guanlan-worker guanlan-scheduler
do
  if systemctl is-active --quiet "$unit"
  then
    services="$services $unit"
  fi
done
sudo systemctl stop $services
backup=$(mktemp -d "$HOME/guanlan-backup.XXXXXX")
cp .env "$backup/"
PGHOST=/var/run/postgresql PGDATABASE=guanlan sh scripts/database.sh backup "$backup/guanlan.dump"
pg_restore --list "$backup/guanlan.dump" >/dev/null
tar -xzf "$HOME/guanlan-linux-006.tar.gz" -C "$HOME/stock"
"$HOME/.guanlan-tools/bin/uv" sync --locked --no-dev
.venv/bin/alembic upgrade head
.venv/bin/alembic current
sudo systemctl start $services
curl --retry 10 --retry-connrefused --retry-delay 1 -fsS http://127.0.0.1:8710/health
```

确认输出含 006 (head)，强制刷新浏览器。无需执行 init。迁移归档两项旧配置，取消其在途作业，日志归到行情与交易。已配置的分组不覆盖。未配置时优先迁入日线显式范围，原清单混合年限取较短窗口，超过一万只需重新配置。迁入任务保持停用。旧日线记录保留，查看前确认行情与交易已选择腾讯或自动择源、日线及对应代码。
