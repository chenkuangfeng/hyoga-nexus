"""我的分析 · 自选股、自定义分组与基于已采集数据的个股综合总览服务。"""

from __future__ import annotations

import re
from typing import Annotated

from psycopg import Connection
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field, StringConstraints

from .collection.catalog import FEEDS, OWNER
from .service import audit, daily_symbols

SYMBOL_PATTERN = r"^((SH|SZ|BJ)\.[0-9]{6}|HK\.[0-9]{5})$"
_SYMBOL_RE = re.compile(SYMBOL_PATTERN)

SymbolStr = Annotated[str, Field(pattern=SYMBOL_PATTERN)]

# 个股总览展示的在线数据集覆盖清单（按分析维度排序）。
OVERVIEW_DATASETS: tuple[str, ...] = (
    "日线",
    "行情快照",
    "估值",
    "指标",
    "预告快报",
    "资金分档",
    "龙虎榜",
    "席位",
    "两融",
    "南向持股",
    "大宗交易",
    "利润表",
    "资产负债表",
    "现金流量表",
    "分部经营",
    "财报头",
    "股本",
    "股东机构",
    "股东户数",
    "研报预测",
    "事件索引",
    "调研",
    "回购",
    "股份解禁",
    "股份质押",
    "股东增减持",
    "风险事件",
    "公司行动",
    "复权因子",
    "分钟",
)


class WatchlistAddRequest(BaseModel, extra="forbid"):
    """批量添加自选股，并可选同时加入若干自定义分组。"""

    symbols: list[SymbolStr] = Field(min_length=1, max_length=500)
    group_ids: list[int] = Field(default_factory=list, max_length=50)
    note: str = Field(default="", max_length=256)


class WatchlistItemUpdateRequest(BaseModel, extra="forbid"):
    """更新单只自选股的分组归属、备注或自定义显示名。"""

    group_ids: list[int] | None = Field(default=None, max_length=50)
    note: str | None = Field(default=None, max_length=256)
    name: str | None = Field(default=None, max_length=64)


class WatchlistGroupRequest(BaseModel, extra="forbid"):
    """新建或重命名自定义分组。"""

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)
    ]


class DuplicateGroupError(ValueError):
    """自定义分组重名时抛出。"""


def is_valid_symbol(symbol: str) -> bool:
    return bool(_SYMBOL_RE.fullmatch(symbol))


def list_symbols(db: Connection) -> list[str]:
    """返回「我的自选」中全部证券代码（按代码排序），供计划采集自动联动。"""
    rows = db.execute("SELECT symbol FROM watchlist_item ORDER BY symbol").fetchall()
    return [r["symbol"] for r in rows]


def list_markets(db: Connection) -> list[str]:
    """返回「我的自选」当前覆盖的市场列表。"""
    rows = db.execute(
        "SELECT DISTINCT market FROM watchlist_item ORDER BY market"
    ).fetchall()
    return [r["market"] for r in rows]


def list_groups(db: Connection) -> list[dict]:
    """返回全部自定义分组及各自包含的自选股数量。"""
    return db.execute(
        """SELECT g.id, g.name, g.sort_order, g.created_at,
                  count(m.symbol)::integer AS count
           FROM watchlist_group g
           LEFT JOIN watchlist_item_group m ON m.group_id = g.id
           GROUP BY g.id
           ORDER BY g.sort_order ASC, g.id ASC"""
    ).fetchall()


def _latest_collected_names(db: Connection, symbols: list[str]) -> dict[str, str]:
    """从已入库的证券名录或行情快照中补全证券名称。"""
    if not symbols:
        return {}
    rows = db.execute(
        """SELECT DISTINCT ON (symbol) symbol,
                  COALESCE(NULLIF(body->>'name', ''), NULLIF(body->>'short_name', '')) AS name
           FROM collected
           WHERE symbol = ANY(%s)
             AND dataset IN ('证券', '行情快照')
             AND COALESCE(NULLIF(body->>'name', ''), NULLIF(body->>'short_name', '')) IS NOT NULL
           ORDER BY symbol, business_date DESC, revision DESC, id DESC""",
        (symbols,),
    ).fetchall()
    return {r["symbol"]: r["name"] for r in rows if r["name"]}


