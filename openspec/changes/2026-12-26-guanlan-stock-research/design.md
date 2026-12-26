# 观澜股票研究技术架构与集成设计

## 1. 模块边界与组合根装配

- **单向依赖规则**：`packages/guanlan` 仅依赖 `hyoga-nexus-core` 及锁定的科学计算/数据解析库（`numpy`、`pandas`、`TA-Lib>=0.6.5,<0.7` 预编译二进制 Wheel、`pydantic`、`httpx`、`pypdf`、`beautifulsoup4`，可选 `polars`/`scipy` 加速）；`core`、`platform`、`tools`、`skills`、`mcp`、`knowledge`、`memory`、`runtimes` 不得导入 `guanlan`。
- **组合根注入**：
  - `apps/api` 注册 `/api/v1/tenants/{id}/guanlan/*` 管理与只读查询端点（数据源凭据与连通性探测、自选池语料同步状态、已发布量化模型目录、回测记录与决策结算记分卡）。
  - `apps/worker` 在启动时构建进程级 `ToolRegistry`（合并 `nexus_tools.builtins()` 与 `guanlan.tools.register_guanlan_tools()`），向 `background_jobs` 注册 `guanlan_sync`（行情财务与公开 PDF 语料增量采集）、`guanlan_backtest`（长周期全截面回测）和 `guanlan_settlement`（盘后 T+N 决策回填结算）作业处理器，并将已授权只读领域工具注入 Native `PublicGateway` 与外部 Runtime `toolbox` MCP。

## 2. 平台底座 3 处通用接缝

1. **领域工具组门控（`tool_groups.py` & `tool_gates.py`）**：
   - `TOOL_GROUPS` 新增 `ToolGroup('guanlan', '观澜投研', default_enabled=False)` 与 `ToolGroup('guanlan_lab', '量化与回测', default_enabled=False)`。
   - `GateFacts` 新增 `guanlan_enabled: bool = False`（至少一个观澜数据源配置就绪并通过探测时为真），不可用时返回原因码 `guanlan_datasource_not_ready`；默认关闭确保历史已发布智能体版本权限零扩大。
2. **纯只读子任务并行调度与共享证据池（`collab.py` & `subagent.py`）**：
   - `delegate_task`（公开面投影为 `task`）支持动态 `ConcurrencyHint`：当参数显式声明 `tools` 且借出工具集非空、在注册表中全部满足 `read_only=True` 时，调度模式为 `parallel`，否则为 `exclusive`。
   - `RunServices.run_state` 维护协程安全的 `financial_evidence` 字典与单调递增计数器（挂起恢复后沿用快照序号）。`SubagentRunner` 将父级 `financial_evidence` 句柄传入子智能体 `RunServices`（子智能体对话历史仍留在内存 `ChildStore`），使多个并发专科子智能体写入全局唯一的 `[E:1]..[E:k]`，主智能体可直接对子报告引用的 `[E:n]` 调用 `guanlan_compute` 并完成终稿引用校验。
3. **外部 Runtime `toolbox` 只读领域工具桥（`apps/worker/src/nexus_worker/toolbox.py`）**：
   - `toolbox` 构造器接收组合根传入的只读领域工具映射（`source="domain"` 且 `read_only=True`），与平台内置只读工具统一纳入按 Run 授权裁剪的 `search` 与 `call` 分派面；每次调用复核实时数据库授权、参数守卫与审计，严禁通过 `toolbox.call` 转发任意脚本。

## 3. A股 + 港股 PIT 数据与公开 PDF 语料流水线

