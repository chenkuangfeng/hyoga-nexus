"""数据集的逻辑关系注册中心、字段类型映射与增量水位策略。"""

from __future__ import annotations

from datetime import date, timedelta

from .catalog import OWNER, SCHEMA
from .public_catalog import DATASETS, TABLES

# 数据集中文名 -> 逻辑表名（全部为静态白名单标识符）。
DATASET_TABLES: dict[str, str] = {
    **TABLES,
    "技术指标": "technical_daily",
    "筹码分布": "chip_daily",
    "热门题材榜": "theme_rank",
    "题材龙头": "theme_leader",
    # realtime（实时与盘中，独立高频组）
    "行情快照": "quote_snapshot",
    "热榜": "hot_rank",
    "市场汇总": "market_summary",
    "交易时段状态": "trading_session_status",
    "盘口档位": "order_book_level",
    "逐笔成交": "tick_trade",
    "集合竞价": "call_auction",
    # reference（基础与市场）
    "证券": "security_master",
    "日历": "trade_calendar",
    "交易状态": "security_status",
    "股本": "share_capital",
    "板块目录": "board_catalog",
    "历史成分": "board_member_history",
    "代码沿革": "symbol_change_history",
    "交易规则": "trading_rule",
    "交易费用": "trading_fee",
    "成分变更": "constituent_change",
    "互联互通资格": "connect_eligibility",
    # prices（日线与分钟）
    "日线": "daily_bar",
    "指数": "index_daily_bar",
    "复权因子": "adjust_factor",
    "分钟": "minute_bar",
    # flows（资金与榜单）
    "六类池": "limit_pool",
    "龙虎榜": "lhb_event",
    "席位": "lhb_seat",
    "资金分档": "capital_flow",
    "两融": "margin_trade",
    "南向汇总": "southbound_summary",
    "南向持股": "southbound_holding",
    "沽空": "hk_short_sale",
    "大宗交易": "block_trade",
    # reports（财务与估值）
    "估值": "valuation_daily",
    "指数估值": "index_valuation",
    "财报头": "financial_report_header",
    "财报原项": "financial_raw_item",
    "利润表": "income_statement",
    "资产负债表": "balance_sheet",
    "现金流量表": "cashflow_statement",
    "指标": "financial_indicator",
    "预告快报": "earnings_forecast",
    "分部经营": "segment_business",
    # events（股东与事件）
    "公司行动": "corporate_action",
    "事件索引": "announcement_event",
    "回购": "share_repurchase",
    "股东机构": "shareholder_top",
    "研报预测": "research_report",
    "调研": "research_survey",
    "文件": "document_index",
    "股东户数": "shareholder_count",
    "股份解禁": "share_unlock",
    "股份质押": "share_pledge",
    "股东增减持": "shareholder_change",
    "风险事件": "risk_event",
    # macro（宏观与汇率）
    "汇率": "fx_rate",
    "利率曲线": "interest_rate",
    "宏观发布": "macro_release",
}

if set(DATASET_TABLES) != set(OWNER) or len(set(DATASET_TABLES.values())) != len(OWNER):
    raise RuntimeError("dataset_tables_mismatch")

# 仅拉当日的数据集，保留粒度由 identity_components 决定。
DAILY_LATEST_DATASETS: frozenset[str] = frozenset(
    {
        *(n for n, s in DATASETS.items() if s.day == "-" and s.scope not in ("quarter", "daily")),
        "行情快照",
        "热榜",
        "热门题材榜",
        "题材龙头",
        "汇率",
        "市场汇总",
        "六类池",
        "交易时段状态",
        "盘口档位",
        "集合竞价",
    }
)

# 各数据集的增量更新策略：
# - daily_latest : 实时/当日快照，仅拉当日
# - watermark_3d : 高频时序（分钟/逐笔），按水位线回看 3 天增量
# - watermark_7d : 日频时序/榜单/公告，按水位线回看 7 天增量，回溯年数扩大时自动补齐前段
# - public_observed: 按 SDK 对象实收和可用参数裁剪窗口
# - period_upsert: 财报/股东/低频事件，保留一个年度修订及最近实收期
# - master_upsert: 主数据字典，全量变更 UPSERT
# - calendar_once: 交易日历，水位已覆盖截止日时直接跳过
INCREMENTAL_STRATEGY: dict[str, str] = {
    **dict.fromkeys(DATASETS, "public_observed"),
    **dict.fromkeys(
        ["日线", "复权因子", "交易状态", "估值", "资金分档", "成分变更", "指数", "龙虎榜", "席位", "两融", "南向汇总", "南向持股", "沽空", "大宗交易", "指数估值", "事件索引", "回购", "研报预测", "调研", "文件", "股份解禁", "股东增减持", "风险事件", "利率曲线"],
        "watermark_7d",
    ),
    "宏观发布": "period_upsert",
    "技术指标": "local_derived",
    "筹码分布": "local_derived",
    **dict.fromkeys(DAILY_LATEST_DATASETS, "daily_latest"),
    "分钟": "watermark_3d",
    "逐笔成交": "watermark_3d",
    "日历": "calendar_once",
    "证券": "master_upsert",
    "股本": "period_upsert",
    "板块目录": "master_upsert",
    "历史成分": "master_upsert",
    "代码沿革": "master_upsert",
    "交易规则": "master_upsert",
    "交易费用": "master_upsert",
    "互联互通资格": "master_upsert",
    "财报头": "period_upsert",
    "财报原项": "period_upsert",
    "利润表": "period_upsert",
    "资产负债表": "period_upsert",
    "现金流量表": "period_upsert",
    "指标": "period_upsert",
    "预告快报": "period_upsert",
    "分部经营": "period_upsert",
    "公司行动": "period_upsert",
    "股东机构": "period_upsert",
    "股东户数": "period_upsert",
    "股份质押": "period_upsert",
}