def _collected_dataset_counts(
    db: Connection, symbols: list[str]
) -> dict[str, dict[str, int]]:
    """统计每只自选股在 collected 表各数据集下的最新记录条数。"""
    if not symbols:
        return {}
    rows = db.execute(
        """WITH latest AS (
             SELECT DISTINCT ON (dataset, market, provider, identity_key)
                    symbol, dataset
             FROM collected
             WHERE symbol = ANY(%s)
             ORDER BY dataset, market, provider, identity_key, revision DESC
           )
           SELECT symbol, dataset, count(*)::integer AS n
           FROM latest
           GROUP BY symbol, dataset""",
        (symbols,),
    ).fetchall()
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        counts.setdefault(row["symbol"], {})[row["dataset"]] = row["n"]
    return counts


def _latest_snapshots_and_valuations(
    db: Connection, symbols: list[str]
) -> tuple[dict[str, dict], dict[str, dict]]:
    """读取每只自选股最新一条行情快照与估值指标（用于自选列表展示）。"""
    if not symbols:
        return {}, {}
    rows = db.execute(
        """SELECT DISTINCT ON (symbol, dataset)
                  symbol, dataset, business_date, provider, body
           FROM collected
           WHERE symbol = ANY(%s) AND dataset IN ('行情快照', '估值')
           ORDER BY symbol, dataset, business_date DESC, revision DESC, id DESC""",
        (symbols,),
    ).fetchall()
    snapshots: dict[str, dict] = {}
    valuations: dict[str, dict] = {}
    for row in rows:
        if row["dataset"] == "行情快照":
            snapshots[row["symbol"]] = row
        elif row["dataset"] == "估值":
            valuations[row["symbol"]] = row
    return snapshots, valuations


def list_watchlist(db: Connection) -> dict:
    """返回完整自选视图：自定义分组列表 + 含最新行情与数据覆盖摘要的自选股列表。"""
    groups = list_groups(db)
    raw_items = db.execute(
        """SELECT w.symbol, w.market, w.name, w.note, w.added_at,
                  ds.name AS daily_name, ds.checked_at,
                  stats.first_day, stats.bars,
                  b1.day AS latest_day, b1.closing AS latest_close,
                  b1.currency, b1.provider,
                  b2.closing AS prev_close,
                  COALESCE(
                    (SELECT array_agg(m.group_id ORDER BY m.group_id)
                     FROM watchlist_item_group m WHERE m.symbol = w.symbol),
                    ARRAY[]::bigint[]
                  ) AS group_ids
           FROM watchlist_item w
           LEFT JOIN daily_source ds ON ds.symbol = w.symbol
           LEFT JOIN LATERAL (
             SELECT min(day) AS first_day, count(DISTINCT day)::integer AS bars
             FROM daily_bar WHERE symbol = w.symbol
           ) stats ON true
           LEFT JOIN LATERAL (
             SELECT day, closing, currency, provider
             FROM current_bar WHERE symbol = w.symbol
             ORDER BY day DESC LIMIT 1
           ) b1 ON true
           LEFT JOIN LATERAL (
             SELECT closing
             FROM current_bar WHERE symbol = w.symbol
             ORDER BY day DESC LIMIT 1 OFFSET 1
           ) b2 ON true
           ORDER BY w.added_at DESC, w.symbol ASC"""
    ).fetchall()

    symbols = [r["symbol"] for r in raw_items]
    fallback_names = _latest_collected_names(db, symbols)
    ds_counts = _collected_dataset_counts(db, symbols)
    snapshots, valuations = _latest_snapshots_and_valuations(db, symbols)
    collected_daily: dict[str, dict] = {}
    if symbols:
        cd_rows = db.execute(
            """SELECT DISTINCT ON (symbol)
                      symbol, business_date, provider, body
               FROM collected
               WHERE symbol = ANY(%s) AND dataset = '日线'
               ORDER BY symbol, business_date DESC, revision DESC, id DESC""",
            (symbols,),
        ).fetchall()
        collected_daily = {r["symbol"]: r for r in cd_rows}

    items: list[dict] = []
    for row in raw_items:
        sym = row["symbol"]
        resolved_name = (
            row["name"] or row["daily_name"] or fallback_names.get(sym) or ""
        )
        latest_day = row["latest_day"]
        latest_close = (
            float(row["latest_close"]) if row["latest_close"] is not None else None
        )
        prev_close = float(row["prev_close"]) if row["prev_close"] is not None else None
        change_pct: float | None = None
        provider = row["provider"]
        if latest_close is not None and prev_close and prev_close > 0:
            change_pct = round((latest_close - prev_close) / prev_close * 100, 2)

        cd = collected_daily.get(sym)
        if cd:
            cb = cd["body"] or {}
            if latest_close is None or (
                latest_day is not None and cd["business_date"] > latest_day
            ):
                latest_day = cd["business_date"]
                latest_close = _num(cb.get("close"))
                provider = cd["provider"]
            if change_pct is None and cb.get("change_pct") is not None:
                v = _num(cb.get("change_pct"))
                if v is not None:
                    change_pct = round(v * 100, 2)

        snap = snapshots.get(sym)
        if latest_close is None and snap and snap["body"].get("last") is not None:
            try:
                latest_close = float(snap["body"]["last"])
            except (TypeError, ValueError):
                pass
        if change_pct is None and snap and snap["body"].get("pct_chg") is not None:
            try:
                change_pct = round(float(snap["body"]["pct_chg"]) * 100, 2)
            except (TypeError, ValueError):
                pass

        counts = dict(ds_counts.get(sym, {}))
        bars = max(row["bars"] or 0, counts.get("日线", 0))
        if bars > 0:
            counts["日线"] = bars

        val = valuations.get(sym)
        val_body = val["body"] if val else {}

        items.append(
            {
                "symbol": sym,
                "market": row["market"],
                "name": resolved_name,
                "note": row["note"],
                "added_at": row["added_at"],
                "group_ids": list(row["group_ids"] or []),
                "latest_day": latest_day,
                "first_day": row["first_day"],
                "bars": bars,
                "latest_close": latest_close,
                "prev_close": prev_close,
                "change_pct": change_pct,
                "currency": row["currency"]
                or ("HKD" if row["market"] == "HK" else "CNY"),
                "provider": provider,
                "checked_at": row["checked_at"],
                "pe_ttm": val_body.get("pe_ttm"),
                "pb": val_body.get("pb"),
                "datasets": counts,
            }
        )

    return {
        "groups": groups,
        "items": items,
        "markets": sorted({i["market"] for i in items}),
    }


