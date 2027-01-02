"""公开来源固定契约。日期和维度取上游列名，空日期表示按观测或请求期保存。"""

from typing import NamedTuple


class Dataset(NamedTuple):
    """限定市场、目标类型、日期列、业务维度、SDK 入口及浏览列。"""

    markets: str
    scope: str
    day: str
    dimension: str
    function: str
    columns: tuple[str, ...]


THS_FLOWS = {
    f"同花顺{kind}资金首页": Dataset(
        "SH",
        "public",
        "-",
        "详情代码",
        f"ths_{slug}_flow_page",
        (
            "详情代码",
            "板块名称",
            "序号",
            "页码",
            "指数点位",
            "涨跌幅",
            "流入资金(亿)",
            "流出资金(亿)",
            "净额(亿)",
            "公司家数",
            "领涨股",
            "领涨代码",
            "领涨股涨跌幅",
            "当前价(元)",
        ),
    )
    for kind, slug in (("行业", "industry"), ("概念", "concept"))
}

THS_DATASETS = {
    **THS_FLOWS,
    "同花顺板块目录": Dataset(
        "SH",
        "public",
        "-",
        "详情代码",
        "ths_directory",
        ("详情代码", "类别", "板块名称"),
    ),
    "同花顺个股行业": Dataset(
        "SH SZ BJ",
        "stock",
        "-",
        "-",
        "ths_stock_industry",
        ("一级行业", "二级行业", "三级行业"),
    ),
    "同花顺个股概念": Dataset(
        "SH SZ BJ", "stock", "-", "-", "ths_stock_concepts", ("涉及概念",)
    ),
    "同花顺行业成员": Dataset(
        "SH",
        "ths_industry",
        "-",
        "代码",
        "ths_industry_members",
        ("详情代码", "指数代码", "代码", "名称", "最新价", "涨跌幅"),
    ),
    "同花顺行业日线": Dataset(
        "SH",
        "ths_industry",
        "日期",
        "-",
        "ths_industry_daily",
        ("详情代码", "指数代码", "开盘", "最高", "最低", "收盘", "成交量", "成交额"),
    ),
    "同花顺概念成员": Dataset(
        "SH",
        "ths_concept",
        "-",
        "代码",
        "ths_concept_members",
        ("详情代码", "指数代码", "代码", "名称", "最新价", "涨跌幅"),
    ),
    "同花顺概念日线": Dataset(
        "SH",
        "ths_concept",
        "日期",
        "-",
        "ths_concept_daily",
        ("详情代码", "指数代码", "开盘", "最高", "最低", "收盘", "成交量", "成交额"),
    ),
}

