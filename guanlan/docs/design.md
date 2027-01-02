# 观澜工作台设计

[前端代码规范](design/frontend.md)统一列表与详情的标题、操作位置、筛选行为、响应式布局和评审核对项。

## 已实现的独立基础

- backend/src/guanlan/config.py 只读取 GUANLAN_ 环境与本目录配置。api.py 在同源提供静态文件、REST 和 MCP。个人安装仅一个所有者，密码用 Argon2 存储，浏览器会话 12 小时，写请求需自定义头 X-Guanlan。probe、browser 与 quant 令牌分域，数据库只存摘要。凭据经独立 Fernet 密钥加密。CLI 负责初始化、撤销和进程入口。
- 工作台 API 未处理异常返回脱敏 JSON 和 `X-Request-Id`。按请求编号核对 API 日志中的路由模板、异常类型和代码行。缺表缺字段时核对数据库目标与 Alembic 版本。代理返回纯文本或 HTML 时，前端只显示接口模块、HTTP 状态和排查提示。
- background.py 由 serve 工厂的 lifespan 管理，每个循环通过 asyncio.to_thread 执行一次同步操作，线程独立使用数据库连接。轮询异常只记录异常类型并退避，正常关闭唤醒空闲循环、等待在途任务。/health 的后台状态仅覆盖当前进程，裸 create_app 保持纯 API。
- jobs.py、schedules.py 和 collection/plans.py 将六个采集计划派发到十三类执行器，支持每日定时、固定间隔及五位 Cron，按幂等键或定时槽位去重。Worker 通过 PostgreSQL 行锁跳过正在领取的任务，30 秒租约最多三次领取。每次进度更新续租，按代次、状态和过期时间阻止旧进程覆盖接管或取消结果。短任务不执行外部写入。
[量化输入与质量设计](design/quant-inputs.md)说明数据依赖与分阶段验收。[量化研究](design/quant.md)通过[专用 MCP 工具](design/factor-agent.md)支持 Nexus 对话创建因子，使用独立 Worker 任务，独立管理训练、发布、信号和回测，不读写每日选股配置。

- React、Ant Design、`@ant-design/pro-components`、TanStack Query 仅查询个人工作台。前端采用 `ProLayout` 标准 Admin 左侧多级菜单，首位为[工作台](design/workbench.md)，随后依次为[龙虎榜研究](design/dragon.md)、[量化研究](design/quant.md)、`采集管理`（计划任务、任务中心）、`数据中心`（股票信息、数据监控和数据浏览）、`系统与安全`（凭据与审计）。内置可关闭多页签工作栏与多主题配置抽屉。迁移 007 建立 `watchlist_group`、`watchlist_item` 与多对多关联表 `watchlist_item_group`；未指定范围的个股类任务默认使用「我的自选」，自选计划自动匹配范围并在联网模式下隐藏仅本地 CSV 占位项。GET /api/v1/workspace 返回自选摘要、最近 30 个任务和十条审计，GET /api/v1/analysis/stocks/{symbol} 聚合[个股研究工作台](design/stock-workspace.md)本地多维数据。数据库结构只由 Alembic 管理。全市场行情独立授权，定时任务先更新截止日行情再按回溯年限补历史。当前未启用交易建议和长任务事件流。

## 数据中心

[来源管理和质量报告](design/research.md)说明来源开关、探测和质量导出。[分组采集与数据浏览](design/grouped-collection.md)说明来源、文件格式和六个采集计划。各计划的水位、修订和重试边界见[增量采集与暂停续采](design/incremental-collection.md)。参见[生效日查询、成分观测及日线补采](design/coverage.md)。浏览页默认只加载目录，选择数据集后请求记录。个股总览从自选列表打开。

POST /api/v1/watchlist/items/{symbol}/collect 返回任务编号和复用标记。单股计划预览接口返回各计划适用项目。按 OWNERS 合并所选分组并去重。独立任务以自选行加锁去重，按代码和加入时间复核资格，按项目继承分组执行参数，结果见任务中心。