def _valid_group_ids(db: Connection, group_ids: list[int]) -> list[int]:
    if not group_ids:
        return []
    unique = list(dict.fromkeys(group_ids))
    rows = db.execute(
        "SELECT id FROM watchlist_group WHERE id = ANY(%s)", (unique,)
    ).fetchall()
    existing = {r["id"] for r in rows}
    return [gid for gid in unique if gid in existing]


def add_items(db: Connection, data: WatchlistAddRequest) -> dict:
    """批量添加或更新自选股，并绑定指定的自定义分组。"""
    symbols = list(dict.fromkeys(s.strip().upper() for s in data.symbols))
    valid_groups = _valid_group_ids(db, data.group_ids)
    known_names = _latest_collected_names(db, symbols)
    daily_names = {
        r["symbol"]: r["name"]
        for r in db.execute(
            "SELECT symbol, name FROM daily_source WHERE symbol = ANY(%s)", (symbols,)
        ).fetchall()
        if r["name"]
    }
    note = data.note.strip()
    added = 0
    for sym in symbols:
        market = sym.split(".")[0]
        name = daily_names.get(sym) or known_names.get(sym) or ""
        res = db.execute(
            """INSERT INTO watchlist_item(symbol, market, name, note)
               VALUES(%s, %s, %s, %s)
               ON CONFLICT (symbol) DO UPDATE
               SET note = CASE WHEN %s <> '' THEN %s ELSE watchlist_item.note END,
                   name = CASE WHEN watchlist_item.name = '' AND %s <> '' THEN %s ELSE watchlist_item.name END
               RETURNING (xmax = 0) AS inserted""",
            (sym, market, name, note, note, note, name, name),
        ).fetchone()
        if res and res["inserted"]:
            added += 1
        for gid in valid_groups:
            db.execute(
                """INSERT INTO watchlist_item_group(symbol, group_id)
                   VALUES(%s, %s) ON CONFLICT DO NOTHING""",
                (sym, gid),
            )
    audit(db, "watchlist_added")
    return {"added": added, "total": len(symbols)}


