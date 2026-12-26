# hyoga-nexus-guanlan（观澜股票研究领域包）

`packages/guanlan` 是 Hyoga Nexus 的股票研究与量化回测领域扩展包，面向 **A 股（沪/深/京）与港股（联交所）** 提供 Point-in-Time（PIT）多源数据服务、公开财报公告与研报 PDF 自动采集、零幻觉引用计算、L1–L5 自适应投研编排辅助、安全 AST 因子实验室及双引擎历史回测能力。

> **当前状态**：已完成架构定稿与 [OpenSpec 提案](../../openspec/changes/2026-12-26-guanlan-stock-research/proposal.md)，代码处于待实施阶段（模块占位，尚未注册为已验收生产工具）。

## 依赖边界

- `packages/guanlan` 仅依赖 `hyoga-nexus-core` 及锁定的科学计算/解析库；平台通用包（`core`、`platform`、`tools`、`skills`、`mcp`、`knowledge`、`memory`、`runtimes`）**严禁反向导入 `guanlan`**。
- 由应用组合根 `apps/api` 与 `apps/worker` 显式装配观澜 HTTP 路由、后台作业 Lane（`guanlan_sync`、`guanlan_backtest`、`guanlan_settlement`）、Native 领域工具组（`guanlan`、`guanlan_lab`）及外部 Runtime `toolbox` 只读领域工具桥。
- 配套的 16 个内置投研技能、20 套 YAML 战术战法与 12 位投资大师画像存放于仓库根目录 `skills/guanlan/`，经 `import-builtin-skills` 发布至系统租户。

## 包目录职责

| 子目录 | 职责 |
| --- | --- |
| `src/guanlan/domain/` | 跨市场证券标识（`.SH`/`.SZ`/`.BJ`/`.HK`）、`DataProvenance`、双时间轴财务模型、结构化证据 `[E:n]` 与决策仪表盘 DTO |
| `src/guanlan/data/` | OpenBB 式 TET `Fetcher[Q, R]` 多源降级适配器、10 年 PIT 存储、历史成分股与四通道公开 PDF 语料采集器 |
| `src/guanlan/compute/` | 引用驱动确定性计算：`calc`、技术指标/乖离率、纯 NumPy 筹码 CYQ、WACC/DCF/Comps、杜邦/排雷、Ledoit-Wolf 组合优化、VaR/CVaR 与狙击点校验 |
| `src/guanlan/hotspots/`、`dragon_tiger/`、`announcements/` | 市场情绪周期与 RRG 板块轮动、龙虎榜游资/机构席位画像、重大公告与盈余惊喜事件提取 |
| `src/guanlan/quant/` | `ast.parse` 白名单算子因子引擎（`Alpha158`/`Alpha101`/`PEAD`）、防泄漏预处理、IC 分层评测与已发布模型只读推理 |
| `src/guanlan/backtesting/` | A 股与港股差异化 `MarketRules`、事件驱动订单簿回测（含策略 DSL 自修正）与历史成分股截面组合回测 |
| `src/guanlan/orchestration/`、`evaluations/` | L1–L5 深度配置、引用质量门禁、确定性风控一票否决（`risk_override`）、盘后 `T+N` 结算与贝叶斯/IC 记分卡 |
| `src/guanlan/tools/` | 向平台 `ToolRegistry` 与 `toolbox` 登记的领域工具定义与处理器 |

## 模块文档导航

- [功能需求与阶段边界](docs/requirements.md)
- [总体设计与专题索引](docs/design.md)
