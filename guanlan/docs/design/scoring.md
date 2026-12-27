# 技术指标综合评分

在「我的分析 → 我的自选」打开个股总览，点右上评分卡查看明细、历史趋势和自选排名。可指定截止日期、切换版本、重算单股或自选池。归档股票退出排名，彻底清除时删除该股成绩和进度。

## 数据与调度

升级到迁移 017 后，后台调度每分钟检查当前版本和自选池。沿用上海时间 18 点的日线截止口径，之前只处理截至昨天的数据，重启后可补算。评分仅读本地 daily_bar，不触发采集。价格统一使用现有不复权口径，除权除息可能影响分数。成交量按股计。

scoring/store.py 分批读入日线、交易日历和停牌状态。engine.step 按时间正序复用 collection.indicators.advance 的均线、EMA、Wilder RSI、KDJ 和总体标准差。已知停牌或零量跳过，已知开市日缺行情或价格无效则重新预热。缺少交易日历时无法识别全部缺口。默认至少 65 个有效交易日，参数延长时自动增加预热窗口。预热期间无分数和排名。

score_rule 保存不可覆盖的配置，只有一个启用版本。Parquet 数据集 technical_score 按代码、版本和日期幂等写入分数及 JSON 明细。DuckDB 对当前自选池按日排名后筛选，回测按批读取分数。PostgreSQL 的 score_progress 保存每股每版本的递推状态及有限窗口。历史数据更新会触发回放。按历史日期重算只推进到指定日，之后的结果待该版本再次运行到最新日期时刷新。单股计算失败列入 errors，其他股票继续处理。

## 配置与解释

在「评分规则」复制当前 JSON，修改后输入新版本号另存，可先手动重算核对，再启用。GET rules 可查看完整默认值。参数由 scoring/config.py 校验，计分逻辑位于 scoring/model.py。

| 模块 | 默认权重 | 参数和计分方式 |
| --- | ---: | --- |
| MA | 25 | 5、10、20、60 日排列和斜率，ma_lags 控制回看 |
| MACD | 20 | 12、26、9，带符号柱值，cross_days 含当天 |
| VOL | 20 | 量比使用此前 5 日均量，均量趋势及上涨量占比包含当天 |
| RSI | 15 | 14 日，rsi_bounds 分档 |
| KDJ | 10 | 9、3、3，区间、方向及近期金叉 |
| BOLL | 10 | 20 日、2 倍标准差，零带宽用 boll_flat |

weights 中 0 停用该项，总和须为 100。各项原始得分除以该项原始满分后乘权重。分档的 *_bounds 递增，*_points 从最低档起填写。独立条件按明细顺序填写。risk_points 依次对应短中期乖离、连续暴涨、放量滞涨、放量大跌、长上影、MACD 顶背离。两种乖离只扣较高项，其余按序扣到 risk_cap，明细保留触发和实际扣分。最终分限制在 0 至 100。grades 为 E 至 S 的起分，trend 按 5 日变化划档。计算保留浮点精度，界面显示两位小数。

## 接口

路径前缀为 `/api/v1/scores`，使用工作台登录会话，POST 带 `X-Guanlan: 1` 和 JSON 请求体。

| 方法及路径 | 参数示例 |
| --- | --- |
| POST run | `{"symbols":["SH.600519"],"tradeDate":"2025-12-31","ruleVersion":"v1","rebuild":true}` |
| POST query | `{"sortBy":"scoreChange5d","direction":"desc","minimum":{"totalScore":70},"maximum":{"riskScore":5},"details":false}` |
| GET history/SH.600519 | `?ruleVersion=v1&limit=90`，按日期倒序 |
| GET rules | 列出版本和参数 |
| POST rules | `{"version":"v2","config":{"cross_days":4}}`，省略配置项使用程序默认值 |
| POST rules/v2/activate | 切换自动评分版本 |

run 默认增量，省略 symbols 使用全部当前自选。query 支持分项、总分、扣分、变化及评级筛选和 offset、limit 分页。排名先于筛选，按同日同版本当前自选中有效成绩降序，并列同名次。百分位为分数小于或等于该股的占比。历史排名随自选池变化。变化和统计仅使用同版本完整窗口，历史不足返回 null。

backtesting.score_samples 按版本、日期及分数闭区间流式读取样本。预留 1、3、5、10、20 日收益率、上涨概率、最大回撤和样本数统计。未来行情仅供独立回测使用，当前评分未经收益验证。