def update_item(
    db: Connection, symbol: str, data: WatchlistItemUpdateRequest
) -> dict | None:
    """更新单只自选股的分组、备注或名称。"""
    sym = symbol.strip().upper()
    row = db.execute(
        "SELECT symbol, name, note FROM watchlist_item WHERE symbol=%s FOR UPDATE",
        (sym,),
    ).fetchone()
    if not row:
        return None
    next_name = row["name"] if data.name is None else data.name.strip()
    next_note = row["note"] if data.note is None else data.note.strip()
    db.execute(
        "UPDATE watchlist_item SET name=%s, note=%s WHERE symbol=%s",
        (next_name, next_note, sym),
    )
    if data.group_ids is not None:
        valid_groups = _valid_group_ids(db, data.group_ids)
        db.execute("DELETE FROM watchlist_item_group WHERE symbol=%s", (sym,))
        for gid in valid_groups:
            db.execute(
                """INSERT INTO watchlist_item_group(symbol, group_id)
                   VALUES(%s, %s) ON CONFLICT DO NOTHING""",
                (sym, gid),
            )
    audit(db, "watchlist_updated")
    return {"ok": True, "symbol": sym}


def remove_item(db: Connection, symbol: str) -> bool:
    """将证券移出自选（级联清理分组关系，不删除已入库历史数据）。"""
    sym = symbol.strip().upper()
    deleted = db.execute(
        "DELETE FROM watchlist_item WHERE symbol=%s", (sym,)
    ).rowcount
    if deleted:
        audit(db, "watchlist_removed")
        return True
    return False


def create_group(db: Connection, name: str) -> dict:
    """新建自定义分组。"""
    cleaned = name.strip()
    try:
        row = db.execute(
            """INSERT INTO watchlist_group(name, sort_order)
               VALUES(%s, COALESCE((SELECT max(sort_order) + 1 FROM watchlist_group), 0))
               RETURNING id, name, sort_order, created_at""",
            (cleaned,),
        ).fetchone()
    except UniqueViolation as exc:
        raise DuplicateGroupError("duplicate_group") from exc
    audit(db, "watchlist_group_created")
    return {**row, "count": 0}


def rename_group(db: Connection, group_id: int, name: str) -> dict | None:
    """重命名自定义分组。"""
    cleaned = name.strip()
    try:
        row = db.execute(
            """UPDATE watchlist_group SET name=%s WHERE id=%s
               RETURNING id, name, sort_order, created_at""",
            (cleaned, group_id),
        ).fetchone()
    except UniqueViolation as exc:
        raise DuplicateGroupError("duplicate_group") from exc
    if not row:
        return None
    count = db.execute(
        "SELECT count(*)::integer AS n FROM watchlist_item_group WHERE group_id=%s",
        (group_id,),
    ).fetchone()["n"]
    audit(db, "watchlist_group_updated")
    return {**row, "count": count}


def delete_group(db: Connection, group_id: int) -> bool:
    """删除自定义分组（保留分组下的自选股，仅解除分组关联）。"""
    deleted = db.execute(
        "DELETE FROM watchlist_group WHERE id=%s", (group_id,)
    ).rowcount
    if deleted:
        audit(db, "watchlist_group_deleted")
        return True
    return False


def search_securities(db: Connection, query_text: str, limit: int = 20) -> list[dict]:
    """仅检索本地已入库的证券名录与日线元数据，辅助添加自选股，不发起外部请求。"""
    q = query_text.strip()
    capped = max(1, min(limit, 50))
    pattern = f"%{q}%"
    rows = db.execute(
        """WITH directory AS (
             SELECT DISTINCT ON (symbol)
                    symbol,
                    market,
                    COALESCE(NULLIF(body->>'name', ''), '') AS name
             FROM collected
             WHERE dataset = '证券' AND symbol <> ''
             ORDER BY symbol, business_date DESC, revision DESC, id DESC
           ),
           merged AS (
             SELECT symbol, market, name FROM directory
             UNION
             SELECT symbol, split_part(symbol, '.', 1) AS market, COALESCE(name, '') AS name
             FROM daily_source
             WHERE symbol NOT IN (SELECT symbol FROM directory)
           )
           SELECT m.symbol, m.market, m.name,
                  EXISTS(SELECT 1 FROM watchlist_item w WHERE w.symbol = m.symbol) AS in_watchlist
           FROM merged m
           WHERE (%s = '' OR m.symbol ILIKE %s OR m.name ILIKE %s)
           ORDER BY in_watchlist ASC, m.symbol ASC
           LIMIT %s""",
        (q, pattern, pattern, capped),
    ).fetchall()
    return rows


