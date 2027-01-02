"""数据集的逻辑关系注册中心、字段类型映射与增量水位策略。"""

from __future__ import annotations

from datetime import date

from .catalog import PRIMARY_PLAN, SCHEMA
from .cursors import POLICY
from .public_catalog import DATASETS, TABLES

# 数据集中文名 -> 逻辑表名（全部为静态白名单标识符）。
DATASET_TABLES: dict[str, str] = {
    **TABLES,
    "技术指标": "technical_daily",
    "筹码分布": "chip_daily",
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

if set(DATASET_TABLES) != set(PRIMARY_PLAN) or len(set(DATASET_TABLES.values())) != len(PRIMARY_PLAN):
    raise RuntimeError("dataset_tables_mismatch")

# 仅拉当日的数据集，保留粒度由 identity_components 决定。
DAILY_LATEST_DATASETS: frozenset[str] = frozenset(
    {
        *(n for n, s in DATASETS.items() if s.day == "-" and s.scope not in ("quarter", "daily")),
        "行情快照",
        "热榜",
        "汇率",
        "市场汇总",
        "六类池",
        "交易时段状态",
        "盘口档位",
        "集合竞价",
    }
)

# 调度、查询界面和适配器共用同一策略注册表。
INCREMENTAL_STRATEGY = POLICY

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
    *, revision: int = 0,
) -> list[tuple[date, date]]:
    """普通采集仅扩展首尾。非区间接口的刷新资格由请求前的对象检查决定。"""
    from .modes import windows

    strategy = strategy_of(dataset)
    if dataset in DAILY_LATEST_DATASETS:
        return [(end, end)]
    if dataset in DATASETS or strategy in ("master", "whole", "cycle", "live", "derived"):
        return [(start, end)]
    return windows("history", start, end, earliest, latest, max(revision, int(strategy == "intraday")))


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
