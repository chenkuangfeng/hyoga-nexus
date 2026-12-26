# 日线来源接入与验证

[分组任务](grouped-collection.md)负责供应商排序与重试，腾讯分页入口位于 [market 包](../../backend/src/guanlan/market/)。参考 daily_stock_analysis 的 data_provider/base.py 中 BaseFetcher 的取数、归一化和清洗顺序，以及 DataFetcherManager 的优先级与失败切换。按数据类型定义最小协议，指标计算留在分析层。腾讯备用接口参考 tencent_fetcher.py 的显式日期窗口，观澜统一请求不复权 day。东方财富映射参考 AKShare 的 stock_zh_a_hist。

| 模块 | 职责 |
|---|---|
| contracts.py | DailyFetcher 接收客户端、标准代码和日期闭区间，返回 RawDaily。Source 分开标识入口、供应商和市场。 |
| providers/ | 每个供应商独立文件，固定 HTTPS 地址，转换代码和响应字段，不能操作清单、事务或队列。 |
| registry.py | 仅注册已核验的入口与市场，元组顺序决定优先级，每个任务读取一次。 |
| routing.py | 逐页尝试，每次请求前等待 60 除以任务每分钟上限的秒数，默认 60 次，范围 6–200。每次发送前回调 sync.authorize。网络、空页、异常价格或格式错误可换源。401、403、代码或币种不符终止当前证券。429 屏蔽本任务该供应商全部入口，冷却截止写入 source_cooldown。新任务启动时跳过仍在冷却的供应商，至少 300 秒，较长 Retry-After 优先。 |
| quality.py | 统一过滤区间，检查币种、日期唯一性、价格和上下界，整页通过才返回。 |
| windows.py、repository.py | 分别管理增量窗口与标准行情版本。价格、扩展字段和口径均不变时保留原 provider，币种、复权标识或原量单位修订可在同价重采时生效，新尝试见任务结果。 |

任务结果每个证券的 attempts 包含 provider、start、end 和 error。只记录入口标识和错误码。取消、接管或执行中断时可能没有最终结果，已提交的价格版本保留。出站前与写入前均复核任务租约和当前日线授权。每一页只采用一个合格响应，尚不检测缺失交易日或跨源价格分歧。

联网和 CSV 日线的原成交量、成交股数、成交额、换手率和振幅允许为零或缺失，负值使该来源批次失败。涨跌额和涨跌幅允许为负。
n重采时原成交量、单位和成交股数成组更新。只提供股数会清除旧原量及单位，只提供原量会清除旧股数。换手率随本次分母口径更新，未提供口径则清除旧口径。零值有效。整组数值缺失时保留原组，单独提供标签不会修改历史记录。

联网日线在同一请求窗口内按证券和交易日验重。即使价格相同，重复记录也会使该来源批次失败，不推进该批水位。自动模式按原有顺序尝试其他来源。跨任务重采仍允许修订，CSV 补录规则不变。

## 入口与扩展

- tencent 主入口覆盖沪深京港。tencent_web 备用入口只开放沪深港。两者属于同一供应商。2024-07-01 至 2026-01-30 的 SH.600519、SZ.000001、HK.00700 样本分别比对 388、388、392 条，日期和 OHLC 一致。BJ.920001 备用入口未通过核验。
- 东方财富日线通过 [feeds.py](../../backend/src/guanlan/collection/feeds.py) 采集沪深港 OHLC、成交量、成交额、振幅、涨跌额、涨跌幅和换手率。独立的 providers/eastmoney.py 仅为基础价格候选，不参与腾讯分页。
- 新增来源先在 providers 实现 DailyFetcher，在 tests/test_sources.py 覆盖异常、限流、错码和退池。逐市场用获准样本核对币种、交易日期、复权口径、价格、分页边界和出站权限，再加入注册表、更新前端来源名及部署说明。若窗口上限低于 600 自然日，先适配分页并逐次复核权限。复权、分钟线及财务数据需独立定义契约。

## 东财样本核验

在 guanlan 目录执行 `uv run --locked python -m guanlan.collection.check_daily`。只读请求 SH.600519、SZ.000001、HK.00700 在 2025-01-06 至 01-10 的不复权日线，输出原始行和映射结果，不访问数据库。任一市场请求失败、日期缺失或乱序、开收高低价映射不符或非正或非有限、开收价超出当日区间、量额或换手率校验失败均返回非零退出码。按沪深每手 100 股、港股按股换算，用成交均价与当日高低价交叉检查，并核对振幅、涨跌幅和换手率从百分数转换为小数，涨跌额保留价格单位。振幅不得为负，涨跌字段允许负值或零。通过仅说明样本内部一致，仍需独立来源复核单位和统计口径。

加 `--save /path/to/samples` 可在校验前留存三份原始响应，文件按 `SH.600519.json` 等命名，已有文件不会覆盖。断网时用 `uv run --locked python -m guanlan.collection.check_daily --replay /path/to/samples` 逐市场回放，缺件或损坏会报告失败并继续检查其余文件。离线结果仅验证给定样本，不能据此认定当前接口可用。

### 双源样本与覆盖报告

在观澜目录使用新的样本目录和报告文件名。下列命令分别执行联网留存和断网对照。

```bash
uv run --locked python -m guanlan.collection.check_daily --compare --save /tmp/guanlan-days --report /tmp/guanlan-live.json
uv run --locked python -m guanlan.collection.check_daily --compare --replay /tmp/guanlan-days --report /tmp/guanlan-replay.json
```

`--compare` 为每只证券增加一次腾讯主入口请求，样本名如 `tencent.SH.600519.json`。按交易日精确比较不复权开收高低价和换算后的股数。腾讯缺成交量也记为差异。仅适用于上述三只固定样本，不能独立证明成交额、换手率或全市场单位。

`--report` 可单独使用，文件已存在时拒绝覆盖。按市场查看预期日期、各源实际日期和缺日（`missing` 为 null 表示未知），以及字段差异（`differences` 为 null 表示未比对）。缺日、差异、来源失败或报告写入失败均返回非零退出码。两源只比对共同日期，需同时查看缺口和 `ok`。