def _latest_dataset_rows(
    db: Connection, symbol: str, dataset: str, limit: int = 15
) -> list[dict]:
    """按最新修订读取单只证券在指定数据集下的最新若干条记录。"""
    return db.execute(
        """WITH latest AS (
             SELECT DISTINCT ON (market, provider, identity_key)
                    id, market, symbol, provider, business_date, fetched_at, revision, job_id, body
             FROM collected
             WHERE symbol = %s AND dataset = %s
             ORDER BY market, provider, identity_key, revision DESC
           )
           SELECT id, market, symbol, provider, business_date, fetched_at, revision, job_id, body
           FROM latest
           ORDER BY business_date DESC, id DESC
           LIMIT %s""",
        (symbol, dataset, limit),
    ).fetchall()


def _num(val):
    if val in (None, "", "-", "--"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def merged_daily_bars(db: Connection, symbol: str, limit: int = 90) -> list[dict]:
    """合并 daily_bar（腾讯专用表）与 collected（东财/BaoStock 日线）的最近日线记录。

    同一交易日如存在多源记录，优先采用字段更完整者并用另一源补齐空缺列，保留真实来源。
    """
    market = symbol.split(".")[0]
    default_currency = "HKD" if market == "HK" else "CNY"
    direct_rows = db.execute(
        """SELECT day, opening, high, low, closing,
                  previous_close, raw_volume, volume_unit, volume, amount,
                  turnover, change, change_pct, amplitude,
                  fetched_at, provider, currency, adjust
           FROM current_bar WHERE symbol=%s ORDER BY day DESC LIMIT %s""",
        (symbol, limit),
    ).fetchall()
    collected_rows = db.execute(
        """WITH latest AS (
             SELECT DISTINCT ON (provider, business_date)
                    business_date AS day, provider, fetched_at, body
             FROM collected
             WHERE symbol=%s AND dataset='日线'
             ORDER BY provider, business_date DESC, revision DESC, id DESC
           )
           SELECT day, provider, fetched_at, body
           FROM latest
           ORDER BY day DESC LIMIT %s""",
        (symbol, limit * 2),
    ).fetchall()

    extra_keys = (
        "previous_close",
        "raw_volume",
        "volume_unit",
        "volume",
        "amount",
        "turnover",
        "change",
        "change_pct",
        "amplitude",
    )

    by_day: dict = {}
    for r in direct_rows:
        rec = {
            "day": r["day"],
            "opening": _num(r["opening"]),
            "high": _num(r["high"]),
            "low": _num(r["low"]),
            "closing": _num(r["closing"]),
            "previous_close": _num(r["previous_close"]),
            "raw_volume": _num(r["raw_volume"]),
            "volume_unit": r["volume_unit"],
            "volume": _num(r["volume"]),
            "amount": _num(r["amount"]),
            "turnover": _num(r["turnover"]),
            "change": _num(r["change"]),
            "change_pct": _num(r["change_pct"]),
            "amplitude": _num(r["amplitude"]),
            "fetched_at": r["fetched_at"],
            "provider": r["provider"],
            "currency": r["currency"] or default_currency,
            "adjust": r["adjust"] or "none",
        }
        by_day[r["day"]] = rec

    for r in collected_rows:
        b = r["body"] or {}
        cand = {
            "day": r["day"],
            "opening": _num(b.get("open")),
            "high": _num(b.get("high")),
            "low": _num(b.get("low")),
            "closing": _num(b.get("close")),
            "previous_close": _num(b.get("previous_close")),
            "raw_volume": _num(b.get("raw_volume")),
            "volume_unit": b.get("volume_unit"),
            "volume": _num(b.get("volume")),
            "amount": _num(b.get("amount")),
            "turnover": _num(b.get("turnover")),
            "change": _num(b.get("change")),
            "change_pct": _num(b.get("change_pct")),
            "amplitude": _num(b.get("amplitude")),
            "fetched_at": r["fetched_at"],
            "provider": r["provider"],
            "currency": b.get("currency") or default_currency,
            "adjust": b.get("adjust") or "none",
        }
        if cand["closing"] is None:
            continue
        existing = by_day.get(r["day"])
        if not existing:
            by_day[r["day"]] = cand
        else:
            cand_score = sum(cand[k] is not None for k in extra_keys)
            cur_score = sum(existing[k] is not None for k in extra_keys)
            primary, secondary = (
                (cand, existing) if cand_score > cur_score else (existing, cand)
            )
            for k in extra_keys:
                if primary[k] is None and secondary[k] is not None:
                    primary[k] = secondary[k]
            by_day[r["day"]] = primary

    ordered = sorted(by_day.values(), key=lambda x: x["day"], reverse=True)
    return ordered[:limit]


def stock_overview(db: Connection, symbol: str) -> dict | None:
    """汇总单只股票的全部已抓取本地数据，供「我的分析」个股总览页展示。"""
    sym = symbol.strip().upper()
    if not is_valid_symbol(sym):
        return None

    item_row = db.execute(
        """SELECT symbol, market, name, note, added_at
           FROM watchlist_item WHERE symbol=%s""",
        (sym,),
    ).fetchone()
    authorized_symbols = set(daily_symbols(db))
    if not item_row and sym not in authorized_symbols:
        return None

    groups: list[dict] = []
    if item_row:
        groups = db.execute(
            """SELECT g.id, g.name
               FROM watchlist_group g
               JOIN watchlist_item_group m ON m.group_id = g.id
               WHERE m.symbol = %s
               ORDER BY g.sort_order ASC, g.id ASC""",
            (sym,),
        ).fetchall()

    daily_source_row = db.execute(
        "SELECT name, checked_at, requested_from FROM daily_source WHERE symbol=%s",
        (sym,),
    ).fetchone()
    bars = merged_daily_bars(db, sym, limit=90)
    bar_stats = db.execute(
        """WITH all_days AS (
             SELECT day FROM daily_bar WHERE symbol=%s
             UNION
             SELECT business_date AS day FROM collected WHERE symbol=%s AND dataset='日线'
           )
           SELECT min(day) AS first_day, max(day) AS latest_day,
                  count(*)::integer AS total_bars
           FROM all_days""",
        (sym, sym),
    ).fetchone()

    fallback_name = _latest_collected_names(db, [sym]).get(sym, "")
    resolved_name = (
        (item_row["name"] if item_row else "")
        or (daily_source_row["name"] if daily_source_row else "")
        or fallback_name
    )

    latest_close = float(bars[0]["closing"]) if bars else None
    prev_close = float(bars[1]["closing"]) if len(bars) >= 2 else None
    change_pct = (
        round((latest_close - prev_close) / prev_close * 100, 2)
        if latest_close is not None and prev_close and prev_close > 0
        else None
    )
    high_90 = max((float(b["high"]) for b in bars), default=None)
    low_90 = min((float(b["low"]) for b in bars), default=None)
    providers = list(dict.fromkeys(b["provider"] for b in bars))

    snapshot_rows = _latest_dataset_rows(db, sym, "行情快照", limit=1)
    valuation_rows = _latest_dataset_rows(db, sym, "估值", limit=5)

    flows = {
        "资金分档": _latest_dataset_rows(db, sym, "资金分档", limit=15),
        "龙虎榜": _latest_dataset_rows(db, sym, "龙虎榜", limit=15),
        "席位": _latest_dataset_rows(db, sym, "席位", limit=20),
        "两融": _latest_dataset_rows(db, sym, "两融", limit=15),
        "南向持股": _latest_dataset_rows(db, sym, "南向持股", limit=15),
        "大宗交易": _latest_dataset_rows(db, sym, "大宗交易", limit=15),
    }
    reports = {
        "指标": _latest_dataset_rows(db, sym, "指标", limit=8),
        "预告快报": _latest_dataset_rows(db, sym, "预告快报", limit=8),
        "利润表": _latest_dataset_rows(db, sym, "利润表", limit=8),
        "资产负债表": _latest_dataset_rows(db, sym, "资产负债表", limit=8),
        "现金流量表": _latest_dataset_rows(db, sym, "现金流量表", limit=8),
        "分部经营": _latest_dataset_rows(db, sym, "分部经营", limit=10),
        "财报头": _latest_dataset_rows(db, sym, "财报头", limit=8),
    }
    events = {
        "研报预测": _latest_dataset_rows(db, sym, "研报预测", limit=12),
        "股东机构": _latest_dataset_rows(db, sym, "股东机构", limit=15),
        "股东户数": _latest_dataset_rows(db, sym, "股东户数", limit=10),
        "事件索引": _latest_dataset_rows(db, sym, "事件索引", limit=15),
        "调研": _latest_dataset_rows(db, sym, "调研", limit=10),
        "回购": _latest_dataset_rows(db, sym, "回购", limit=10),
        "股份解禁": _latest_dataset_rows(db, sym, "股份解禁", limit=10),
        "股份质押": _latest_dataset_rows(db, sym, "股份质押", limit=10),
        "股东增减持": _latest_dataset_rows(db, sym, "股东增减持", limit=10),
        "风险事件": _latest_dataset_rows(db, sym, "风险事件", limit=10),
        "股本": _latest_dataset_rows(db, sym, "股本", limit=10),
        "公司行动": _latest_dataset_rows(db, sym, "公司行动", limit=10),
    }

    # 统计每个数据集的真实覆盖
    cov_rows = db.execute(
        """WITH latest AS (
             SELECT DISTINCT ON (dataset, market, provider, identity_key)
                    dataset, business_date, provider
             FROM collected
             WHERE symbol = %s
             ORDER BY dataset, market, provider, identity_key, revision DESC
           )
           SELECT dataset, count(*)::integer AS count,
                  max(business_date) AS latest_date,
                  (array_agg(provider ORDER BY business_date DESC))[1] AS provider
           FROM latest
           GROUP BY dataset""",
        (sym,),
    ).fetchall()
    cov_map = {r["dataset"]: r for r in cov_rows}
    market = sym.split(".")[0]
    online_datasets = {
        ds for dmap in FEEDS.values() for ds, mkts in dmap.items() if market in mkts.split()
    }
    coverage = []
    for ds in OVERVIEW_DATASETS:
        if ds not in online_datasets and ds not in cov_map and ds != "日线":
            continue
        if ds == "日线" and (bar_stats["total_bars"] or 0) > 0:
            coverage.append(
                {
                    "dataset": "日线",
                    "group_code": OWNER["日线"],
                    "count": bar_stats["total_bars"],
                    "latest_date": bar_stats["latest_day"],
                    "provider": providers[0] if providers else None,
                }
            )
            continue
        rec = cov_map.get(ds)
        coverage.append(
            {
                "dataset": ds,
                "group_code": OWNER[ds],
                "count": rec["count"] if rec else 0,
                "latest_date": rec["latest_date"] if rec else None,
                "provider": rec["provider"] if rec else None,
            }
        )

    return {
        "item": {
            "symbol": sym,
            "market": market,
            "name": resolved_name,
            "note": item_row["note"] if item_row else "",
            "added_at": item_row["added_at"] if item_row else None,
            "in_watchlist": bool(item_row),
            "group_ids": [g["id"] for g in groups],
            "groups": groups,
        },
        "daily": {
            "bars": bars,
            "summary": {
                "first_day": bar_stats["first_day"],
                "latest_day": bar_stats["latest_day"],
                "bars_count": bar_stats["total_bars"] or 0,
                "latest_close": latest_close,
                "prev_close": prev_close,
                "change_pct": change_pct,
                "high_90": high_90,
                "low_90": low_90,
                "currency": (bars[0]["currency"] if bars else None)
                or ("HKD" if market == "HK" else "CNY"),
                "providers": providers,
                "checked_at": daily_source_row["checked_at"]
                if daily_source_row
                else None,
            },
        },
        "snapshot": snapshot_rows[0] if snapshot_rows else None,
        "valuation": valuation_rows,
        "flows": flows,
        "reports": reports,
        "events": events,
        "coverage": coverage,
    }
