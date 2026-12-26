# 观澜 Guanlan

独立的个人研究工作台。当前可以登录、保存加密凭据、创建和删除轻养/精养清单、生成本地采集计划、查看任务进度和审计。计划仅校验代码格式、按市场去重并取较长日线窗口，尚未联网获取行情，也不执行交易。无需 Nexus 或模型密钥。

## 本机 Docker Compose

在本目录运行。首次生成的 .env 包含独立数据库密码和加密主密钥，必须单独安全备份，不要重新生成覆盖。

```sh
python3 scripts/init_env.py
docker compose up -d --build
docker compose exec api python -m guanlan init
```

访问 http://127.0.0.1:8710 ，用刚设置的密码登录。创建清单时输入 SH.600519、SZ.000001、BJ.920001 或 HK.00700，点击「生成采集计划」，展开已完成的任务。默认仅供本机使用。不要将开发服务直接暴露到公网。

## 独立开发

使用 Python 3.12、uv、PostgreSQL、Node.js 22 和 pnpm 10。准备可建表的独立数据库。复制 .env.example 为 .env，设置 GUANLAN_DATABASE_URL（postgresql:// 开头）和 GUANLAN_MASTER_KEY（可用 uv run python -m guanlan key 生成）。主密钥未配置时禁用凭据保存。HTTPS 部署设置 GUANLAN_SECURE_COOKIE=true。

```sh
uv sync --locked
uv run alembic upgrade head
uv run python -m guanlan init
(cd frontend && pnpm install --frozen-lockfile && pnpm build)
uv run uvicorn guanlan.api:create_app --factory --port 8710
```

另开两个终端分别运行 `uv run python -m guanlan worker` 和 `uv run python -m guanlan scheduler`。前端热更新可在 frontend 下运行 pnpm dev。生产静态文件在 API 启动时加载。健康检查 GET /health。用 `uv run python -m guanlan token` 签发仅用于 /mcp 的 30 天 Bearer 令牌，仅显示一次。现有工具 get_capabilities 不读取个人信息。`uv run python -m guanlan revoke` 立即撤销所有服务令牌及登录会话。

## 备份与恢复

使用兼容的 PostgreSQL 客户端并配置 PGHOST、PGPORT、PGUSER、PGDATABASE 和密码文件。运行 `scripts/database.sh backup /安全目录/guanlan.dump`。切换 PGDATABASE 到新建空库后运行 `scripts/database.sh restore /安全目录/guanlan.dump`，核对数据库地址和原主密钥再启动。备份包含个人材料和加密凭据，不包含会话或服务令牌。Compose 内可用 `docker compose exec -T db pg_dump -U guanlan -Fc --exclude-table-data=access_key guanlan > guanlan.dump` 导出至受保护的新文件。

## 验证

配置 GUANLAN_TEST_URL 指向允许创建临时 schema 的专用测试库，运行 `uv run --locked pytest`。浏览器测试需先启动独立测试实例和 Worker，在 frontend 设置 GUANLAN_E2E_PASSWORD 并运行 `pnpm exec playwright install chromium`、`pnpm test`。测试会写入清单和任务，勿指向日常库。

参阅[需求](docs/requirements.md)与[设计](docs/design.md)。