if set(INCREMENTAL_STRATEGY) != set(OWNER):
    raise RuntimeError("dataset_strategy_mismatch")

UNIT_TO_PG_TYPE: dict[str, str] = {
    "日期": "date",
    "带时区时间": "timestamptz",
    "布尔": "boolean",
    "整数": "bigint",
    "列表": "jsonb",
    "文本": "text",
    "元": "numeric",
    "元/股": "numeric",
    "十进制": "numeric",
    "小数比": "numeric",
    "点": "numeric",
    "股": "numeric",
}


def table_name(dataset: str) -> str:
    """返回数据集对应的逻辑表名（白名单校验）。"""
    return DATASET_TABLES[dataset]


def strategy_of(dataset: str) -> str:
    """返回数据集的增量同步策略。"""
    return INCREMENTAL_STRATEGY[dataset]


def table_columns(dataset: str) -> list[tuple[str, str]]:
    """返回数据集专属强类型业务列清单 [(列名, PostgreSQL类型), ...]。"""
    spec = SCHEMA[dataset]
    return [
        (field, UNIT_TO_PG_TYPE[unit])
        for field, (_, unit, _) in spec["fields"].items()
    ]


def identity_components(dataset: str, symbol: str, business_date: str, row: dict) -> list:
    """构造无 provider 的稳定业务主键分量；行情快照跨日按证券唯一。"""
    if dataset == "行情快照":
        return [symbol]
    if dataset == "热榜":
        return [row.get("list_id"), business_date, row.get("rank")]
    if dataset == "汇率":
        return [row.get("base"), row.get("quote"), business_date]
    if dataset == "交易时段状态":
        return [symbol, business_date]
    if dataset == "盘口档位":
        return [symbol, business_date, row.get("side"), row.get("level")]
    if dataset == "集合竞价":
        return [symbol, business_date, row.get("phase")]
    return [symbol, *(row.get(k) for k in SCHEMA[dataset]["keys"])]


def incremental_ranges(
    dataset: str,
    start: date,
    end: date,
    earliest: date | None,
    latest: date | None,
    *, last_observed: date | None = None,
) -> list[tuple[date, date]]:
    """根据增量策略与历史水位，计算本次实际需要拉取的日期区间列表。

    返回空列表表示水位已完整覆盖，无需重复请求外部接口。
    """
    strategy = strategy_of(dataset)
    if strategy == "daily_latest":
        return [(end, end)]
    if strategy == "calendar_once":
        if earliest is not None and latest is not None and earliest <= start and latest >= end:
            return []
        return [(start, end)]
    if strategy in ("master_upsert", "public_observed"):
        return [(start, end)]

    lookback = 3 if strategy == "watermark_3d" else 7
    if strategy == "period_upsert":
        lookback = 366
    if earliest is None or latest is None or latest < start or earliest > end:
        return [(start, end)]

    ranges: list[tuple[date, date]] = []
    if start < earliest:
        # 日线历史段独立验收，已有边界行不能证明向前扩档取到了数据。
        if dataset == "日线":
            ranges.append((start, min(end, earliest - timedelta(days=1))))
        else:
            ranges.append((start, earliest))
    tail_start = max(start, latest - timedelta(days=lookback))
    if strategy == "period_upsert" and last_observed:
        # 稀疏股本或停更财报的最近一期可能早于回看窗口，保留该期作为校验边界。
        tail_start = max(start, min(tail_start, last_observed))
    if dataset == "日线":
        tail_start = max(tail_start, earliest)
    if tail_start <= end:
        if ranges and ranges[-1][1] >= tail_start:
            ranges[-1] = (ranges[-1][0], end)
        else:
            ranges.append((tail_start, end))
    return ranges


def create_table_ddl(dataset: str) -> str:
    """为除 daily_bar 外的独立业务表生成标准 DDL（无版本号，业务主键不含 provider）。"""
    tbl = table_name(dataset)
    cols_sql = ",\n      ".join(f'"{col}" {pg_type}' for col, pg_type in table_columns(dataset))
    return f"""
    CREATE TABLE IF NOT EXISTS "{tbl}" (
      id bigserial PRIMARY KEY,
      market text NOT NULL,
      symbol text NOT NULL DEFAULT '',
      business_date date NOT NULL,
      provider text NOT NULL,
      identity_key text NOT NULL,
      job_id bigint NOT NULL REFERENCES job(id),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      {cols_sql},
      extra jsonb NOT NULL DEFAULT '{{}}'::jsonb,
      UNIQUE (market, identity_key)
    );
    CREATE INDEX IF NOT EXISTS "{tbl}_date_sym_idx"
      ON "{tbl}" (market, business_date DESC, symbol);
    CREATE INDEX IF NOT EXISTS "{tbl}_sym_date_idx"
      ON "{tbl}" (symbol, business_date DESC) WHERE symbol <> '';
    """
