# 观澜 Guanlan

独立的个人研究工作台。当前可以登录、保存加密凭据、创建和删除轻养/精养清单、生成本地采集计划、查看任务进度和审计。支持沪深京港清单内的腾讯不复权日线同步。计划预览始终离线，不执行交易。无需 Nexus 或模型密钥。

## 在另一台 PC 上从源码调试

Windows PowerShell、macOS 和 Linux 均可使用以下命令。先安装 Git、uv、PostgreSQL（含 psql，启动本地服务）、Node.js 22 和 pnpm 10。无需 Docker 或启动 Nexus。已有仓库直接进入 `guanlan`，其余情况执行：

```sh
git clone https://github.com/chenkuangfeng/hyoga-nexus.git
cd hyoga-nexus/guanlan
```

### 首次安装

```sh
uv python install 3.12
uv sync --locked
cd frontend
pnpm install --frozen-lockfile
cd ..
uv run python scripts/init_env.py
```

脚本生成 `guanlan/.env`，已有文件时拒绝覆盖。保留自动生成的 `GUANLAN_MASTER_KEY` 和本地 HTTP 的 `GUANLAN_SECURE_COOKIE=false`。不要提交或分享 .env。

在本机 PostgreSQL 上用管理员连接默认库，示例为 `psql -h 127.0.0.1 -U postgres -d postgres`（Ubuntu 可用 `sudo -u postgres psql`）。在 psql 中逐行执行，遇到密码提示时两次输入 .env 中 POSTGRES_PASSWORD 等号右侧的值。

```sql
CREATE ROLE guanlan LOGIN;
\password guanlan
CREATE DATABASE guanlan OWNER guanlan;
\q
```

这与脚本生成的 `GUANLAN_DATABASE_URL=postgresql://guanlan:密码@127.0.0.1:5432/guanlan` 匹配。已有独立开发库时跳过建库，直接修改 .env 中的连接串，密码中的特殊字符需 URL 编码。避免连接日常使用的数据库。

回到 guanlan 目录的终端，升级表结构并设置网页登录密码（12～256 个字符，与数据库密码分开）。

```sh
uv run alembic upgrade head
uv run python -m guanlan init
```

