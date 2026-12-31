"""直读独立业务表（无版本号，主键不含 provider），保持统一字典投影。"""

from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException

from .. import warehouse
from ..market.windows import ZONE, start_date
from .boards import subjects
from .catalog import (
    GROUPS,
    OWNER,
    OWNERS,
    PUBLIC,
    SCHEMA,
    SOURCES,
    available_markets,
    candidates,
    is_market_wide,
    markets,
)
from .events import REPORTS
from .public_catalog import DATASETS, DEFAULTS
from .tables import DATASET_TABLES, strategy_of, table_columns, table_name


def _serialize(val):
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    return val


def catalog(db=None):
    """提供统一的前端选项、独立表名、增量策略、来源状态与字段标签。"""
    from . import tushare, universe
    from .pools import layer

    choices = {}
    preferred = tushare.enabled(db)
    if db is not None:
        # 两类目录可能在不同日期更新，缺少一类不影响另一类。
        end = datetime.now(ZONE).date()
        for name, kind in universe.MEMBERS.items():
            choices[kind] = universe.directory(db, {"datasets": [name]}, end).get(name, [])
            choices["ths_" + kind] = [
                r["name"] for r in db.execute(
                    """SELECT DISTINCT name FROM board_catalog WHERE taxonomy='ths' AND group_type=%s
                       AND business_date=(SELECT max(business_date) FROM board_catalog
                           WHERE taxonomy='ths' AND group_type=%s AND business_date<=%s)
                       AND nullif(trim(name),'') IS NOT NULL ORDER BY name""", (kind, kind, end)
                )
            ]

    return {
        "layers": {ds: layer(ds) for ds in OWNER},
        "names": SOURCES,
        "auto_routes": {
            ds: {m: candidates("auto", ds, m, prefer_tushare=preferred) for m in available_markets("auto", ds)}
            for ds in OWNER
        },
        "target_defaults": DEFAULTS,
        "target_choices": choices,
        "target_kinds": {
            n: s.scope for n, s in DATASETS.items() if s.scope in DEFAULTS
        },
        "public": sorted(PUBLIC),
        "event_reports": {ds: len(reports) for ds, reports in REPORTS.items()},
        "groups": {k: v.split() for k, v in GROUPS.items()},
        "online_groups": {
            k: [ds for ds in v.split() if available_markets("auto", ds)]
            for k, v in GROUPS.items()
        },
        "tables": DATASET_TABLES,
        "strategies": {ds: strategy_of(ds) for ds in OWNER},
        "options": {
            ds: {
                p: available_markets(p, ds) for p in SOURCES if available_markets(p, ds)
            }
            for ds in OWNER
        },
        "fields": {ds: SCHEMA[ds]["fields"] for ds in OWNER},
    }


def browse_scope(
    db,
    dataset: str,
    symbol: str,
    lower: date | None,
    upper: date | None,
    page: int,
    universe=False,
):
    """统一限制记录、覆盖和补采可见的任务范围。空自选不能退化为无条件查询。"""
    if (
        dataset not in OWNER
        or not 1 <= page <= 1000000
        or lower
        and upper
        and lower > upper
    ):
        raise HTTPException(422, "invalid_input")
    rows_cfg = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code=ANY(%s) FOR SHARE",
        (
            sorted(
                OWNERS[dataset] & {"universe", "quotes"}
                if universe
                else OWNERS[dataset] - {"universe", "quotes"}
            ),
        ),
    ).fetchall()
    scope = next(
        (
            r["schedule_config"].get("collection")
            for r in rows_cfg
            if r["schedule_config"].get("collection")
            and dataset in r["schedule_config"]["collection"]["datasets"]
        ),
        None,
    )
    if not scope and dataset == "技术指标":
        # 自选计划可单独配置指标，未配置时仍能按日线范围查看后台自动计算的结果。
        return browse_scope(db, "日线", symbol, lower, upper, page, universe)
    if not scope:
        return None

    today = datetime.now(ZONE).date()
    rule = scope.get("rules", {}).get(dataset, {})
    if rule:
        scope = {
            **scope,
            "source": rule.get("source") or scope["source"],
            "years": rule.get("years") or scope["years"],
        }
    effective_markets = scope.get("markets") or markets(scope["source"], dataset)
    explicit_symbols = scope.get("symbols") or []
    if universe:
        effective_markets = [m for m in scope["exchanges"] if m in effective_markets]
        effective_symbols = [
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM a_share WHERE market=ANY(%s) ORDER BY symbol",
                (effective_markets,),
            )
        ]
        if not effective_symbols:
            effective_markets = []
    elif is_market_wide(scope["source"], dataset):
        effective_markets = markets(scope["source"], dataset)
        effective_symbols = []
    elif rule.get("scope", "inherit") != "inherit":
        from .pools import resolve

        watch = [r["symbol"] for r in db.execute("SELECT symbol FROM watchlist_item")]
        targets, _ = resolve(
            db, {**scope, "datasets": [dataset]}, watch, today, browse=True
        )
        effective_symbols = [s for _, _, group in targets for s in group]
        effective_markets = [m for _, m, _ in targets]
    elif explicit_symbols:
        effective_symbols = explicit_symbols
    elif scope["source"] == "csv":
        effective_symbols = []
    else:
        effective_symbols = [
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM watchlist_item ORDER BY symbol"
            ).fetchall()
        ]
        if not effective_symbols:
            effective_markets = []

    return {
        "source": scope["source"],
        "subjects": subjects(dataset, scope),
        "markets": effective_markets,
        "symbols": effective_symbols,
        "filter": symbol.strip().upper(),
        "lo": max(lower or date.min, start_date(today, scope["years"])),
        "hi": min(upper or today, today),
        "offset": (page - 1) * 50,
    }