DATASETS = {
    **THS_DATASETS,
    "中证指数估值": Dataset(
        "SH",
        "index",
        "日期",
        "-",
        "stock_zh_index_value_csindex",
        ("市盈率1", "市盈率2", "股息率1", "股息率2"),
    ),
    "指数成分权重": Dataset(
        "SH",
        "index",
        "日期",
        "成分券代码",
        "index_stock_cons_weight_csindex",
        ("成分券名称", "权重"),
    ),
    "中证调样公告": Dataset(
        "SH", "notice", "公告日期", "id", "get_changes", ("标题",)
    ),
    "AH配对比价": Dataset(
        "HK",
        "public",
        "-",
        "A股代码",
        "stock_zh_ah_spot_em",
        ("H股代码", "比价", "溢价", "最新价-HKD", "最新价-RMB"),
    ),
    "北交所两融汇总": Dataset(
        "BJ",
        "daily",
        "-",
        "-",
        "stock_margin_bse",
        ("融资买入额", "融资余额", "融券余额", "融资融券余额"),
    ),
    "北交所两融明细": Dataset(
        "BJ",
        "daily",
        "-",
        "证券代码",
        "stock_margin_detail_bse",
        ("证券简称", "融资余额", "融券余额", "融资融券余额"),
    ),
    "北交所两融标的": Dataset(
        "BJ",
        "daily",
        "-",
        "证券代码",
        "stock_margin_underlying_info_bse",
        ("证券简称", "融资标的", "融券标的"),
    ),
    "深市互动问答": Dataset(
        "SZ",
        "stock",
        "提问时间",
        "问题编号",
        "stock_irm_cninfo",
        ("问题", "回答内容", "更新时间"),
    ),
    "沪市互动问答": Dataset(
        "SH",
        "stock",
        "问题时间",
        "问题",
        "stock_sns_sseinfo",
        ("问题", "回答", "回答时间"),
    ),
    "个股新闻": Dataset(
        "SH SZ BJ",
        "stock",
        "发布时间",
        "新闻链接",
        "stock_news_em",
        ("新闻标题", "文章来源", "新闻链接", "新闻内容"),
    ),
    "商誉减值专题": Dataset(
        "SH",
        "quarter",
        "-",
        "股票代码",
        "stock_sy_jz_em",
        ("股票简称", "商誉", "商誉减值", "公告日期"),
    ),
    "商誉减值预期专题": Dataset(
        "SH",
        "quarter",
        "-",
        "股票代码",
        "stock_sy_yq_em",
        ("业绩变动原因", "最新一期商誉", "公告日期"),
    ),
    "IPO审核进度": Dataset(
        "SH",
        "public",
        "上会日期",
        "企业名称",
        "stock_ipo_review_em",
        ("企业名称", "审核状态", "上市板块"),
    ),
    "沪市ETF份额": Dataset(
        "SH",
        "daily",
        "统计日期",
        "基金代码",
        "fund_etf_scale_sse",
        ("基金简称", "基金份额"),
    ),
    "深市ETF份额": Dataset(
        "SZ",
        "public",
        "-",
        "基金代码",
        "fund_etf_scale_szse",
        ("基金简称", "基金份额", "净值"),
    ),
    "基金股票组合": Dataset(
        "SH",
        "fund",
        "季度",
        "股票代码",
        "fund_portfolio_hold_em",
        ("股票名称", "持股数", "占净值比例", "持仓市值"),
    ),
    "基金行业配置": Dataset(
        "SH",
        "fund",
        "截止时间",
        "行业类别",
        "fund_portfolio_industry_allocation_em",
        ("行业类别", "市值", "占净值比例"),
    ),
    "转债正股比价": Dataset(
        "SH",
        "public",
        "-",
        "转债代码",
        "bond_cov_comparison",
        ("正股代码", "转债名称", "转股价值", "转股溢价率"),
    ),
    "转债价值序列": Dataset(
        "SH",
        "bond",
        "日期",
        "-",
        "bond_zh_cov_value_analysis",
        ("收盘价", "纯债价值", "转股价值", "转股溢价率"),
    ),
    "港股分钟": Dataset(
        "HK",
        "stock",
        "时间",
        "时间",
        "stock_hk_hist_min_em",
        ("开盘", "最高", "最低", "收盘", "成交量"),
    ),
    "港股人气榜": Dataset(
        "HK",
        "public",
        "-",
        "代码",
        "stock_hk_hot_rank_em",
        ("当前排名", "股票名称", "最新价"),
    ),
    "港股盈利预测": Dataset(
        "HK",
        "stock",
        "-",
        "*",
        "stock_hk_profit_forecast_et",
        ("纯利/亏损", "每股派息", "每股资产净值"),
    ),
    "社融": Dataset(
        "SH",
        "public",
        "月份",
        "-",
        "macro_china_shrzgm",
        ("社会融资规模增量", "其中-人民币贷款"),
    ),
    "M2同比": Dataset(
        "SH",
        "public",
        "日期",
        "-",
        "macro_china_m2_yearly",
        ("今值", "前值", "预测值"),
    ),
    "PPI同比": Dataset(
        "SH",
        "public",
        "日期",
        "-",
        "macro_china_ppi_yearly",
        ("今值", "前值", "预测值"),
    ),
    "出口同比": Dataset(
        "SH",
        "public",
        "日期",
        "-",
        "macro_china_exports_yoy",
        ("今值", "前值", "预测值"),
    ),
    "工业增加值同比": Dataset(
        "SH",
        "public",
        "日期",
        "-",
        "macro_china_industrial_production_yoy",
        ("今值", "前值", "预测值"),
    ),
    "非制造业PMI": Dataset(
        "SH",
        "public",
        "日期",
        "-",
        "macro_china_non_man_pmi",
        ("今值", "前值", "预测值"),
    ),
    "全市场资金流": Dataset(
        "SH",
        "public",
        "日期",
        "-",
        "stock_market_fund_flow",
        ("主力净流入-净额", "主力净流入-净占比", "大单净流入-净额"),
    ),
    "盘口快照": Dataset(
        "SH SZ", "stock", "-", "item", "stock_bid_ask_em", ("item", "value")
    ),
    "分时成交明细": Dataset(
        "SH SZ",
        "stock",
        "-",
        "*",
        "stock_intraday_em",
        ("时间", "成交价", "手数", "买卖盘性质"),
    ),
    "盘前分钟": Dataset(
        "SH SZ",
        "stock",
        "时间",
        "时间",
        "stock_zh_a_hist_pre_min_em",
        ("开盘", "最高", "最低", "收盘", "成交量"),
    ),
    "北向历史汇总": Dataset(
        "SH",
        "public",
        "日期",
        "-",
        "stock_hsgt_hist_em",
        ("当日成交净买额", "买入成交额", "卖出成交额"),
    ),
    "互联互通机构统计": Dataset(
        "SH",
        "public",
        "持股日期",
        "机构名称",
        "stock_hsgt_institution_statistics_em",
        ("机构名称", "持股只数", "持股市值"),
    ),
    "个股投票": Dataset(
        "SH SZ",
        "stock",
        "-",
        "周期",
        "stock_zh_vote_baidu",
        ("周期", "看涨", "看跌"),
    ),
    "指数PB": Dataset(
        "SH",
        "pb",
        "日期",
        "-",
        "stock_index_pb_lg",
        ("市净率", "等权市净率", "市净率中位数"),
    ),
    "机构参与度": Dataset(
        "SH SZ",
        "stock",
        "交易日",
        "-",
        "stock_comment_detail_zlkp_jgcyd_em",
        ("机构参与度",),
    ),
}

TABLES = {name: "public_" + item.function for name, item in DATASETS.items()}
DEFAULTS = {
    "ths_industry": ["半导体"],
    "ths_concept": ["绿色电力"],
    "index": ["000300", "000905", "000016"],
    "pb": ["沪深300"],
    "fund": ["000001"],
    "bond": ["113527"],
}
