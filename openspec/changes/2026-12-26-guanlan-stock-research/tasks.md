# 实施与验收任务清单（阶段一：A股 + 港股）

所有任务按依赖推进，未完成与未通过真实接口验证前不得提前勾选；阶段二（哈希链模拟盘 `Paper Ledger`、可转债/期权衍生品、美股适配）不在本变更交付范围内。

## P1 A股与港股双市场 PIT 数据底座（路线图 10.1、10.2）

- [ ] P1.1 定义 `guanlan.domain` 标准契约：证券标识（`.SH`/`.SZ`/`.BJ`/`.HK`）、`DataProvenance`（含 `provider`、`market`、`currency`、`as_of`、`filing_date`、`fetched_at`、`adjust`、`is_degraded`、`unverified_fields`）、行情序列、双时间轴财务报表与港股合约 `lot_size`/币种模型。
- [ ] P1.2 建立观澜数据表迁移与列式历史行情仓储：覆盖数据源配置、全市场轻量证券字典表（含退市与 ST 历史区间、港股 `lot_size`）、**用户分层股票清单表（`guanlan_stock_pools` / `guanlan_stock_pool_items`，支持 `deep` 精养与 `light` 轻养两档及 CSV/批量代码/指数绑定导入）**、沪深京与港交所交易日历、指数/行业历史成分进出表（`in_date`/`out_date`）及双时间轴 PIT 财务/事件表。
- [ ] P1.3 实现 `Fetcher[Q, R]` TET 基类、令牌桶限流器、多源优先级降级路由器与交易日历感知的盘中/盘后分层 TTL 缓存。
- [ ] P1.4 实现并逐接口验证 A 股免费公开源适配器（北交所 `920` 新号段优先路由、东财防封随机抖动节流、历史复盘日非 PIT 实时快照阻断；东财/新浪/腾讯行情与复权、BaoStock 10 年历史日线兜底、东财 PIT 财务与业绩预告、龙虎榜买卖席位明细与同花顺营业部抱团榜、涨跌停 6 大股池与同花顺 `getharden` 涨停人工题材归因、行业概念板块、主力资金流、限售解禁与两融），编写断网/限流降级测试。
- [ ] P1.5 实现并逐接口验证港股免费公开源适配器（东财/新浪/腾讯/YFinance 港股行情与每手 `lot_size`、东财港股三大表含 `HKD/CNY/USD` 币种与会计准则映射、经济通 `etnet` 港股机构评级与综合盈利预测、沪深港通南向持股与港股回购/分红），验证港股未披露季报不填 0 及汇率折算一致性。
- [ ] P1.6 在 `apps/worker` 注册 `guanlan_sync` 后台作业 Lane，实现默认**按用户分层股票清单驱动**的增量同步（全市场仅同步轻量代码字典与交易日历；`deep` 池同步 10 年日线 + PIT 财务 + 公开 PDF 语料，`light` 池仅同步结构化日线与 PIT 财务，池外标的问股时走 Just-in-Time 按需懒加载缓存）、幂等重试与健康状态上报。

## P2 公开财报、公告与研报 PDF 自动采集入库（路线图 10.5 前置）

- [ ] P2.1 实现巨潮资讯（CNINFO）双市场披露采集器：同时加载 `szse_stock.json`（沪深京）与 `hke_stock.json`（港股）的 `orgId` 映射，支持定期报告（`fulltext`）与官方机构调研纪要（`relation`）检索及 `static.cninfo.com.cn/{adjunctUrl}` 官方 PDF 直链提取。
- [ ] P2.2 实现港交所披露易（HKEXnews）公告互备采集器、东方财富公开个股/行业券商研报采集器（提取机构、评级、EPS 预测与 `pdf.dfcfw.com` PDF 直链）及深交所互动易/上证 e 互动高价值问答采集器。
- [ ] P2.3 打通 `nexus_core.egress` 安全下载守卫（公网校验、逐跳防 SSRF、文件大小 ≤30MB、内容 SHA-256 幂等去重）与 `packages/knowledge` 文档解析入库流水线，写入 `(symbol, market, doc_type, org, author, publish_date, rating)` 元数据。
- [ ] P2.4 实现知识库投研证据检索封装：在空间 Pre-Filter 权限过滤之上强制叠加 `publish_date <= as_of` PIT 约束，并支持对同一标的并列召回看多与看空/风险提示片段，验证无权知识库零泄漏。

