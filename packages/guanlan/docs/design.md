# 观澜股票研究设计（规划）

> **状态说明**：本文描述已定稿的目标架构与 [OpenSpec 提案](../../../openspec/changes/2026-12-26-guanlan-stock-research/design.md)，对应能力尚未进入已完成状态；阶段一聚焦 **A 股 + 港股**，模拟盘账本与衍生品定价归入阶段二。

## 1. 总体架构与边界

- **三类资产分离**：结构化行情、PIT 财务与微观资金数据（`guanlan.data`）、非结构化公告/年报/调研纪要/研报 PDF 证据（`packages/knowledge`）、版本化分析技能与受审投研规则/记忆（`skills/guanlan` + `packages/memory`）各司其职，互不替代。
- **单向依赖与组合根装配**：平台通用包不导入 `guanlan`；由 `apps/api` 与 `apps/worker` 显式装配 HTTP 路由、后台作业 Lane（`guanlan_sync`、`guanlan_backtest`、`guanlan_settlement`）、领域工具组（`guanlan`、`guanlan_lab`）与外部 Runtime `toolbox` 只读领域工具桥。
- **双轨证据与确定性计算**：结构化工具输出登记为 Run 级 `[E:n]` 证据句柄（含 `provider`、`as_of`、`filing_date`、`adjust` 与派生输入血缘 `inputs`），与知识库文本证据 `[ID:n]` 并行校验；所有算术、DCF 估值、纯 NumPy 筹码 CYQ、Ledoit-Wolf 组合优化、风控覆写及回测撮合均由确定性 Python 代码执行。

## 2. 平台底座 3 处通用接缝

1. **领域工具组双层门控**：新增默认关闭的 `guanlan`（只读投研）与 `guanlan_lab`（量化与回测）工具组，仅在部署侧至少一个观澜数据源就绪（否则返回 `guanlan_datasource_not_ready`）且智能体开关开启时向 Run 暴露。
2. **纯只读子任务并行与共享证据池**：`task`（`delegate_task`）在显式借出纯只读工具子集时按 `parallel` 并发执行多个专科分析师/大师子智能体，对话历史隔离在子内存，但原子共享父 Run 的 `[E:n]` 结构化证据账本，消耗 Token 计入父级。
3. **跨 Runtime `toolbox` 领域工具桥**：Worker 组合根将已授权只读领域工具注入 Run 级 `toolbox` MCP，使 Codex 与 Claude Code 智能体在相同实时鉴权与审计约束下调用观澜工具。

## 3. 专题设计索引

- [双市场 PIT 数据底座与公开 PDF 语料自动采集](design/data-and-corpus.md)：TET 多源降级适配器、A 股/港股口径差异、10 年 PIT 存储及巨潮/披露易/东财/经济通公开语料安全入库流水线。
- [零幻觉计算内核、AST 因子实验室与双引擎回测](design/compute-and-backtesting.md)：引用式估值与组合优化、纯 NumPy 筹码算法、白名单 AST 因子与已发布模型推理、A 股与港股差异化交易规则回测引擎。
- [五档投研编排、技能矩阵与事后结算闭环](design/agent-and-skills.md)：L1–L5 自适应研究流程、质量门禁与风控一票否决、16 个内置技能（含 20 套 YAML 战法与 12 大师画像）、自动化盯盘及 `T+N` 贝叶斯/IC 记分卡进化闭环。

## 4. 开源参考实现与取舍

| 领域 | 参考项目与核心吸收点 | 关键工程取舍 |
| --- | --- | --- |
| 数据与终端分析 | **OpenBB**（TET `Fetcher[Q,R]`、RRG 轮动）、**akshare**（A/HK 全域接口与 CYQ 算法逻辑）、**FinceptTerminal**（分层 TTL 缓存、杜邦/HRP/Black-Litterman、Monte Carlo 回测检验） | 不引入第三方重型框架；将 CYQ 内嵌 JS 重写为纯 NumPy 消除 `py_mini_racer` V8 崩溃；修复巨潮港股 `hke_stock.json` 映射并保留 PDF 直链 |
| 多智能体投研 | **TradingAgents v1/v2**（`[eN]` 证据库、引用式 `valuation`/`optimize`、多空与风控辩论、`settlement`）、**TradingAgents-CN**（筹码/板块分析师、质量门禁、防幸存者偏差策略生成）、**TradingAgents-astock**（游资追踪师、同花顺涨停人工题材归因、2024 减持新规硬校验、政策四级效力、历史复盘阻断实时快照、评级单调性统计）、**ai-hedge-fund v1/v2**（12 大师人格、`PEAD`、`Signal[-1,+1]` 合成、IC 记分卡）、**dexter**（相似度软限流、DCF 三重自检）、**daily_stock_analysis**（四象限仪表盘、20 套 YAML 战法、乖离率纪律、`risk_override`、贝叶斯战法权重） | 统一承载于 Nexus 原生 Run、并行只读子智能体、版本化技能、受审记忆与 `schedules` 底座；补齐开源项目缺失的**六类游资/量化/拉萨席位字典、多日锁仓砸盘比对、独食板风控与席位滚动溢价率** |
| 量化与回测 | **TA-Lib `>=0.6.5`**（预编译 C 二进制指标内核、`talib.abstract` 预热期元数据、非线性递推算子与 61 种 `CDL*` 形态初筛）、**vnpy 4.0 `alpha`/`trader`**（列式向量化 `Alpha158`/`Alpha101`、`DataProxy`、`ta_function` 分组切片、`open`/`vwap` 盯市回测、`BarGenerator`）、**Qlib**（`pit.py` 双时点折叠、训练集有界 `Processor`、高仿真 `Exchange` 整手与涨跌停约束）、**Backtrader**（`talib` 元类封装、逐 Bar 订单簿含 `Bracket` 挂单、滑点与 15 项绩效归因） | 放弃 Qlib `.bin` Cython 存储；用 `ast.parse` 白名单替代 `vnpy.alpha` 的 `eval()`，禁用不受信任 `pickle`；在 `TA-Lib` 之上封装停牌安全切片、通达信/东财 `cn_sma`/`cn_kdj` 国内口径兼容与前置趋势结构形态校验，叠加 A/HK 微观交易制度 |