### 3.1 TET 数据适配器与两地制度差异
- 所有外部数据源继承 `Fetcher[Q, R]`（`transform_query` → `aextract_data` → `transform_data`），统一包装 `DataProvenance(provider, market, currency, as_of, filing_date, fetched_at, adjust, is_degraded, unverified_fields)`。
- **分层股票清单驱动采集与懒加载**：默认不全市场漫灌拉取 8,000+ 只股票历史数据；系统仅预置轻量全市场证券代码/简称/行业/每手股数字典表与交易日历，围绕用户配置的**股票清单（`guanlan_stock_pools`）**按档位同步——`deep` 精养池同步 10 年日线、PIT 财务及近期财报/公告/调研/研报 PDF 入知识库；`light` 轻养池（如勾选的行业或宽基指数池）仅同步日线与 PIT 结构化财务供截面因子与回测使用、跳过 PDF 下载；清单外标的在对话调用时按需实时拉取（Just-in-Time）并缓存。关系表存储字典、清单、日历、历史成分进出表（`in_date`/`out_date`）及双时间轴（`report_period`、`filing_date`）财务指标；日/分钟线与复权因子 `$factor` 存列式文件。
- **港股特殊口径处理**：港股财报显式携带 `account_standard`（`IFRS`/`HKFRS`/`US_GAAP`）与 `report_currency`（`HKD`/`CNY`/`USD`），估值倍数计算前按对应时点汇率统一折算为交易币种 `HKD`；港股季报非强制披露，缺失季度标记 `period_not_disclosed`，禁止用 0 填充或线性插值伪造单季数据。

### 3.2 四通道公开 PDF 与研报自动采集入库
1. **巨潮资讯（CNINFO）双市场官方披露通道**：调用 `hisAnnouncement/query`，同时加载 `szse_stock.json`（沪深京）与 `hke_stock.json`（港股）的 `orgId` 映射，覆盖定期报告（`tabName="fulltext"`）与官方机构调研纪要（`tabName="relation"`），提取 `https://static.cninfo.com.cn/{adjunctUrl}` 官方 PDF 直链。
2. **港交所披露易（HKEXnews）互备通道**：针对巨潮未覆盖的港股通函、翌日披露报表（股份回购）与业绩公告提供官方备份检索与下载。
3. **东方财富公开券商研报与经济通港股预测通道**：从东方财富研报接口提取个股（`qType=0`）与行业（`qType=1`）研报元数据及 `https://pdf.dfcfw.com/pdf/H3_{infoCode}_1.pdf` 直链；港股同步采集经济通 `etnet` 评级总览、目标价与综合盈利预测。
4. **安全下载与知识库联动**：所有下载经 `nexus_core.egress` 校验公网 IP、限制响应体大小（默认 ≤30MB）与内容类型（`application/pdf` / `text/html`），按内容 SHA-256 幂等去重后送入空间指定的投研知识库解析分块，写入结构化文档元数据；检索时在知识库 Pre-Filter 基础上叠加 `publish_date <= as_of`，并成对召回正向与负向/风险片段。

## 4. 零幻觉计算、量化因子与双引擎回测

- **确定性金融计算（`guanlan/compute`）**：
  - 所有计算函数仅接受已登记的 `[E:n]` 载荷或显式校验过的假设参数，结果生成新 `[E:m]` 并记录 `inputs` 血缘。
  - **`TA-Lib` C 内核与本土双口径技术形态层**：通过停牌安全切片（剥离停牌空行防 `NaN` 污染）与 `talib.abstract`（`lookback` + `unstable` 预热缓冲）封装 `TA-Lib>=0.6.5`；同时提供国际标准口径与国内通达信/东财 `cn_sma`/`cn_kdj`/`cn_rsi`/`BIAS` 对齐口径，以及 61 种 `CDL*` 蜡烛图初筛叠加因果前置趋势与双底/VCP 复合结构形态解释。
  - **纯 NumPy 筹码分布 `compute_cyq` 与四层龙虎榜游资博弈引擎**：筹码在 150 档价格网格上按日均价三角分布叠加并以 `(1 - turnover_rate)` 逐日衰减；龙虎榜维护版本化六类席位图谱库（`INSTITUTION` 机构、`NORTHBOUND` 陆股通、`TOP_HOT_MONEY` 一线游资及风格标签、`QUANT_DESK` 量化高频、`RETAIL_CAMP` 东财拉萨散户营、`SYNDICATE` 协同席位），结合同花顺涨停人工题材归因定量输出多日锁仓/砸盘状态、买席集中度独食预警、拉萨散户接盘警示及 90 日滚动席位次日溢价率；限售解禁排雷内置 2024 减持新规（破发/破净/三年分红 <30% 封锁控股股东减持路径）硬校验。
  - **估值与组合优化**：CAPM WACC 附带 A 股/港股行业折现率参考区间；多阶段 DCF 输出 `WACC × 永续增长率` 敏感性矩阵并强制执行三重自检（终值占比 >75% 告警、永续增长率 ≥ WACC 拒绝、隐含 EV 偏离市值 >30% 提示复核）；组合优化采用解析解 Ledoit-Wolf 协方差收缩与原对偶有效集受限单纯形均值方差、风险平价、HRP 与 Black-Litterman。
