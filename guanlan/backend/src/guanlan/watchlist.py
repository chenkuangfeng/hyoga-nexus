"""我的分析 · 自选股、自定义分组与基于已采集数据的个股综合总览服务。"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import uuid4

import httpx
from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, StringConstraints

from .collection import engine, feeds
from .collection.catalog import FEEDS, OWNER
from .collection.tables import table_columns, table_name
from .market.windows import ZONE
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


class QuoteRefreshRequest(BaseModel, extra="forbid"):
    """仅补取指定自选股，省略整个请求体时兼容手动全量刷新。"""

    symbols: list[SymbolStr] = Field(min_length=1, max_length=500)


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


def _serialize_val(val):
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    return val


def _latest_collected_names(db: Connection, symbols: list[str]) -> dict[str, str]:
    """从独立表 security_master 补全证券名称。"""
    if not symbols:
        return {}
    rows = db.execute(
        """SELECT DISTINCT ON (symbol) symbol, name
           FROM security_master
           WHERE symbol = ANY(%s) AND name IS NOT NULL AND name <> ''
           ORDER BY symbol, business_date DESC, updated_at DESC""",
        (symbols,),
    ).fetchall()
    return {r["symbol"]: r["name"] for r in rows if r["name"]}


def _collected_dataset_counts(
    db: Connection, symbols: list[str]
) -> dict[str, dict[str, int]]:
    """汇总每只自选股在各独立业务表中的记录数（用于自选列表展示）。"""
    if not symbols:
        return {}
    counts: dict[str, dict[str, int]] = {}
    for ds in OVERVIEW_DATASETS:
        if ds == "日线":
            continue
        tbl = table_name(ds)
        rows = db.execute(
            f"""SELECT symbol, count(*)::integer AS n
                FROM "{tbl}"
                WHERE symbol = ANY(%s)
                GROUP BY symbol""",
            (symbols,), symbols=set(symbols),
        ).fetchall()
        for row in rows:
            if row["n"] > 0:
                counts.setdefault(row["symbol"], {})[ds] = row["n"]
    return counts


def _latest_snapshots_and_valuations(
    db: Connection, symbols: list[str]
) -> tuple[dict[str, dict], dict[str, dict]]:
    """直读独立表 quote_snapshot 与 valuation_daily 的最新记录。"""
    if not symbols:
        return {}, {}
    snap_rows = db.execute(
        """SELECT DISTINCT ON (symbol)
                  symbol, business_date, provider, quote_at,
                  last, prev_close, open, high, low, cum_volume, cum_amount, status, extra, updated_at
           FROM quote_snapshot
           WHERE symbol = ANY(%s)
           ORDER BY symbol, business_date DESC, updated_at DESC""",
        (symbols,),
    ).fetchall()
    val_rows = db.execute(
        """SELECT DISTINCT ON (symbol) symbol, business_date, provider,
                  CASE WHEN upper(COALESCE(basis, '')) IN ('TTM', 'TTM/MRQ', '') THEN pe END AS pe_ttm,
                  pb, extra
           FROM valuation_daily
           WHERE symbol = ANY(%s)
           ORDER BY symbol, business_date DESC, updated_at DESC""",
        (symbols,),
    ).fetchall()
    snapshots = {
        r["symbol"]: {
            "business_date": r["business_date"],
            "provider": r["provider"],
            "quote_at": r["quote_at"],
            "updated_at": r["updated_at"],
            "body": {
                **(r["extra"] or {}),
                "last": _serialize_val(r["last"]),
                "prev_close": _serialize_val(r["prev_close"]),
                "open": _serialize_val(r["open"]),
                "high": _serialize_val(r["high"]),
                "low": _serialize_val(r["low"]),
                "volume": _serialize_val(r["cum_volume"]) if r["cum_volume"] is not None
                else (r["extra"] or {}).get("volume"),
                "amount": _serialize_val(r["cum_amount"]) if r["cum_amount"] is not None
                else (r["extra"] or {}).get("amount"),
                "status": r["status"],
            },
        }
        for r in snap_rows
    }
    valuations = {
        r["symbol"]: {
            "business_date": r["business_date"],
            "provider": r["provider"],
            "body": {
                **(r["extra"] or {}),
                "pe_ttm": _serialize_val(r["pe_ttm"]),
                "pb": _serialize_val(r["pb"]),
            },
        }
        for r in val_rows
    }
    return snapshots, valuations


def list_watchlist(db: Connection) -> dict:
    """返回完整自选视图：自定义分组列表 + 融合最新快照、日线与估值的当前股票情况列表。"""
    groups = list_groups(db)
    raw_items = db.execute(
        """SELECT w.symbol, w.market, w.name, w.note, w.added_at,
                  ds.name AS daily_name, ds.checked_at,
                  stats.first_day, stats.bars,
                  b1.day AS latest_day, b1.opening AS bar_open, b1.high AS bar_high,
                  b1.low AS bar_low, b1.closing AS latest_close,
                  b1.previous_close AS bar_prev_close, b1.change AS bar_change,
                  b1.change_pct AS bar_change_pct, b1.amplitude AS bar_amplitude,
                  b1.volume AS bar_volume, b1.raw_volume AS bar_raw_volume,
                  b1.amount AS bar_amount, b1.turnover AS bar_turnover,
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
             SELECT min(day) AS first_day, count(*)::integer AS bars
             FROM daily_bar WHERE symbol = w.symbol
           ) stats ON true
           LEFT JOIN LATERAL (
             SELECT day, opening, high, low, closing, previous_close,
                    change, change_pct, amplitude, volume, raw_volume,
                    amount, turnover, currency, provider
             FROM daily_bar WHERE symbol = w.symbol
             ORDER BY day DESC LIMIT 1
           ) b1 ON true
           LEFT JOIN LATERAL (
             SELECT closing
             FROM daily_bar WHERE symbol = w.symbol
             ORDER BY day DESC LIMIT 1 OFFSET 1
           ) b2 ON true
           ORDER BY w.added_at DESC, w.symbol ASC""",
        symbols={r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")},
    ).fetchall()

    symbols = [r["symbol"] for r in raw_items]
    fallback_names = _latest_collected_names(db, symbols)
    ds_counts = _collected_dataset_counts(db, symbols)
    snapshots, valuations = _latest_snapshots_and_valuations(db, symbols)

    items: list[dict] = []
    for row in raw_items:
        sym = row["symbol"]
        snap = snapshots.get(sym)
        sb = snap["body"] if snap else {}
        resolved_name = (
            row["name"]
            or row["daily_name"]
            or fallback_names.get(sym)
            or (str(sb.get("name")) if sb.get("name") else "")
        )

        bar_day = row["latest_day"]
        snap_day = snap["business_date"] if snap else None
        use_snap = bool(
            snap
            and _num(sb.get("last")) is not None
            and (bar_day is None or (snap_day is not None and snap_day >= bar_day))
        )

        if use_snap:
            latest_price = _num(sb.get("last"))
            prev_close = _num(sb.get("prev_close")) or _num(row["prev_close"])
            open_price = _num(sb.get("open"))
            high_price = _num(sb.get("high"))
            low_price = _num(sb.get("low"))
            change = _num(sb.get("change"))
            if change is None and latest_price is not None and prev_close is not None:
                change = round(latest_price - prev_close, 4)
            snap_pct = _num(sb.get("change_pct"))
            change_pct = (
                round(snap_pct * 100, 2)
                if snap_pct is not None
                else (
                    round((latest_price - prev_close) / prev_close * 100, 2)
                    if latest_price is not None and prev_close and prev_close > 0
                    else None
                )
            )
            amplitude = _num(sb.get("amplitude"))
            volume = _num(sb.get("volume")) or _num(sb.get("raw_volume"))
            amount = _num(sb.get("amount"))
            turnover = _num(sb.get("turnover"))
            price_source = "snapshot"
            latest_day = snap_day
            quote_at = snap["quote_at"]
            provider = snap["provider"]
        else:
            latest_price = _num(row["latest_close"])
            prev_close = _num(row["bar_prev_close"]) or _num(row["prev_close"])
            open_price = _num(row["bar_open"])
            high_price = _num(row["bar_high"])
            low_price = _num(row["bar_low"])
            change = _num(row["bar_change"])
            if change is None and latest_price is not None and prev_close is not None:
                change = round(latest_price - prev_close, 4)
            bar_pct = _num(row["bar_change_pct"])
            change_pct = (
                round(bar_pct * 100, 2)
                if bar_pct is not None
                else (
                    round((latest_price - prev_close) / prev_close * 100, 2)
                    if latest_price is not None and prev_close and prev_close > 0
                    else None
                )
            )
            amplitude = _num(row["bar_amplitude"])
            volume = _num(row["bar_volume"]) or _num(row["bar_raw_volume"])
            amount = _num(row["bar_amount"])
            turnover = _num(row["bar_turnover"])
            price_source = "daily" if latest_price is not None else None
            latest_day = bar_day
            quote_at = None
            provider = row["provider"]

        counts = dict(ds_counts.get(sym, {}))
        bars = row["bars"] or 0
        if bars > 0:
            counts["日线"] = bars

        val = valuations.get(sym)
        val_body = val["body"] if val else {}
        pe_ttm = _num(val_body.get("pe_ttm")) or _num(sb.get("pe_ttm"))
        pb = _num(val_body.get("pb")) or _num(sb.get("pb"))

        items.append(
            {
                "symbol": sym,
                "market": row["market"],
                "name": resolved_name,
                "note": row["note"],
                "added_at": row["added_at"],
                "group_ids": list(row["group_ids"] or []),
                "latest_day": latest_day,
                "quote_at": quote_at,
                "price_source": price_source,
                "status": sb.get("status") if use_snap else None,
                "first_day": row["first_day"],
                "bars": bars,
                "latest_close": latest_price,
                "prev_close": prev_close,
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "change": change,
                "change_pct": change_pct,
                "amplitude": amplitude,
                "volume": volume,
                "amount": amount,
                "turnover": turnover,
                "currency": row["currency"]
                or ("HKD" if row["market"] == "HK" else "CNY"),
                "provider": provider,
                "checked_at": row["checked_at"],
                "pe_ttm": pe_ttm,
                "pb": pb,
                "datasets": counts,
            }
        )

    return {
        "groups": groups,
        "items": items,
        "markets": sorted({i["market"] for i in items}),
        "refreshed_at": datetime.now(ZONE).isoformat(),
    }


def refresh_live_quotes(db: Connection, subset: QuoteRefreshRequest | None = None) -> dict:
    """拉取当前自选范围内的腾讯快照，忽略已移除的代码，逐股返回失败清单。"""
    # 与移出互斥，防止同步请求在清理后写回。仅锁定本次请求范围。
    symbols = [row["symbol"] for row in db.execute(
        """SELECT symbol FROM watchlist_item
           WHERE %s OR symbol=ANY(%s::text[]) ORDER BY symbol FOR UPDATE""",
        (subset is None, subset.symbols if subset else []),
    ).fetchall()]
    if not symbols:
        return {
            "refreshed": 0,
            "failed": [],
            "refreshed_at": datetime.now(ZONE).isoformat(),
        }

    now = datetime.now(ZONE)
    job = db.execute(
        """INSERT INTO job(kind, schedule_code, request_key, payload, trigger_type, state, progress)
           VALUES ('collection', 'realtime', %s, %s, 'manual', 'running', 10)
           RETURNING id, generation""",
        (
            f"watchlist:refresh:{uuid4().hex}",
            Jsonb({"symbols": symbols, "source": "tencent", "dataset": "行情快照"}),
        ),
    ).fetchone()

    by_market: dict[str, list[str]] = {}
    for sym in symbols:
        by_market.setdefault(sym.split(".")[0], []).append(sym)

    refreshed = 0
    failed: list[str] = []
    from fastapi import HTTPException

    from .research.sources import allowed
    if not allowed(db, "tencent"):
        raise HTTPException(409, "source_disabled")
    with httpx.Client(timeout=8, follow_redirects=False) as client:
        for market, mkt_symbols in by_market.items():
            batch = []
            for sym in mkt_symbols:
                try:
                    rows = list(
                        feeds.tencent(
                            lambda url, **kw: client.get(url, **kw).raise_for_status(),
                            "行情快照",
                            market,
                            [sym],
                            now.date(),
                            now.date(),
                            {},
                        )
                    )
                    if not rows:
                        failed.append(sym)
                        continue
                    key, business, sid, body = engine.normalize("行情快照", market, rows[0])
                    batch.append({"k": key, "d": business, "s": sid, "b": body})
                    if body.get("name"):
                        db.execute(
                            "UPDATE watchlist_item SET name=%s WHERE symbol=%s AND name=''",
                            (str(body["name"])[:64], sym),
                        )
                except Exception:  # noqa: BLE001 -- 单股失败不阻断其余自选股刷新
                    failed.append(sym)
            if batch:
                engine.store(db, job, "行情快照", market, "tencent", batch)
                engine._advance_cursors(
                    db, "行情快照", market, [b["s"] for b in batch], now.date(), now.date()
                )
                refreshed += len(batch)

    state = "succeeded" if not failed else ("failed" if refreshed == 0 else "partial")
    db.execute(
        """UPDATE job
           SET state=%s, progress=100, finished_at=clock_timestamp(), result=%s
           WHERE id=%s""",
        (
            state,
            Jsonb([{"symbol": "watchlist", "received": refreshed, "written": refreshed, "failed": failed}]),
            job["id"],
        ),
    )
    audit(db, "watchlist_quotes_refreshed")
    return {
        "refreshed": refreshed,
        "failed": failed,
        "refreshed_at": datetime.now(ZONE).isoformat(),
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


def _lock_symbol(db: Connection, symbol: str) -> None:
    """同一证券跨表移动时即使目标行尚不存在也要互斥。"""
    db.execute("SELECT pg_advisory_xact_lock(7315, hashtext(%s))", (symbol,))


def list_archived(db: Connection) -> list[dict]:
    """按移出时间返回归档与本地日线截至日期，不触发联网。"""
    return db.execute(
        """SELECT a.symbol, a.name, a.note, a.added_at, a.archived_at,
                  (SELECT max(day) FROM daily_bar WHERE symbol=a.symbol) AS latest_day,
                  ARRAY(SELECT name FROM watchlist_group WHERE id=ANY(a.group_ids)
                        ORDER BY sort_order, id) AS groups
           FROM watchlist_archive a ORDER BY archived_at DESC, symbol"""
    ).fetchall()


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
    # 固定批量加锁顺序，避免两批重叠代码反向等待。
    for sym in sorted(symbols):
        _lock_symbol(db, sym)
        archived = db.execute(
            "DELETE FROM watchlist_archive WHERE symbol=%s RETURNING name, note, group_ids",
            (sym,),
        ).fetchone()
        groups = valid_groups
        saved_note = note
        if archived:
            saved_note = note or archived["note"]
            groups = _valid_group_ids(db, valid_groups + archived["group_ids"])
        market = sym.split(".")[0]
        name = (archived and archived["name"]) or daily_names.get(sym) or known_names.get(sym) or ""
        res = db.execute(
            """INSERT INTO watchlist_item(symbol, market, name, note)
               VALUES(%s, %s, %s, %s)
               ON CONFLICT (symbol) DO UPDATE
               SET note = CASE WHEN %s <> '' THEN %s ELSE watchlist_item.note END,
                   name = CASE WHEN watchlist_item.name = '' AND %s <> '' THEN %s ELSE watchlist_item.name END
               RETURNING (xmax = 0) AS inserted""",
            (sym, market, name, saved_note, note, note, name, name),
        ).fetchone()
        if res and res["inserted"]:
            added += 1
        for gid in groups:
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
    """先锁定当前行并保存关注信息，再级联清理当前分组关系。"""
    sym = symbol.strip().upper()
    _lock_symbol(db, sym)
    if not db.execute(
        "SELECT 1 FROM watchlist_item WHERE symbol=%s FOR UPDATE", (sym,)
    ).fetchone():
        return False
    db.execute(
        """INSERT INTO watchlist_archive(symbol,market,name,note,added_at,group_ids)
           SELECT symbol,market,name,note,added_at,
                  ARRAY(SELECT group_id FROM watchlist_item_group
                        WHERE symbol=%s ORDER BY group_id)
           FROM watchlist_item WHERE symbol=%s""",
        (sym, sym),
    )
    deleted = db.execute("DELETE FROM watchlist_item WHERE symbol=%s", (sym,)).rowcount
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
    """仅检索本地独立表 security_master 与 daily_source，辅助添加自选股，不发起外部请求。"""
    q = query_text.strip()
    capped = max(1, min(limit, 50))
    pattern = f"%{q}%"
    rows = db.execute(
        """WITH directory AS (
             SELECT DISTINCT ON (symbol)
                    symbol, market, COALESCE(name, '') AS name
             FROM security_master
             WHERE symbol <> ''
             ORDER BY symbol, business_date DESC, updated_at DESC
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
    """直读独立业务表中单只证券的最新若干条记录。"""
    tbl = table_name(dataset)
    cols = [c for c, _ in table_columns(dataset)]
    col_sql = ", ".join(f'"{c}"' for c in cols)
    # 公开板块表按板块采集，成员代码保存在 record_id，不能按证券列过滤。
    predicate, key = "symbol = %s", symbol
    order = "business_date DESC, id DESC"
    if dataset in ("行业成员", "概念成员"):
        predicate, key = "record_id = %s", symbol.split(".")[1]
    elif dataset == "分钟":
        order = "end_at DESC, id DESC"
    elif dataset == "港股分钟":
        order = "business_date DESC, record_id DESC"
    raw = db.execute(
        f"""SELECT id, market, symbol, provider, business_date,
                   updated_at AS fetched_at, job_id, extra, {col_sql}
            FROM "{tbl}"
            WHERE {predicate}
            ORDER BY {order}
            LIMIT %s""",
        (key, limit), symbols={symbol},
    ).fetchall()
    result = []
    for r in raw:
        body = dict(r["extra"] or {})
        for c in cols:
            if r[c] is not None:
                body[c] = _serialize_val(r[c])
        result.append(
            {
                "id": r["id"],
                "market": r["market"],
                "symbol": r["symbol"],
                "provider": r["provider"],
                "business_date": r["business_date"],
                "fetched_at": r["fetched_at"],
                "job_id": r["job_id"],
                "body": body,
            }
        )
    return result


def _num(val):
    if val in (None, "", "-", "--"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def merged_daily_bars(db: Connection, symbol: str, limit: int = 90) -> list[dict]:
    """从独立日线表 daily_bar 读取最近日线（无版本，主键 (symbol, day) 唯一）。"""
    market = symbol.split(".")[0]
    default_currency = "HKD" if market == "HK" else "CNY"
    rows = db.execute(
        """SELECT day, opening, high, low, closing,
                  previous_close, reference_price, raw_volume, volume_unit, volume,
                  amount, turnover, turnover_basis, change, change_pct, amplitude,
                  fetched_at, provider, currency, adjust
           FROM daily_bar
           WHERE symbol=%s
           ORDER BY day DESC
           LIMIT %s""",
        (symbol, limit), symbols={symbol},
    ).fetchall()
    return [
        {
            "day": r["day"],
            "opening": _num(r["opening"]),
            "high": _num(r["high"]),
            "low": _num(r["low"]),
            "closing": _num(r["closing"]),
            "previous_close": _num(r["previous_close"]),
            "reference_price": _num(r["reference_price"]),
            "raw_volume": _num(r["raw_volume"]),
            "volume_unit": r["volume_unit"],
            "volume": _num(r["volume"]),
            "amount": _num(r["amount"]),
            "turnover": _num(r["turnover"]),
            "turnover_basis": r["turnover_basis"],
            "change": _num(r["change"]),
            "change_pct": _num(r["change_pct"]),
            "amplitude": _num(r["amplitude"]),
            "fetched_at": r["fetched_at"],
            "provider": r["provider"],
            "currency": r["currency"] or default_currency,
            "adjust": r["adjust"] or "none",
        }
        for r in rows
    ]


def _stock_heat(db: Connection, symbol: str) -> dict:
    """仅查询已授权标的的本地榜单。先选最新全榜，再匹配证券，避免沿用旧排名。"""
    market, code = symbol.split(".")
    today = datetime.now(ZONE).date()
    if market == "HK":
        rank = db.execute(
            """WITH latest AS (
                   SELECT max(business_date) AS day FROM public_stock_hk_hot_rank_em
                   WHERE business_date <= %s)
               SELECT latest.day, r.rank FROM latest
               LEFT JOIN public_stock_hk_hot_rank_em r ON r.business_date = latest.day
                 AND r.record_id ~ '^[0-9]{1,5}$' AND lpad(r.record_id,5,'0') = %s
               ORDER BY r.updated_at DESC LIMIT 1""",
            (today, code),
        ).fetchone()
        return {"popularity": rank, "theme_day": None, "concepts": []}

    rank = db.execute(
        """WITH latest AS (
               SELECT business_date AS day, snapshot_at, list_id FROM hot_rank
               WHERE list_id = %s AND business_date <= %s
               ORDER BY business_date DESC, snapshot_at DESC LIMIT 1)
           SELECT latest.day, r.rank FROM latest
           LEFT JOIN hot_rank r ON r.list_id = latest.list_id
             AND r.business_date = latest.day AND r.snapshot_at = latest.snapshot_at
             AND r.object_id = %s LIMIT 1""",
        (f"eastmoney_hot_{market}", today, symbol),
    ).fetchone()
    day = db.execute(
        "SELECT max(business_date) AS day FROM theme_rank WHERE business_date <= %s",
        (today,),
    ).fetchone()["day"]
    # 每个概念独立更新，不能用所有概念的最大日期，也不能先按股票过滤再取最新。
    concepts = db.execute(
        """WITH recent AS (
               SELECT subject, max(business_date) AS day
               FROM public_stock_board_concept_cons_em
               WHERE business_date <= %s GROUP BY subject),
           memberships AS (
               SELECT DISTINCT r.subject, r.day FROM recent r
               JOIN public_stock_board_concept_cons_em m
                 ON m.subject = r.subject AND m.business_date = r.day
               WHERE m.record_id ~ '^[0-9]{1,6}$' AND lpad(m.record_id,6,'0') = %s)
           SELECT coalesce(t.theme_name, m.subject) AS name, max(m.day) AS member_day,
                  t.heat_rank AS rank, t.change_ratio
           FROM memberships m LEFT JOIN theme_rank t
             ON t.business_date = %s AND m.subject IN (t.theme_id,t.theme_name)
           GROUP BY 1, t.heat_rank, t.change_ratio
           ORDER BY t.heat_rank NULLS LAST, 1""",
        (today, code, day),
    ).fetchall()
    return {"popularity": rank, "theme_day": day, "concepts": concepts}


def stock_overview(db: Connection, symbol: str) -> dict | None:
    """汇总单只股票的全部已抓取本地数据，供「我的分析」个股总览页展示。"""
    sym = symbol.strip().upper()
    if not is_valid_symbol(sym):
        return None

    item_row = db.execute(
        """SELECT symbol, market, name, note, added_at, NULL::timestamptz AS archived_at,
                  NULL::bigint[] AS group_ids FROM watchlist_item WHERE symbol=%s
           UNION ALL
           SELECT symbol, market, name, note, added_at, archived_at, group_ids
           FROM watchlist_archive WHERE symbol=%s""",
        (sym, sym),
    ).fetchone()
    authorized_symbols = set(daily_symbols(db))
    if (
        not item_row
        and sym not in authorized_symbols
        and not db.execute("SELECT 1 FROM a_share WHERE symbol=%s", (sym,)).fetchone()
    ):
        return None

    groups: list[dict] = []
    if item_row:
        groups = db.execute(
            """SELECT g.id, g.name
               FROM watchlist_group g
               WHERE g.id = ANY(%s::bigint[]) OR g.id IN
                     (SELECT group_id FROM watchlist_item_group WHERE symbol=%s)
               ORDER BY g.sort_order ASC, g.id ASC""",
            (item_row["group_ids"], sym),
        ).fetchall()

    daily_source_row = db.execute(
        "SELECT name, checked_at, requested_from FROM daily_source WHERE symbol=%s",
        (sym,),
    ).fetchone()
    bars = merged_daily_bars(db, sym, limit=750)
    bar_stats = db.execute(
        """SELECT min(day) AS first_day, max(day) AS latest_day,
                  count(DISTINCT day)::integer AS total_bars
           FROM daily_bar WHERE symbol=%s""",
        (sym,), symbols={sym},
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
    high_90 = max((float(b["high"]) for b in bars[:90]), default=None)
    low_90 = min((float(b["low"]) for b in bars[:90]), default=None)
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
        "指标": _latest_dataset_rows(db, sym, "指标", limit=24),
        "预告快报": _latest_dataset_rows(db, sym, "预告快报", limit=8),
        "利润表": _latest_dataset_rows(db, sym, "利润表", limit=24),
        "资产负债表": _latest_dataset_rows(db, sym, "资产负债表", limit=24),
        "现金流量表": _latest_dataset_rows(db, sym, "现金流量表", limit=24),
        "分部经营": _latest_dataset_rows(db, sym, "分部经营", limit=10),
        "财报头": _latest_dataset_rows(db, sym, "财报头", limit=24),
    }
    events = {
        "证券": _latest_dataset_rows(db, sym, "证券", limit=1),
        "个股新闻": _latest_dataset_rows(db, sym, "个股新闻"),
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

    minute_dataset = "港股分钟" if sym.startswith("HK.") else "分钟"
    minutes = _latest_dataset_rows(db, sym, minute_dataset, limit=480)
    if minutes:
        minutes = [r for r in minutes if r["business_date"] == minutes[0]["business_date"]]
    if not sym.startswith("HK."):
        for dataset in ("行业成员", "概念成员"):
            events[dataset] = _latest_dataset_rows(db, sym, dataset, limit=80)

    # 统计每个独立业务表的真实覆盖
    market = sym.split(".")[0]
    online_datasets = {
        ds
        for dmap in FEEDS.values()
        for ds, mkts in dmap.items()
        if market in mkts.split()
    }
    coverage = []
    for ds in OVERVIEW_DATASETS:
        if ds == "日线":
            coverage.append(
                {
                    "dataset": "日线",
                    "group_code": OWNER["日线"],
                    "count": bar_stats["total_bars"] or 0,
                    "latest_date": bar_stats["latest_day"],
                    "provider": providers[0] if providers else None,
                }
            )
            continue
        tbl = table_name(ds)
        rec = db.execute(
            f"""SELECT count(*)::integer AS count,
                       max(business_date) AS latest_date,
                       (array_agg(provider ORDER BY business_date DESC, updated_at DESC))[1] AS provider
                FROM "{tbl}"
                WHERE symbol = %s""",
            (sym,), symbols={sym},
        ).fetchone()
        cnt = rec["count"] if rec else 0
        if ds not in online_datasets and cnt == 0:
            continue
        coverage.append(
            {
                "dataset": ds,
                "group_code": OWNER[ds],
                "count": cnt,
                "latest_date": rec["latest_date"] if cnt else None,
                "provider": rec["provider"] if cnt else None,
            }
        )

    return {
        "item": {
            "symbol": sym,
            "market": market,
            "name": resolved_name,
            "note": item_row["note"] if item_row else "",
            "added_at": item_row["added_at"] if item_row else None,
            "archived_at": item_row["archived_at"] if item_row else None,
            "in_watchlist": bool(item_row and not item_row["archived_at"]),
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
        "minutes": minutes,
        "heat": _stock_heat(db, sym),
        "snapshot": snapshot_rows[0] if snapshot_rows else None,
        "valuation": valuation_rows,
        "flows": flows,
        "reports": reports,
        "events": events,
        "coverage": coverage,
    }
