# 观澜 Guanlan

独立的个人研究工作台。当前可以登录、保存加密凭据、按任务配置证券和回溯年数、生成本地采集计划、查看任务进度和审计。支持沪深京港指定范围的腾讯不复权日线同步。计划预览始终离线，不执行交易。无需 Nexus 或模型密钥。

[工作台](docs/design/workbench.md)提供市场总览、我的自选、每日精选和智能选股。[量化研究](docs/design/quant.md)独立管理因子组合、训练方案、模型与策略版本、回测和选股信号。「数据中心」提供[股票信息](docs/design/grouped-collection.md#股票信息与全市场快照)、[数据监控](docs/design/coverage.md)和数据浏览。

[Nexus 对话创建因子](docs/design/factor-agent.md)使用独立研究令牌和 guanlan-factor 技能，接入前升级数据库至迁移 045。

[来源管理和质量报告](docs/design/research.md)分别位于计划任务与数据浏览。升级前停止旧服务并备份，再运行 `uv run alembic upgrade head`。迁移 020 导出[十项行情和指标](docs/design/warehouse.md)到本地 Parquet，021 删除空模板与旧日线视图，模板非空则中止。022 每股只保留最新行情快照，回退无法恢复已删除的旧快照，需使用升级前的备份。024 将每日估值、交易状态和技术评分（含最新记录）写入同一文件仓库，校验后删除 PostgreSQL 原表。027 保留原有计划配置和成绩，后台分批回放以补齐技术指标。028 为任务增加[数据集执行摘要](docs/design/grouped-collection.md#执行与查询)。029 新增复盘快照、个人研究记录、案例和提醒。030 新增[个股原文库](docs/design/data-and-corpus.md#3-个股原文库)，按篇授权下载的 PDF 和正文随 PostgreSQL 备份。031 新增[估值情景快照](docs/design/valuation.md)。033 新增龙虎榜研究快照和席位标注，034 增加[因子实验记录](docs/design/dragon-lab.md)。036 增加统一计划和席位关注，首次保存对应计划后接管原调度。037 新增全局股票池窗口，升级后全部计划统一使用上榜和精选各近 5 个交易日，在「采集管理 → 全局配置」调整。各组按[实收和采集水位](docs/design/incremental-collection.md)续采，支持[采集诊断和失败重试](docs/design/collection-recovery.md)。升级前须确认运行账号可写仓库目录，有足够空间容纳旧库、导出文件和临时数据。

迁移 043 会清空旧量化实验、模型、发布记录及样本，停用旧选股流程计划。升级前先备份，升级后重新保存计划、计算自选综合分。迁移 044 增加因子与策略版本库、选股任务去重索引。启用模型训练时在本目录执行 `uv sync --locked --extra prediction`，按上文升级数据库，构建前端后用 `uv run --extra prediction python -m guanlan serve` 启动并保持 Worker 开启。训练和自动选股需单独触发或启用。

## 采集进度

迁移 058 合并采集进度并删除两张旧表。升级前停止应用并备份，运行 `uv run alembic upgrade head` 后重启。普通执行只扩展首尾，证券名录同源同市场每日获取一次。内部缺口由独立质量检查定位。计划支持按数据集配置修订回看、整份数据刷新间隔及强制刷新，详见[全部 101 项策略](docs/design/incremental-collection.md)。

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

### Bootstrap 初始化与误删恢复

升级代码后先按上文执行 Alembic 迁移。启动 `serve`、纯 API、独立 `worker` 或 `scheduler` 时，观澜在接收请求和启动后台线程前自动检查并补齐内置记录。正常启动无需额外命令。Bootstrap 不执行数据库迁移，也不会调用采集、质量检查或训练。

**误删了 `collection_plan` 表中的记录**时，更新到包含 Bootstrap 的版本，确认 `.env` 指向目标库，在 `guanlan` 目录运行以下命令。可以直接重启服务完成补齐。

```sh
uv run python -m guanlan bootstrap --check
uv run python -m guanlan bootstrap
uv run python -m guanlan bootstrap --check
```

Docker Compose 已运行时使用 `docker compose exec api python -m guanlan bootstrap`，只读检查追加 `--check`。独立容器使用 `docker exec guanlan-app python -m guanlan bootstrap`。

- `--check` 使用只读事务。退出码 0 表示完整，1 表示发现缺项并列出标识，2 表示版本、表结构、配置或数据库检查失败。发现缺项后单独运行修复命令。修复成功返回 0，复查应显示「缺失 0 项」。
- **六个采集计划**直接管理时间、开关和数据集授权。每个已选数据集独立生成任务，Worker 按依赖执行。
- 补齐范围包括 6 个采集计划、独立质量检查计划，以及数据源设置、全局精选窗口和智能选股设置。新补的计划默认关闭，不带采集授权。质量检查计划默认时间为北京时间 02:00，开启后才按时执行。
- 事务锁和主键保证多个进程同时启动也不会重复插入。已有配置、用户账号、凭证、业务数据、任务历史和采集水位保持不变。版本或必要表列异常时停止启动，先核对数据库连接和迁移版本。补齐失败整批回滚。
- **仅恢复默认值**。删除计划会同时删除所属数据集授权。自定义配置需从备份恢复或重新设置。恢复后在「采集管理 → 计划任务」核对来源、范围和时间，再按需启用。

升级至迁移 `061` 前，请暂停派发，等待排队及运行中的采集任务结束或取消，停止应用并备份数据库，再执行 `alembic upgrade head`。迁移保留已有计划时间，将原配置拆为逐数据集授权。同名范围冲突时优先全市场，旧独立定时规则停止生效。升级后请核对六个计划再启用。

### 日常启动

启动 PostgreSQL，关闭旧版独立 Worker 和 Scheduler。在 **guanlan 目录** 打开两个终端。

终端一运行后端，默认同时启动 API、一个 Worker 和一个 Scheduler。

```sh
uv run python -m guanlan serve --reload
```

终端二运行 React 开发服务器。

```sh
pnpm --dir frontend dev --host 127.0.0.1 --port 5173 --strictPort
```

打开 http://127.0.0.1:5173 登录，进入「工作台 → 我的自选」添加关注的股票与自定义分组，再到「采集管理 → 计划任务」勾选需要采集的数据集，保持自动调度关闭即可只保存配置。Vite 将 /api 转发到 8710，开发时 8710 首页可能是旧构建或返回 404。按 Ctrl+C 退出。后端源码重载和正常退出都会等待当前任务完成，长时间同步可能延迟重启。

只需运行成品时，先在 frontend 执行 `pnpm build`，回到 guanlan 执行 `uv run python -m guanlan serve`，直接访问 http://127.0.0.1:8710 。修改前端后重新构建并重启。

### 后台配置和排查

已有 .env 无需修改。以下为默认值，要覆盖时写入 guanlan/.env 并重启。只运行一个 serve 实例。

```dotenv
GUANLAN_WORKER_ENABLED=true
GUANLAN_SCHEDULER_ENABLED=true
GUANLAN_WORKER_CONCURRENCY=3
```

- Worker 执行计划与同步，并发范围 1～8。Scheduler 每分钟检查一次，自动同步行情仍须在页面开启。
- 访问 http://127.0.0.1:8710/health 。顶层 ok 表示数据库可访问。background.worker 和 scheduler 每个循环一条记录，空数组表示关闭。starting 为启动中，idle 为等待，running 为执行中，retrying 为失败后等待 5 秒重试。heartbeat 是最近轮询开始或结束的 UTC 时间，长任务期间不会刷新。
- 任务一直排队先检查 Worker。需要单独调试时，将对应开关改为 false，重启 serve，再另开终端运行 `uv run python -m guanlan worker` 或 `uv run python -m guanlan scheduler`。旧命令 `uv run uvicorn guanlan.api:create_app --factory --port 8710` 始终只启动 API，健康检查不含后台状态。

### 断点调试

- VS Code / PyCharm 打开 guanlan 目录，工作目录设为该目录，解释器选 `.venv/Scripts/python.exe`（Windows）或 `.venv/bin/python`（macOS/Linux）。停止终端中的后端，调试 Python 模块 `guanlan`，参数填 `serve`，不加 --reload。可在 backend/src/guanlan 下的 api.py、jobs.py、sync.py 设断点。
- 前端在浏览器开发者工具 Sources 中打开 `frontend/src/main.tsx` 或 `Market.tsx`，在 Network 查看 /api 请求。

## 非 Docker 服务器部署

参阅 [Linux 单机部署](docs/linux.md)，包含数据库配置、账号初始化、systemd 常驻服务、SSH 访问和迁移。

## 远程 Docker 发布

本机构建单镜像，服务器复用外部 PostgreSQL。先配置远端 .env 和 sudo，再在仓库根目录执行 `./guanlan/scripts/deploy.sh`。详见[通过 SSH 发布观澜](docs/deploy.md)。

## 本机 Docker Compose

升级旧版时先停用原 worker、scheduler 容器，避免重复运行。新安装在本目录运行。首次生成的 .env 包含独立数据库密码和加密主密钥，必须单独安全备份，不要重新生成覆盖。

```sh
python3 scripts/init_env.py
docker compose up -d --build
docker compose exec api python -m guanlan init
```

访问 http://127.0.0.1:8710 ，用刚设置的密码登录。在「数据中心 → 行情数据」可查询字段字典。默认仅供本机使用。不要将开发服务直接暴露到公网。

## 服务令牌

HTTPS 部署设置 GUANLAN_SECURE_COOKIE=true。
用 `uv run python -m guanlan token` 签发仅用于 /mcp 的 30 天 Bearer 令牌，仅显示一次。现有工具 get_capabilities 不读取个人信息。`uv run python -m guanlan revoke` 立即撤销所有服务令牌及登录会话。

## 配置任务与同步行情

升级到迁移 062 后，先在「基础数据」采集证券、日历和板块目录，再配置[全市场行情](docs/design/grouped-collection.md#全市场行情)。在「计划任务」点击「立即执行」即可[按首尾增量采集](docs/design/incremental-collection.md)。定时执行遵循相同规则。按需勾选交易状态、估值、股本、指标和资金分档。要按板块筛选，在「基础数据」勾选行业成员或概念成员并选择股票池。原整板授权需要重新选择范围，升级不会自动扩大采集。条件选股切换至「全市场 A 股」即可使用本地名录。

[分组采集与数据浏览](docs/design/grouped-collection.md)按程序内置能力提供来源，不需要登记接口。单表管理六个采集计划。左侧[龙虎榜研究](docs/design/dragon.md)提供全榜观察、席位与个股追踪、量化精选和复盘。[板块与成员](docs/design/ths-boards.md)当前使用同花顺公开数据。采集提供 99 项来源采集和两项本地计算，自选技术指标与全市场自动计算共用评分服务，默认安装 AKShare、BaoStock 和 exchange-calendars，支持沪深日历与复权因子、沪港本地交易时段及港股半日市。自动调度默认关闭。

已有服务器按[升级步骤](docs/linux.md#迁移或升级)迁移到最新版本（汇率分组与旧计划处理见[分组采集说明](docs/design/grouped-collection.md)）。本机 Compose 部署先备份、停止旧 API 和后台进程，再用新版源码执行 `docker compose up -d --build`，确认 migrate 成功。

在「工作台 → 智能选股 → 策略设计 → [条件筛选](docs/design/screening.md)」从本地名录中筛选，支持保存条件、导出结果和批量加入已有分组。

1. 在「工作台 → 我的自选」添加关注的沪深京港股票，可按需建立自定义分组，点击任意自选股即可查看基于本地已抓取数据的综合总览。页面不自动刷新或补价。点击「同步最新行情」可手动提交快照任务，需运行 Worker。当前自选股自动纳入个股类计划任务。归档后可在 8 秒内撤销，或从「已归档」查看本地总览、恢复自选。恢复时保留备注与仍存在的分组。归档行的「彻底删除」经确认后清理个人记录并保留已纳入全市场计划的共享行情，无法撤销。请先结束相关任务。全市场任务可能再次导入公开数据。升级前已删除的关注记录无法追溯。
2. 在「采集管理 → 计划任务」打开配置抽屉，选择数据来源、已支持联网采集的数据集和回溯年数（全市场项目需指定交易所）。自选任务点击「预览采集范围」在本地估算，不会发起采集。标有「全市场」的公共数据不需要添加自选股。汇率在「宏观与其他市场」中选择。「资金流向与市场情绪」中的大宗交易按所选沪深范围执行。「财务与公司事件」中的回购、股份解禁和股东增减持仅针对范围内的沪深京股票。旧计划中保存的股票和市场不再限制联网公共数据。
3. 在「收盘行情」选择「自动择源 → 日线」。沪深港优先东方财富，北交所走腾讯。固定选择腾讯的旧计划保持原样。可设置请求上限、重试次数和等待秒数。确认范围后立即执行或启用调度，执行会向来源发送证券代码和日期。
4. 在「历史日志」查看实际来源、重试、错误和写入条数。在「数据中心 → 数据浏览」选择数据集后查看日期、成交额和换手率等字段。验证东方财富时可固定该来源，避免备用源成功掩盖主来源失败。任务成功不能证明交易日无缺漏，当前日线为不复权口径。

## 备份与恢复

先停止 API、采集和调度。准备 PostgreSQL 客户端与 Python 3，配置 PGHOST、PGPORT、PGUSER、PGDATABASE 和密码文件。使用自定义仓库目录时还要在 shell 导出 GUANLAN_WAREHOUSE_DIR。执行 `scripts/database.sh backup /安全目录/guanlan.dump`，将 dump 与同名的 `.dump.parquet/` 目录一起保管。仅备份数据库会丢失行情文件。

恢复时指定空数据库和新的仓库目录，运行 `scripts/database.sh restore /安全目录/guanlan.dump`，核对数据库地址、仓库路径和原主密钥再启动。备份含个人材料和加密凭据，不含会话和服务令牌。Compose 部署需同时备份和恢复 warehouse 卷，见[文件仓库](docs/design/warehouse.md)。

## 验证

配置 GUANLAN_TEST_URL 指向允许创建临时 schema 的专用测试库，运行 `uv run --locked pytest`。浏览器测试需先启动独立测试实例（启用内置 Worker），在 frontend 设置 GUANLAN_E2E_PASSWORD 并运行 `pnpm exec playwright install chromium`、`pnpm test`。另设 GUANLAN_LIVE_E2E=1 启用真实源用例，要求测试库已配置并同步含 HK.00700 的四地腾讯日线样本。测试会写入清单和任务，勿指向日常库。

参阅[需求](docs/requirements.md)与[设计](docs/design.md)。