全部、未分组、已归档和自定义分组通过同一行页签切换，悬停或键盘聚焦显示更多菜单，触屏常显。右键同样可重命名或删除。删除确认优先聚焦取消，仅解除当前分组关联，保留股票与历史数据。

GET /api/v1/watchlist 批量关联快照、利润表及板块成员。量比取快照 volume_ratio，腾讯沪深京快照采集该字段。市值以元计，市盈率取 TTM。营收和净利润取最新一期本地利润表，排除已知未来披露，未提供披露日的原表仅用于当前展示。悬停核对报告期和原币，不折算。行业和概念按各板块最近成员与 A 股名录匹配。

自选页按需读取本地列表与综合评分，不轮询或自动补价。手动同步时调用 POST /api/v1/watchlist/refresh 接受可选的 `{"symbols":["SH.600519"]}`，仅同步列表中仍在自选的证券。省略请求体时刷新全部。返回 HTTP 202 与 job_id、reused，空范围返回空任务编号。页面通过 GET /api/v1/jobs/{id} 跟踪进度，任务结束后刷新价格。行情及 PE、PB 仅取 quote_snapshot 独立列，缺值留空。每个市场每只股票仅保留最新报价，成交量额统一为 cum_volume、cum_amount。历史覆盖统计见个股详情。

[采集顺序、源码对照与字段字典](design/collection-plan.md)列出待验证数据，与下方已实现范围分开。

## 任务范围与日线