- **安全 AST 因子与已发布模型（`guanlan/quant`）**：
  - 使用 `ast.parse` 白名单语法树解释 `ts_*`（19 个时序算子）、`ta_*`（基于 `TA-Lib` 按标的分组加速的非线性递推算子如 `ta_rsi`/`ta_natr`/`ta_adx`/`ta_kama`/`ta_sar`/`ta_mfi`）与 `cs_*`（5 个截面算子及行业市值中性化），拒绝一切属性访问、函数定义与 `eval()`；内置 `Alpha158`、`Alpha101`、按 `filing_date` 触发的 `PEAD` 及筹码资金复合因子。
  - 预处理 `Processor` 严格仅在 `train_period` 拟合统计量；模型权重仅允许 JSON / LightGBM `.txt` / ONNX + SHA-256 校验，禁止 `pickle`；推理工具必须一并返回预测目标、周期、样本外 IC/RankIC 验证摘要与适用限制。
- **A股/港股双引擎回测（`guanlan/backtesting`）**：
  - 共用 `MarketRules`：信号基于复权价，下单股数通过 `$factor` 还原不复权真实价后按 A 股（100股/科创200股+1股）或港股（标的 `lot_size`）取整；强制校验 A 股 T+1 锁仓、涨跌停封板不可买卖、停牌冻结、退市最后交易日公允清算、A 股历史分段单边印花税（2023-08-28 分界）+ 最低 5 元佣金，以及港股 T+0、双边 0.1% 印花税（向上取整至 1 港元）与各项交易征费。
  - 提供单股/精选池事件驱动回测（支持 `Market`/`Limit`/`Stop`/`Bracket` 挂单及策略 DSL L2 语义 + L3 试运行自修正）与全截面组合回测（`TopkDropout` / 目标权重、`open`/`vwap` 成交、逐日盯市 `trading_pnl` + `holding_pnl` 分解），输出 15 项标准绩效指标与 Monte Carlo 稳健性区间。

## 5. 五档投研编排、风控否决与 T+N 结算闭环

- **五档模式**：L1 快照（1-2 轮直出）、L2 实战纪律仪表盘（20 套 YAML 战术战法路由 + 四象限狙击作战卡）、L3 自主财报深潜（同工具 3 次/0.7 相似度软预警防死循环 + 公告研报交叉验证）、L4 投研委员会（并行专科分析师 → 多空辩论 → 研究总监综合 → 风控复核）、L5 12 大师人格 + 量化信号合成台（区分 `long_only` 与 `long_short` 权限合成权重）。
- **双门禁保护**：
  - `quality_gate` 拦截空报告、未完成兜底黑名单及未登记的伪造 `[E:n]`/`[ID:m]` 引用；
  - `risk_override` 由确定性 Python 规则执行：短期乖离率违纪追高（普通股 `BIAS5 > 5%`、确认龙头 `> 7%`、极端 `> 10%`）、必审风控阶段未完成、退市风险警示或关键财务证据缺失时，强制拦截/下调 `buy`/`add` 建议并注入顶栏风险警示。
- **T+N 结算与受审进化**：Worker `guanlan_settlement` 盘后自动回填到期决策相对沪深 300 / 恒生指数的 `T+1/5/20/60` 超额收益与狙击买点/止损触发状态，输出方向准确率 `direction_accuracy`、五档评级 Alpha 单调性检验 `rating_monotonicity`（样本 `<20` 标小样本噪音警告），更新经验贝叶斯战法权重（Beta(15,15) 先验，有界乘子 `[0.83, 1.20]`）与分析师 IC t-stat 记分卡；异常偏差样本按无后视镜偏见模板调用 `propose_memory_draft` 生成待审核经验草稿，由人工确认后生效。