## P3 平台 3 处轻量接缝、双轨证据账本与零幻觉计算内核（路线图 10.3）

- [ ] P3.1 完成平台接缝 1：在 `tool_groups.py` 与 `tool_gates.py` 新增默认关闭的 `guanlan` 与 `guanlan_lab` 工具组及 `guanlan_datasource_not_ready` 门控事实。
- [ ] P3.2 完成平台接缝 2：扩展 `collab.py` 与 `subagent.py`，支持纯只读借出工具集下的 `task`（`delegate_task`）同回合 `parallel` 并发调度，以及父子 Run 安全共享 `RunServices` 中的结构化金融证据账本 `[E:n]`（消息流仍隔离，Token 计入父级）。
- [ ] P3.3 完成平台接缝 3：扩展 `apps/worker/src/nexus_worker/toolbox.py` 支持由组合根注入只读领域工具（`source="domain", read_only=True`），使 Codex（及后续 Claude Code）智能体按运行授权发现和调用观澜只读工具，验证通用包零 `guanlan` 导入。
- [ ] P3.4 锁定 `TA-Lib>=0.6.5,<0.7` 预编译二进制依赖并实现 `guanlan.compute` 核心指标形态与筹码计算：安全 AST 序列计算 `calc`、多周期 `BarGenerator`、`TA-Lib` 停牌安全切片与 `talib.abstract` 预热缓冲封装、国际标准与国内通达信/东财 `cn_sma`/`cn_kdj`/`BIAS` 双口径、61 种 `CDL*` 形态初筛叠加因果前置趋势与双底/VCP 结构形态解释、纯 NumPy 150 档三角衰减日 K 筹码分布 `CYQ`（零 V8 依赖）及板块 RRG 相对轮动坐标。
- [ ] P3.5 实现估值、财务排雷、龙虎榜游资博弈与组合风险计算：CAPM WACC（含 A/HK 行业锚定表）、多阶段 DCF + 敏感性网格 + 三重合理性自检、同行相对估值 `Comps`、杜邦分解/Altman-Z/Piotroski-F 与 2024 减持新规三条硬校验（破发/破净/分红未达标控股股东减持锁定）、六类席位图谱库与多日锁仓/砸盘/独食板/拉萨接盘/90日滚动溢价率定量指标、解析解 Ledoit-Wolf 收缩协方差 + 受限单纯形均值方差/风险平价/HRP/Black-Litterman 组合优化、VaR/CVaR 及狙击点位提取校验器。
- [ ] P3.6 注册阶段一 8 个正交领域工具（`guanlan` 组 6 个只读并行工具 + `guanlan_lab` 组 2 个回测与决策工具），对阶段二预留的 `derivatives` 与 `paper_*` 动作稳定返回 `capability_planned`，完成 `ToolGateway` 实时鉴权、大输出 Spill 与审计测试。

## P4 安全 AST 量化因子实验室与 A股/港股双引擎回测（路线图 10.6）