def records(
    db,
    dataset: str,
    symbol: str,
    lower: date | None,
    upper: date | None,
    page: int,
    history: bool = False,
    effective_on: date | None = None,
    universe: bool = False,
):
    """按任务范围分页直读对应独立强类型业务表。"""
    if effective_on and (dataset not in ("证券", "历史成分") or lower or upper):
        raise HTTPException(422, "invalid_input")
    args = browse_scope(db, dataset, symbol, lower, upper, page, universe)
    if args is None or not args["markets"]:
        return {"total": 0, "rows": [], "configured": args is not None}

    result = warehouse.page(db, table_name(dataset), args)
    if dataset == "日线":
        total, raw_rows = result
        rows = []
        for idx, r in enumerate(raw_rows, start=1):
            body = {
                "security_id": r["symbol"],
                "trade_date": _serialize(r["business_date"]),
                "open": _serialize(r["opening"]),
                "high": _serialize(r["high"]),
                "low": _serialize(r["low"]),
                "close": _serialize(r["closing"]),
                "adjust": r["adjust"],
                "currency": r["currency"],
            }
            for col in (
                "previous_close",
                "reference_price",
                "raw_volume",
                "volume_unit",
                "volume",
                "amount",
                "turnover",
                "turnover_basis",
                "change",
                "change_pct",
                "amplitude",
            ):
                if r[col] is not None:
                    body[col] = _serialize(r[col])
            rows.append(
                {
                    "id": -(args["offset"] + idx),
                    "symbol": r["symbol"],
                    "market": r["market"],
                    "business_date": r["business_date"],
                    "provider": r["provider"],
                    "fetched_at": r["fetched_at"],
                    "job_id": r["job_id"],
                    "body": body,
                }
            )
        return {"total": total, "rows": rows, "configured": True}

    tbl = table_name(dataset)
    cols = [c for c, _ in table_columns(dataset)]
    col_sql = ", ".join(f't."{c}"' for c in cols)
    where = f"""FROM "{tbl}" t
        WHERE t.market=ANY(%(markets)s)
          AND (cardinality(%(symbols)s::text[])=0 OR t.symbol=ANY(%(symbols)s::text[]))
          AND (%(filter)s='' OR t.symbol=%(filter)s)
          AND t.business_date BETWEEN %(lo)s AND %(hi)s"""
    if args["subjects"]:
        where += " AND t.subject=ANY(%(subjects)s)"
    if effective_on:
        if not args["lo"] <= effective_on <= args["hi"]:
            return {"total": 0, "rows": [], "configured": True}
        args["at"] = effective_on
        keys = "t.market,t.symbol" + (",t.group_id" if dataset == "历史成分" else "")
        # 先确定当日最后生效的记录，再判断是否已过期，避免较早版本重新出现。
        where = f"""FROM (
              SELECT DISTINCT ON ({keys}) t.* {where}
              AND t.valid_from <= %(at)s
              ORDER BY {keys}, t.valid_from DESC, t.id DESC
            ) t WHERE (t.valid_to IS NULL OR t.valid_to > %(at)s)"""
        if dataset == "证券":
            where += """ AND (t.list_date IS NULL OR t.list_date <= %(at)s)
                         AND (t.delist_date IS NULL OR t.delist_date >= %(at)s)
                         AND (t.extra->>'observation_only' IS DISTINCT FROM 'true'
                              OR t.valid_from = %(at)s)"""
    if result is None:
        total = db.execute("SELECT count(*) AS n " + where, args).fetchone()["n"]
        order = "t.heat_rank ASC NULLS LAST, " if dataset in ("热门题材榜", "题材龙头") else ""
        raw_rows = db.execute(
            f"""SELECT t.id, t.symbol, t.market, t.business_date, t.provider,
                       t.updated_at AS fetched_at, t.job_id, t.extra, {col_sql} """
            + where
            + f" ORDER BY t.business_date DESC, {order}t.id DESC LIMIT 50 OFFSET %(offset)s",
            args,
        ).fetchall()
    else:
        total, raw_rows = result
    rows = []
    for r in raw_rows:
        body = dict(r["extra"] or {})
        for c in cols:
            if r[c] is not None:
                body[c] = _serialize(r[c])
        rows.append(
            {
                "id": r["id"],
                "symbol": r["symbol"],
                "market": r["market"],
                "business_date": r["business_date"],
                "provider": r["provider"],
                "fetched_at": r["fetched_at"],
                "job_id": r["job_id"],
                "body": body,
            }
        )
    return {"total": total, "rows": rows, "configured": True}