- POST /api/v1/schedules/prices/run 按已配置范围提交，PATCH /api/v1/schedules/prices 管理启停。GET /api/v1/market 返回当前日线范围与实收统计，按代码子路径查询最新版本历史。所有接口限定浏览器会话。
- sync.py 在发请求前、写入前复核任务代码范围与最大回溯年数。分页写入与心跳同事务，取消或接管后的旧代次无法提交。单个标的失败可继续其他标的，限流时停止该供应商在本任务内的后续请求。部分写入不回滚已完成页。
- 日线包 [market](design/daily-sources.md) 按市场选择已验证入口，按 600 自然日分片，按请求区间过滤源端多返回的日期，检查代码、币种、正价格及 OHLC 上下界。18 时前不采当日。仅使用 day 字段，qt 仅作最新名称、币种与标识核验。后续补两端并重查最近 7 个自然日；内部缺口可按本地日历[逐股核对和补采](design/coverage.md#数据覆盖与日线补采)，更早修订尚不能保证发现。
- 103 项数据集采用[分层存储](design/warehouse.md)，其中 12 项及独立技术评分使用 Parquet 和 DuckDB，91 项使用 PostgreSQL，使用增量水位表 `collection_cursor`，移除 `collected` 宽表与 `revision` 版本管理。业务主键不含 `provider`，跨源同步按业务键合并并保留非空补充列；行情快照按证券保留最新一条，整行替换；`热榜`、`汇率` 等实时快照按交易日覆盖当日最新一条；日频和事件按确认首尾与计划修订窗口采集。首次观测时间不能代替披露时刻。尚未引入完整 PIT 回放。

## 规划与边界

观澜独立维护结构化数据、金融文档和证据。Nexus 按授权协议访问，保留技能、模型编排与记忆。完整规划见[OpenSpec](../../openspec/changes/2026-12-26-guanlan-stock-research/design.md)。以下专题供后续领域实现参考，具体服务边界与验收以增量规格为准。

## 3. 专题设计索引

- [双市场 PIT 数据底座与公开 PDF 语料自动采集](design/data-and-corpus.md)：TET 多源降级适配器、A 股/港股口径差异、10 年 PIT 存储及个股 PDF 授权采集、版本管理及页内证据检索。
- [零幻觉计算内核、AST 因子实验室与双引擎回测](design/compute-and-backtesting.md)：引用式估值与组合优化、纯 NumPy 筹码算法、白名单 AST 因子与已发布模型推理、A 股与港股差异化交易规则回测引擎。
- [五档投研编排、技能矩阵与事后结算闭环](design/agent-and-skills.md)：L1–L5 自适应研究流程、质量门禁与风控一票否决、16 个内置技能（含 20 套 YAML 战法与 12 大师画像）、自动化盯盘及 `T+N` 贝叶斯/IC 记分卡进化闭环。

## 4. 开源参考实现与取舍

| 领域 | 参考项目与核心吸收点 | 关键工程取舍 |
| --- | --- | --- |
| 数据与终端分析 | **OpenBB**（TET `Fetcher[Q,R]`、RRG 轮动）、**akshare**（A/HK 全域接口与 CYQ 算法逻辑）、**FinceptTerminal**（分层 TTL 缓存、杜邦/HRP/Black-Litterman、Monte Carlo 回测检验）、**AlphaSift**（跨进程源健康度、先切片后前复权、中文公告否定消歧、行业桶正交分散与 fd 级 MCP 管道隔离） | 不引入第三方重型框架；将 CYQ 内嵌 JS 重写为纯 NumPy 消除 `py_mini_racer` V8 崩溃；修复巨潮港股 `hke_stock.json` 映射并保留 PDF 直链；行业分散改接标准行业分类并封堵无标签股绕过上限 |
| 多智能体投研 | **TradingAgents v1/v2**（`[eN]` 证据库、引用式 `valuation`/`optimize`、多空与风控辩论、`settlement`）、**TradingAgents-CN**（筹码/板块分析师、质量门禁、防幸存者偏差策略生成）、**TradingAgents-astock**（游资追踪师、同花顺涨停人工题材归因、2024 减持新规硬校验、政策四级效力、历史复盘阻断实时快照、评级单调性统计）、**ai-hedge-fund v1/v2**（12 大师人格、`PEAD`、`Signal[-1,+1]` 合成、IC 记分卡）、**dexter**（相似度软限流、DCF 三重自检）、**daily_stock_analysis**（四象限仪表盘、20 套 YAML 战法、乖离率纪律、`risk_override`、贝叶斯战法权重）、**AlphaSift**（未消化利空代码级 `<=35` 硬封顶、漏报封顶、纯规则对照组与 Alert-First 卡片截断） | 统一承载于 Nexus 原生 Run、并行只读子智能体、版本化技能、受审记忆与 `schedules` 底座；补齐开源项目缺失的**六类游资/量化/拉萨席位字典、多日锁仓砸盘比对、独食板风控与席位滚动溢价率** |
| 量化与回测 | **TA-Lib `>=0.6.5`**（预编译 C 二进制指标内核、`talib.abstract` 预热期元数据、非线性递推算子与 61 种 `CDL*` 形态初筛）、**vnpy 4.0 `alpha`/`trader`**（列式向量化 `Alpha158`/`Alpha101`、`DataProxy`、`ta_function` 分组切片、`open`/`vwap` 盯市回测、`BarGenerator`）、**Qlib**（`pit.py` 双时点折叠、训练集有界 `Processor`、高仿真 `Exchange` 整手与涨跌停约束）、**Backtrader**（`talib` 元类封装、逐 Bar 订单簿含 `Bracket` 挂单、滑点与 15 项绩效归因）、**AlphaSift**（日历网格 Newey-West HAC、Purged H1/H2、全 A 等权去风格化与 BH-FDR 形态毕业门禁）、**AlphaEvo**（L0 Truth Kernel 的 DSR/Null Control/Locked Holdout、双探针运行时 PIT 校验、零偷看入场瓶颈诊断、因果 `RegimeAdaptiveAllocator` 与 G7 双时态 SHA-256 哈希链模拟盘） | 放弃 Qlib `.bin` Cython 存储；用 `ast.parse` 白名单+运行时 PIT 探针替代 `eval()` 并禁用不受信任 `pickle`；吸收 AlphaEvo 时修复 `governance.py` 误将 `ic_std` 当作 `IR` 的缺陷，补齐模拟盘止盈/出场口径与 A/HK 真实税费整手制度，跳过启发式 RSI 原型 |

## 自选归档
迁移 016 新增 watchlist_archive。DELETE /api/v1/watchlist/items/{symbol} 在同一事务保存关注信息并移除当前记录。GET /api/v1/watchlist/archived 仅读本地库。撤销、恢复和重新添加共用 POST /api/v1/watchlist/items，非空新备注覆盖旧备注，新分组与仍有效的原分组合并。按代码加事务锁保护并发移动。恢复生成新的加入时间，旧任务仍按原加入时间校验。降级前须恢复所有归档。

DELETE /api/v1/watchlist/archived/{symbol} 要求传入原始 archived_at 查询参数。purge.py 校验归档版本和任务状态，冲突返回 409。已纳入全市场日线范围的证券保留名录、日线、交易状态、复权因子、迁移 019 登记的共享扩展数据集及对应来源、水位和必要作业引用。全市场快照计划独立保护名录和报价。其余按代码清理注册业务表、来源、水位、研究命中和修订，删除专属作业，从共享任务中去掉对应明细。旧计划如果只显式指定这一只股票，清空范围并停用以免扩大采集范围。后续公共采集仍可能写入该证券。

## 个股总览

从自选或筛选结果打开。首行行情优先采用日期不早于日线的有效本地快照，估值注明日期。右侧展示[个股综合评分](design/stock-workspace.md)，独立于图表周期。总览右栏打开[技术指标评分](design/scoring.md)可核对历史和自选排名。

点击首行「热度排行」可查看个股在东方财富人气榜的最新本地名次。沪深京按对应市场热榜的最新快照匹配，港股按港股人气榜匹配。A 股所属概念只覆盖「板块与指数」中已采集的概念，每个概念以自身最新成员快照为准。按名称和详情代码关联同花顺概念日线，展示收盘和成交额。日线日期与成分日期独立展示，详见[分组采集](design/grouped-collection.md)。

第二行按 vnpy BarGenerator 的首开末收、极值及累加规则合并最多 750 条日线，展示最近 90 期，分时取最近有记录的一天。周月量额分别累加，缺项不估算。价格、成交量、KDJ、RSI14 和 MACD 副图共用交易序号。指向主副图或聚焦后按左右键切换日期，右栏同步显示所选周期的数值、MA5/10/20/60 和红涨蓝跌方向。

个股页的[技术分析](design/technicals.md)提供指定截止日的不复权日线分析。行情主图指标使用完整可用历史预热。RSI 参考 Backtrader 的 Wilder 平滑，平盘取 50。参考 daily_stock_analysis，KDJ 用九期 RSV 和 1/3 递推，K、D 初始为 50。MACD 以首价初始化 EMA12、26，DIF 为两者差，DEA 为 DIF 的 EMA9，第 34 期起展示，柱值为两倍 DIF 与 DEA 之差。方向分别比较 K 与 D、RSI 与 50、DIF 与 DEA、收盘与均线。

[财务体检与估值](design/valuation.md)单列年度拆解、同行比较和情景回看。财务区通过季度、年度、财务明细及[历史基本面](design/research.md#历史基本面)页签切换，指标图分经营业绩、盈利能力、资产负债和现金流。单股读取最近 24 条财报记录，图表按报告期去重并展示最近 6 期。季度展示原披露口径，累计值不做单季差分。年度优先使用年度标记或财年截止日，缺少标记时仅内地股票按自然年末识别。

专题页按财务、公告、新闻、龙虎榜、资金、股东情况和研报调研分组。资金分档独立展示净流入，缺净额时显示可用净占比。两融、南向持股和大宗交易按可用字段绘图，南向按通道拆分，大宗交易按单笔展示。图表和明细按[资金分组与观察期](design/stock-workspace.md)同步查询。

经营业绩对照归母净利润与扣非归母净利润。优先使用同条记录中同时披露的两项，同等条件优先利润表。归母与扣非差额只在同条记录两项齐全时展示，扣非同比采用东财指标原值转小数比。旧记录需重新采集对应期间的指标才能补充新增字段。