- [ ] P4.1 实现 `ast.parse` 白名单算子引擎（19 个 `ts_*` 时序算子 + 基于 `TA-Lib` 按标的分组加速的 `ta_*` 非线性递推算子族如 `ta_rsi`/`ta_natr`/`ta_adx`/`ta_kama`/`ta_sar`/`ta_mfi` + 5 个 `cs_*` 截面算子 + `cs_ind_neutralize` 行业市值中性化，拒绝一切 `eval` 注入），内置 `Alpha158`、`Alpha101`、按 `filing_date` 触发的 A/HK `PEAD` 盈余漂移因子及筹码资金复合因子。
- [ ] P4.2 实现仅在 `train_period` 拟合统计量的防泄漏 `Processor`、单因子 IC/RankIC/ICIR/五分位分层收益评估器，以及禁用 `pickle` 的版本化量化模型注册表与带验证摘要/适用限制的只读推理工具。
- [ ] P4.3 实现 `MarketRules` 两地微观交易规则：基于 `$factor` 还原真实成交价处理 A 股（100股/科创200股+1股整手、T+1 锁仓、主板10%/双创20%/北交30%/ST 5% 涨跌停封板不可买卖、2023-08-28 前后分段单边印花税与最低 5 元佣金）与港股（T+0、每只股票独立 `lot_size` 整手、双边 0.1% 印花税向上取整至 1 港元及各项征费、多币种折算）、停复牌冻结与退市最后交易日公允清算。
- [ ] P4.4 实现单股/精选池事件驱动回测引擎（`Market`/`Limit`/`Stop`/`Bracket` 止盈止损挂单、极值截断滑点、成交量占比容量上限）及策略参数/DSL L2 语义与 L3 试运行自修正校验（强制拦截静态股票池长期回测幸存者偏差与通道突破未来函数）。
- [ ] P4.5 实现历史成分股截面组合回测引擎（`TopkDropout` 与目标权重调仓、`open`/`vwap` 撮合、逐日盯市 `trading_pnl` + `holding_pnl` 分解）、`guanlan_backtest` 后台作业派发，以及 15 项标准绩效归因 + Monte Carlo 路径扰动稳健性报告，完成防未来信息泄漏专项单测。

## P5 五档投研编排、内置技能体系与 T+N 决策结算闭环（路线图 10.4、10.5）

- [ ] P5.1 实现 `guanlan.orchestration` 质量门禁（校验 `[E:n]`/`[ID:m]` 引用真实性与报告完整性）与确定性风控一票否决器 `risk_override`（乖离率超限、退市/立案高危、必审风控未完成时自动降级买入建议并标注降级边界）。
- [ ] P5.2 编写并通过检疫扫描导入 `skills/guanlan/` 下全部 16 个内置投研技能，内置 20 套 YAML 战术战法（龙头、情绪周期、缠论、VCP、缩量回踩等）、12 位投资大师定量/定性画像及 A/HK 行业 WACC 参考表。
- [ ] P5.3 交付基于平台 `schedules`（`script_then_agent` 异动预筛零 Token 空跑）与多 IM 渠道渲染的自选股盘中异动盯盘、A股/港股盘后复盘自动化配置模板。
- [ ] P5.4 实现 `guanlan_decision` 决策登记与 Worker `guanlan_settlement` 盘后自动结算作业：按沪深 300 / 恒生指数回填到期决策 `T+1/5/20/60` 收益、超额 Alpha、方向准确率 `direction_accuracy`、五档评级单调性 `rating_monotonicity`（`<20` 样本噪音提示）与狙击点触发结果，计算有界 `[0.83, 1.20]` 经验贝叶斯战法权重与分析师 IC t-stat 记分卡，并通过 `propose_memory_draft` 生成反后视镜偏见的待审核复盘草稿；同时打通版本化投研规则的提交审核流程。

## P6 Web 工作台投研视图、API 与专项评估验收

- [ ] P6.1 实现 `/api/v1/tenants/{id}/guanlan/*` 管理与查询 API（数据源加密凭据配置与接口健康探测、**分层股票清单 CRUD / 批量粘贴与 CSV 导入 / 指数轻养池订阅**、语料同步触发与状态、已发布模型目录、回测详情与决策记分卡），严格校验空间归属与 RBAC 权限。
- [ ] P6.2 在 `apps/web` 实现四象限决策仪表盘消息卡片、K 线+筹码峰+狙击点位交互图、回测净值与回撤归因面板、`[E:n]` 结构化证据溯源抽屉及管理端观澜数据源配置页，确保阶段二未开放能力明确显示规划标记且无 404。
- [ ] P6.3 构建 `evals/guanlan/` 跨市场投研评估集（A 股与港股事实准确性、`[E:n]`/`[ID:m]` 引用有效率 100%、工具选择、风控覆写与防未来泄漏），完成全链路回归测试、前端 `pnpm type-check` / `pnpm build` / `pnpm test` 及真实公开数据源在线验收。
