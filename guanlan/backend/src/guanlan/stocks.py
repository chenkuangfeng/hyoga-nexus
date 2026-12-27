"""股票信息只读本地名录、最新成员和快照，不触发采集或打开历史行情文件。"""

from collections import defaultdict
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field
from pypinyin import Style, lazy_pinyin

from .screening.engine import board_members
from .watchlist import list_groups


class StockQuery(BaseModel, extra="forbid"):
    """同类条件取并集，跨分类取交集，所有排序在分页之前完成。"""

    keyword: str = Field("", max_length=64)
    markets: list[Literal["SH", "SZ", "BJ"]] = Field(default_factory=list, max_length=3)
    boards: list[str] = Field(default_factory=list, max_length=4)
    industries: list[str] = Field(default_factory=list, max_length=100)
    concepts: list[str] = Field(default_factory=list, max_length=100)
    indices: list[str] = Field(default_factory=list, max_length=100)
    watched: bool = False
    exclude_st: bool = False
    exclude_suspended: bool = False
    page: int = Field(1, ge=1, le=100000)
    size: Literal[20, 50, 100] = 50
    sort: Literal[
        "symbol",
        "name",
        "list_date",
        "last",
        "change_pct",
        "change",
        "cum_volume",
        "cum_amount",
        "turnover",
        "amplitude",
        "market_cap",
        "float_cap",
        "pe_ttm",
        "pb",
        "quote_at",
        "open",
        "high",
        "low",
        "prev_close",
    ] = "symbol"
    descending: bool = False


@lru_cache(maxsize=16000)
def _spelling(name: str) -> tuple[str, str]:
    """仅对拉丁字母检索生成简称和全拼，按正式名称缓存。"""
    words = lazy_pinyin(name, style=Style.NORMAL)
    return "".join(w[0] for w in words if w).lower(), "".join(words).lower()


def _board(symbol: str) -> str:
    if symbol.startswith("BJ."):
        return "北交所"
    if symbol.startswith("SH.688"):
        return "科创板"
    if symbol.startswith("SZ.30"):
        return "创业板"
    return "主板"


def search(db, query: StockQuery) -> dict:
    """按当前上市 A 股返回单页。缺报价仍保留名录行，缺失值双向排序均置底。"""
    categories = {
        "行业成员": "industries",
        "概念成员": "concepts",
        "指数成分权重": "indices",
    }
    options = {field: [] for field in categories.values()}
    memberships = defaultdict(lambda: defaultdict(list))
    for label, symbols in sorted(board_members(db).items()):
        kind, _, name = label.partition(" · ")
        field = categories[kind]
        options[field].append(name)
        for symbol in symbols:
            memberships[symbol][field].append(name)

    keyword = query.keyword.strip().lower()
    matches = []
    for row in db.execute("""
        SELECT a.symbol,a.market,a.name,a.list_date,w.symbol IS NOT NULL AS watched,
          q.quote_at,q.last,q.prev_close,q.open,q.high,q.low,q.change,q.change_pct,
          q.cum_volume,q.cum_amount,q.amplitude,q.turnover,q.pe_ttm,q.pb,q.status,
          CASE WHEN q.extra->>'market_cap' ~ '^[0-9]+([.][0-9]+)?$' THEN (q.extra->>'market_cap')::numeric END AS market_cap,
          CASE WHEN q.extra->>'float_cap' ~ '^[0-9]+([.][0-9]+)?$' THEN (q.extra->>'float_cap')::numeric END AS float_cap
        FROM a_share a LEFT JOIN quote_snapshot q ON q.market=a.market AND q.symbol=a.symbol
        LEFT JOIN watchlist_item w ON w.symbol=a.symbol ORDER BY a.symbol
    """):
        symbol = row["symbol"]
        name = row["name"] or ""
        board = _board(symbol)
        if (
            query.markets
            and row["market"] not in query.markets
            or query.boards
            and board not in query.boards
        ):
            continue
        if (
            query.watched
            and not row["watched"]
            or query.exclude_suspended
            and row["status"] == "S"
        ):
            continue
        if query.exclude_st and name.upper().startswith(("ST", "*ST", "SST", "S*ST")):
            continue
        if (
            keyword
            and keyword not in symbol.lower()
            and keyword not in name.lower()
            and not (
                keyword.isascii()
                and keyword.isalpha()
                and any(keyword in v for v in _spelling(name))
            )
        ):
            continue
        links = memberships[symbol]
        if any(
            getattr(query, f) and not set(getattr(query, f)).intersection(links[f])
            for f in options
        ):
            continue
        row.update(board=board, **{f: links[f] for f in options})
        matches.append(row)
    key = query.sort
    present = [r for r in matches if r[key] is not None]
    present.sort(key=lambda r: r[key], reverse=query.descending)
    present.extend(r for r in matches if r[key] is None)
    start = (query.page - 1) * query.size
    return {
        "rows": present[start : start + query.size],
        "total": len(matches),
        "quoted": sum(r["quote_at"] is not None for r in matches),
        "options": options,
        "groups": list_groups(db),
    }
