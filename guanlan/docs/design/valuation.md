# 财务体检与估值

进入「个股总览 → 财务体检与估值」。需要先采集目标股的财报、估值、股本和质押记录。沿用[历史基本面](research.md#历史基本面)的业务日、披露日及入库时间过滤。计算仅使用本地数据。缺少财报时仍可自行输入完整 DCF 假设。

## 年度体检

按来源、报告 ID、报告期、币种、会计准则和合并范围关联三表。内地无期间标记时识别自然年末，港股要求年度标记或财年截止月日。优先取最新财年，缺币种或准则时停止跨年比较。连续财年间隔取 358–372 天，最多三期。展开输入可查原始表名、记录号、披露日和金额。

- [杜邦分解](https://corporatefinanceinstitute.com/resources/accounting/dupont-analysis/)使用合并净利润率、营业收入除以平均总资产、平均总资产除以平均权益。平均数取年初与年末均值。无有效分母时不输出该项。
- [Altman Z](https://www.nasa.gov/wp-content/uploads/2023/06/lmi-report-ns106t1-0.pdf#page=41)仅在用户确认上市制造业后启用。按营运资本、留存收益、息税前利润、营业收入各自占总资产比例加权，系数依次为 1.2、1.4、3.3、1，再加同币种最近可见股权市值与账面总负债之比的 0.6 倍。低于 1.81 提示复核。
- [Piotroski F](https://www.ivey.uwo.ca/media/3775523/value_investing_the_use_of_historical_financial_statement_information.pdf)检查 ROA 与经营现金流为正、ROA 改善、经营现金流高于净利润、长期有息负债占平均总资产比重下降、流动比率上升、未发行普通股、毛利率与资产周转率改善。ROA 和周转率以期初资产为分母。缺项不计总分。
- 财务提示覆盖亏损、经营净现金流为负、净现比低于 1、非正权益及商誉超过权益 30%。30% 是本工具的提示阈值。列示最近至多五条质押事件，不推断当前质押余额或违规。
- 可在对应 CSV 三表补充 retained_earnings、long_term_debt、ebit、equity_issued（普通股发行金额，无发行时显式填 0）、fcff、net_debt 等扩展字段。币种用 currency，准则用 standard，实际披露日用 filing_date。缺失的发行额、债务和少数股东权益不能假定为零。

## 同行与现金流折现

自行指定至多十个同行证券代码。以目标股最近可见估值日期、basis 为准，仅统计同日同口径正倍数 PE、PB、PS、Forward PE、PEG、EV/EBITDA。后三项需源记录提供 forward_pe、peg、ev_ebitda。每项列示样本数、中位数及不高于目标倍数的同行占比，不汇总不同货币的绝对金额。

[企业现金流折现](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/lectures/fcff.html)按交易币种元、股填写。基期使用正的企业自由现金流 FCFF，经营现金流和资本支出仅供核对。净债务允许为负。可直接输入 WACC，或将无风险利率加 Beta 乘市场风险溢价作为股权成本，与税后债务成本按市值权重加权。界面以百分数填写，接口以小数接收。

首年增长线性过渡到第五年的永续增长，逐年按年末折现。Gordon 终值折现后加显式期现值得企业价值，减净债务和少数股东权益后除以股数。永续增长率不得达到折现率。敏感性表每格单独重算，行列分别上下浮动一个百分点。终值现值占比超过 75% 或相对同口径参考企业价值偏离超过 30% 时提示。参考值为可见市值加本情景净债务与少数股东权益。

## 保存与回看

迁移 031 新增 valuation_snapshot。登录后向 `/api/v1/research/valuation/{symbol}` POST 提交 as_of、peers 和 manufacturing 可预览，带 scenario 保存计算输入及结果。相同内容复用编号。GET 返回最近 30 份，GET 子路径 `/{id}` 只读原始快照。永久清理该股归档时同步删除其估值快照。快照编号仅在观澜本地使用，未接入 MCP 证据账本。