仅新库执行 init。迁移原有数据时先按[备份与恢复](#备份与恢复)恢复到空库，沿用原主密钥，再升级表结构，使用原网页登录密码。

### 日常启动

确保 PostgreSQL 已启动。每个终端都从仓库的 **guanlan 目录** 开始，各运行一行，按 Ctrl+C 停止。

| 终端 | 命令 |
| --- | --- |
| API 热重载 | `uv run uvicorn guanlan.api:create_app --factory --host 127.0.0.1 --port 8710 --reload --reload-dir backend/src` |
| React 热更新 | `pnpm --dir frontend dev --host 127.0.0.1 --port 5173 --strictPort` |
| Worker（执行计划和同步） | `uv run python -m guanlan worker` |
| Scheduler（调试每日调度时启动） | `uv run python -m guanlan scheduler` |

打开 http://127.0.0.1:5173 登录，添加 SH.600519 并生成采集计划。任务一直排队时检查 Worker。Vite 将 /api 转发到 8710，代理报错先访问 http://127.0.0.1:8710/health 检查 API 与数据库。开发无需构建，8710 首页可能返回 404 或旧页面。

### 断点调试

- VS Code / PyCharm 打开 guanlan 目录，工作目录设为该目录，解释器选 `.venv/Scripts/python.exe`（Windows）或 `.venv/bin/python`（macOS/Linux）。先停掉对应终端进程，避免端口冲突或任务被另一进程取走。
- API 选择 Python 模块 `uvicorn`，参数 `guanlan.api:create_app --factory --host 127.0.0.1 --port 8710`，关闭热重载方便在 `backend/src/guanlan/api.py` 命中断点。后台任务选择模块 `guanlan`，参数填 `worker` 或 `scheduler`，在 `jobs.py` 或 `sync.py` 设断点。修改后台代码后重启对应进程。
- 前端在浏览器开发者工具 Sources 中打开 `frontend/src/main.tsx` 或 `Market.tsx`，在 Network 查看 /api 请求。

## 非 Docker 服务器部署

参阅 [Linux 单机部署](docs/linux.md)，包含数据库配置、账号初始化、systemd 常驻服务、SSH 访问和迁移。

## 本机 Docker Compose

在本目录运行。首次生成的 .env 包含独立数据库密码和加密主密钥，必须单独安全备份，不要重新生成覆盖。

```sh
python3 scripts/init_env.py
docker compose up -d --build
docker compose exec api python -m guanlan init
```

访问 http://127.0.0.1:8710 ，用刚设置的密码登录。创建清单时输入 SH.600519、SZ.000001、BJ.920001 或 HK.00700，点击「生成采集计划」，展开已完成的任务。默认仅供本机使用。不要将开发服务直接暴露到公网。

## 构建与服务令牌

在 frontend 下执行 `pnpm build`，再重启 API 即可通过 8710 访问构建产物。HTTPS 部署设置 GUANLAN_SECURE_COOKIE=true。
用 `uv run python -m guanlan token` 签发仅用于 /mcp 的 30 天 Bearer 令牌，仅显示一次。现有工具 get_capabilities 不读取个人信息。`uv run python -m guanlan revoke` 立即撤销所有服务令牌及登录会话。

## 同步清单行情

从已有 G0 升级时先备份，再执行 `uv sync --locked`、`uv run alembic upgrade head`，按上文重新构建前端并重启三个进程。按以下步骤使用。

1. 添加清单，轻养回溯 3 年、精养 10 年，同一证券取较长窗口。代码须带市场前缀。仅校验格式，使用者应核对返回名称。
2. 在「清单行情」点「同步日线」。此操作会向腾讯行情接口发送证券代码与日期。仅支持人民币 A 股和港币股票柜台。默认不自动联网，开启后由 Scheduler 在北京时间每天 18:00 后派发一次，关闭开关只影响后续派发。
3. 在「计划任务」展开日线任务查看各证券新增或修订条数及错误。可取消，已写入的分页保留。回到「清单行情」刷新本地记录，查看实际日期范围、条数和最近 90 条收盘走势及开高低收。
4. 尚无交易日历完整性核验、复权或备用行情源。来源返回空页、网络异常、币种不符等均标明失败或部分完成。同步成功只表示所请求分页已处理，不能证明无漏日。MCP 探针仍不开放私人行情。

## 备份与恢复

使用兼容的 PostgreSQL 客户端并配置 PGHOST、PGPORT、PGUSER、PGDATABASE 和密码文件。运行 `scripts/database.sh backup /安全目录/guanlan.dump`。切换 PGDATABASE 到新建空库后运行 `scripts/database.sh restore /安全目录/guanlan.dump`，核对数据库地址和原主密钥再启动。备份包含个人材料和加密凭据，不包含会话或服务令牌。Compose 内可用 `docker compose exec -T db pg_dump -U guanlan -Fc --exclude-table-data=access_key guanlan > guanlan.dump` 导出至受保护的新文件。

## 验证

配置 GUANLAN_TEST_URL 指向允许创建临时 schema 的专用测试库，运行 `uv run --locked pytest`。浏览器测试需先启动独立测试实例和 Worker，在 frontend 设置 GUANLAN_E2E_PASSWORD 并运行 `pnpm exec playwright install chromium`、`pnpm test`。另设 GUANLAN_LIVE_E2E=1 启用真实源用例，要求测试库预先同步含 HK.00700 的四地轻养样本。测试会写入清单和任务，勿指向日常库。

参阅[需求](docs/requirements.md)与[设计](docs/design.md)。
