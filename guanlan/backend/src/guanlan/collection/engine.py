"""按任务冻结选择，逐市场、数据集校验并提交。网络等待期间不持有事务。"""

import hashlib
import json
import re
import time
from datetime import datetime
from decimal import Decimal
from functools import partial

import httpx
from psycopg.types.json import Jsonb

from .. import sync
from ..market.pacing import SourceError, cooldown, reserve
from ..market.routing import retry_seconds
from ..market.windows import ZONE, cutoff, start_date
from ..service import audit
from . import feeds
from .catalog import SCHEMA, candidates, resolve_targets


class Stopped(Exception):
    """执行租约或范围不再有效。"""


def enqueue(db, code, key, trigger):
    """空选择、无匹配自选股或已有在途任务时不创建第二份工作。"""
    row = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code=%s FOR UPDATE", (code,)
    ).fetchone()
    config = row["schedule_config"]
    selection = config.get("collection")
    if not selection:
        return None
    watch_symbols = [
        r["symbol"]
        for r in db.execute(
            "SELECT symbol FROM watchlist_item ORDER BY symbol"
        ).fetchall()
    ]
    if not resolve_targets(selection, watch_symbols):
        return None
    now = datetime.now(ZONE)
    payload = {
        "daily_end": str(cutoff(now)),
        "selection": selection,
        "watchlist_symbols": watch_symbols,
        "rate": config["requests_per_minute"],
        "end": str(now.date()),
    }
    job = db.execute(
        """INSERT INTO job(kind,schedule_code,request_key,payload,trigger_type)
        VALUES('collection',%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (code, key, Jsonb(payload), trigger),
    ).fetchone()
    if not job:
        job = db.execute(
            "SELECT id FROM job WHERE schedule_code=%s AND request_key=%s", (code, key)
        ).fetchone()
    if job:
        audit(db, "collection_submitted:" + code)
        return job["id"]
    return None


def guard(db, task, progress):
    """持有计划共享锁到本次事务结束，缩小范围或调整来源时终止旧快照。"""
    row = db.execute(
        "SELECT schedule_config FROM schedule_task WHERE code=%s FOR SHARE",
        (task["schedule_code"],),
    ).fetchone()
    config = row["schedule_config"]
    if (
        config.get("collection") != task["payload"]["selection"]
        or config.get("requests_per_minute") != task["payload"]["rate"]
        or not sync.heartbeat(db, task, progress)
    ):
        raise Stopped


def gate(cfg, task, progress, source):
    """跨分组串行分配供应商请求时隙，等待期间释放连接、复核取消状态。"""
    while True:
        with cfg.db() as db:
            guard(db, task, progress)
            acquired = reserve(db, source, task["payload"]["rate"])
        if acquired:
            return
        time.sleep(0.5)


def normalize(ds, market, row):
    """按字典检查业务键和数值，保留来源独有字段。禁止重复键覆盖。"""
    spec = SCHEMA[ds]
    sid = row.get("security_id", "")
    if row.get("exchange", market) != market:
        raise ValueError("identity")
    if any(not str(row.get(key) or "").strip() for key in spec["keys"]):
        raise ValueError("missing_field")
    if sid and not re.fullmatch(
        market + (r"\.[0-9]{5}" if market == "HK" else r"\.[0-9]{6}"), sid
    ):
        raise ValueError("identity")
    for field, (_, unit, rule) in spec["fields"].items():
        value = row.get(field)
        if value in (None, "", "--", "-"):
            if rule in ("必填", "键必填"):
                raise ValueError("missing_field")
            row.pop(field, None)
        elif unit == "日期":
            row[field] = feeds.day(value)
        elif unit == "带时区时间":
            stamp = datetime.fromisoformat(value)
            if not stamp.tzinfo:
                raise ValueError("timezone")
            row[field] = stamp.astimezone(ZONE).isoformat()
        elif unit == "布尔":
            row[field] = {"true": True, "false": False, "1": True, "0": False}[
                str(value).lower()
            ]
        elif unit == "列表":
            if isinstance(value, str):
                row[field] = json.loads(value)
            if not isinstance(row[field], list):
                raise ValueError("invalid_list")
        elif unit != "文本":
            number = Decimal(str(value))
            if not number.is_finite() or (unit == "整数" and number != int(number)):
                raise ValueError("number")
            row[field] = str(number)
    if ds in ("分钟", "日线"):
        o, h, l, c = (Decimal(row[k]) for k in ("open", "high", "low", "close"))
        if not 0 < l <= min(o, c) <= max(o, c) <= h:
            raise ValueError("invalid_bar")
    # 非日期业务键（如公告 ID）需要显式标注业务日期。
    raw = next(
        (
            row[k]
            for k in (
                "as_of",
                "trade_date",
                "calendar_date",
                "report_period",
                "event_date",
                "effective_date",
                "valid_from",
                "as_of_date",
                "snapshot_at",
                "quote_at",
                "end_at",
                "start_at",
                "holding_date",
                "auction_at",
                "vintage_at",
                "fix_at",
                "pledge_date",
                "unlock_date",
                "event_at",
                "ex_date",
                "record_date",
                "start_date",
            )
            if row.get(k)
        ),
        None,
    )
    if not raw:
        raise ValueError("missing_date")
    business = feeds.day(str(raw)[:10])
    identity = hashlib.sha256(
        json.dumps([sid, *[row[k] for k in spec["keys"]]], ensure_ascii=False).encode()
    ).hexdigest()
    return identity, business, sid, row


def store_daily(db, task, market, source, rows):
    """所有非腾讯日线（东财、BaoStock、CSV）统一写入专用结构化表 daily_bar，不进入 collected 宽表。"""
    currency = "HKD" if market == "HK" else "CNY"
    records = []
    symbols = set()
    min_day = None
    for item in rows:
        b = item["b"]
        sym = item["s"]
        d = item["d"]
        if not sym:
            continue
        symbols.add(sym)
        if min_day is None or d < min_day:
            min_day = d
        records.append(
            {
                "symbol": sym,
                "day": d,
                "currency": b.get("currency") or currency,
                "adjust": b.get("adjust") or "none",
                "opening": b["open"],
                "high": b["high"],
                "low": b["low"],
                "closing": b["close"],
                "previous_close": b.get("previous_close"),
                "reference_price": b.get("reference_price"),
                "raw_volume": b.get("raw_volume"),
                "volume_unit": b.get("volume_unit"),
                "volume": b.get("volume"),
                "amount": b.get("amount"),
                "turnover": b.get("turnover"),
                "turnover_basis": b.get("turnover_basis"),
                "change": b.get("change"),
                "change_pct": b.get("change_pct"),
                "amplitude": b.get("amplitude"),
            }
        )
    if not records:
        return 0
    result = db.execute(
        """INSERT INTO daily_bar(
             symbol,day,fetched_at,provider,currency,adjust,
             opening,high,low,closing,
             previous_close,reference_price,raw_volume,volume_unit,volume,
             amount,turnover,turnover_basis,change,change_pct,amplitude,job_id
           )
           SELECT r.symbol,r.day,clock_timestamp(),%s,r.currency,r.adjust,
                  r.opening,r.high,r.low,r.closing,
                  r.previous_close,r.reference_price,r.raw_volume,r.volume_unit,r.volume,
                  r.amount,r.turnover,r.turnover_basis,r.change,r.change_pct,r.amplitude,%s
           FROM jsonb_to_recordset(%s) AS r(
             symbol text,day date,currency text,adjust text,
             opening numeric,high numeric,low numeric,closing numeric,
             previous_close numeric,reference_price numeric,raw_volume numeric,
             volume_unit text,volume numeric,amount numeric,turnover numeric,
             turnover_basis text,change numeric,change_pct numeric,amplitude numeric
           )
           LEFT JOIN LATERAL (
             SELECT * FROM daily_bar
             WHERE symbol=r.symbol AND day=r.day AND provider=%s
             ORDER BY fetched_at DESC LIMIT 1
           ) old ON true
           WHERE (
             old.opening,old.high,old.low,old.closing,
             old.previous_close,old.reference_price,old.raw_volume,old.volume,
             old.amount,old.turnover,old.change,old.change_pct,old.amplitude
           ) IS DISTINCT FROM (
             r.opening,r.high,r.low,r.closing,
             r.previous_close,r.reference_price,r.raw_volume,r.volume,
             r.amount,r.turnover,r.change,r.change_pct,r.amplitude
           )""",
        (source, task["id"], Jsonb(records), source),
    )
    if min_day:
        for sym in sorted(symbols):
            db.execute(
                """INSERT INTO daily_source(symbol,name,checked_at,requested_from)
                   VALUES (%s,'',clock_timestamp(),%s)
                   ON CONFLICT (symbol) DO UPDATE
                   SET checked_at=clock_timestamp(),
                       requested_from=least(daily_source.requested_from,excluded.requested_from)""",
                (sym, min_day),
            )
    return result.rowcount


def store(db, task, ds, market, source, rows):
    """单组在途任务唯一，批量比较当前版本，仅追加变更（包括恢复为历史值）。"""
    result = db.execute(
        """WITH incoming AS (
        SELECT * FROM jsonb_to_recordset(%s) AS r(k text,d date,s text,b jsonb)
    )
    INSERT INTO collected(dataset,market,provider,identity_key,business_date,symbol,body,revision,job_id)
    SELECT %s,%s,%s,i.k,i.d,i.s,i.b,coalesce(old.revision,0)+1,%s
    FROM incoming i LEFT JOIN LATERAL (
      SELECT revision,body FROM collected WHERE dataset=%s AND market=%s AND provider=%s AND identity_key=i.k
      ORDER BY revision DESC LIMIT 1
    ) old ON true WHERE old.body IS DISTINCT FROM i.b""",
        (Jsonb(rows), ds, market, source, task["id"], ds, market, source),
    )
    return result.rowcount


def run(cfg, task):
    """一个子项失败不覆盖其他子项，冷却、拒绝与无数据均写入日志。"""
    plan = task["payload"]["selection"]
    source = ""
    end = datetime.fromisoformat(task["payload"]["end"]).date()
    start = start_date(end, plan["years"])
    results = []
    cache = {}

    def call(url, **kwargs):
        gate(cfg, task, progress, source)
        if url is None:
            return None
        response = client.request("POST" if "data" in kwargs else "GET", url, **kwargs)
        if response.status_code == 429:
            wait = retry_seconds(response.headers.get("Retry-After"))
            with cfg.db() as db:
                cooldown(db, source, wait)
            raise ValueError("rate_limited")
        return response.raise_for_status()

    watch_symbols = task["payload"].get("watchlist_symbols") or []
    targets = resolve_targets(plan, watch_symbols, cfg.verified_feeds)
    # 腾讯分页按证券保存，单只失败不影响同市场其他代码。
    parts = []
    for ds, m, syms in targets:
        if (
            ds == "日线"
            and plan["source"] in ("auto", "tencent")
            and "daily_end" in task["payload"]
        ):
            for s in syms:
                parts.append((ds, m, [s], s))
        else:
            parts.append((ds, m, syms, None))
    if not parts:
        results.append(
            {
                "symbol": "watchlist",
                "mode": "collection",
                "years": plan["years"],
                "written": 0,
                "received": 0,
                "attempts": [],
                "error": "empty_watchlist",
            }
        )
    with httpx.Client(timeout=8, follow_redirects=False) as client:
        for index, (ds, market, symbols, symbol) in enumerate(parts):
            progress = 10 + int(index * 85 / len(parts))
            item = {
                "symbol": symbol or f"{market} · {ds}",
                "mode": "collection",
                "years": plan["years"],
                "written": 0,
                "received": 0,
                "attempts": [],
            }
            results.append(item)
            choices = candidates(plan["source"], ds, market, cfg.verified_feeds)
            # 升级前入队的自动择源任务未授权新版腾讯路径。
            if ds == "日线" and "daily_end" not in task["payload"]:
                choices = [v for v in choices if v != "tencent"]
            if not choices:
                item["error"] = "unverified_source"
                continue
            stopped = False
            for source in choices:
                if source == "tencent" and ds == "日线":
                    try:
                        sync.collect(
                            cfg,
                            task,
                            client,
                            symbol,
                            item,
                            partial(guard, task=task, progress=progress),
                            partial(gate, cfg, task, progress, source),
                        )
                    except Stopped:
                        item["error"] = "scope_changed"
                        stopped = True
                    except SourceError as exc:
                        item["error"] = str(exc)
                        if (
                            str(exc)
                            in {
                                "rate_limited",
                                "network_error",
                                "no_data",
                                "invalid_response",
                            }
                            and not item["received"]
                        ):
                            continue
                    break
                attempt = {"provider": source, "error": None}
                item["attempts"].append(attempt)
                try:
                    with cfg.db() as db:
                        guard(db, task, progress)
                    incoming = (
                        feeds.files(cfg.inbox, ds, market)
                        if source == "csv"
                        else feeds.ADAPTERS[source](
                            call, ds, market, symbols, start, end, cache
                        )
                    )
                    batch = []
                    seen = set()
                    for n, row in enumerate(incoming):
                        if n and n % 2000 == 0:
                            with cfg.db() as db:
                                guard(db, task, progress)
                        key, business, sid, body = normalize(ds, market, row)
                        if (
                            symbols
                            and sid not in symbols
                            or not str(start) <= business <= str(end)
                        ):
                            continue
                        if key in seen or len(seen) >= 100000:
                            raise ValueError("invalid_batch")
                        seen.add(key)
                        batch.append({"k": key, "d": business, "s": sid, "b": body})
                    if not batch:
                        raise ValueError("no_data")
                except Stopped:
                    stopped = True
                    item["error"] = "scope_changed"
                    break
                except Exception as exc:  # noqa: BLE001 -- 隔离适配器失败，绝不记录外部正文
                    # 不将外部正文、凭据或本地路径放入日志。
                    attempt["error"] = item["error"] = (
                        str(exc)
                        if isinstance(exc, (ValueError, SourceError))
                        and str(exc)
                        in {
                            "unverified_source",
                            "rate_limited",
                            "no_data",
                            "missing_file",
                            "invalid_batch",
                            "missing_date",
                            "identity",
                            "missing_field",
                            "invalid_bar",
                            "incomplete",
                        }
                        else "network_error"
                        if isinstance(exc, httpx.HTTPError)
                        else "invalid_response"
                    )
                    if item["error"] == "identity" or (
                        isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code in (401, 403)
                    ):
                        break
                    continue
                try:
                    with cfg.db() as db:
                        guard(db, task, progress)
                        written = (
                            store_daily(db, task, market, source, batch)
                            if ds == "日线"
                            else store(db, task, ds, market, source, batch)
                        )
                        guard(db, task, progress)
                except Stopped:
                    stopped = True
                    item["error"] = "scope_changed"
                    break
                item.update(received=len(batch), written=written)
                item.pop("error", None)
                break
            if stopped:
                break
    failures = sum("error" in r for r in results)
    state = (
        "succeeded"
        if not failures
        else "failed"
        if failures == len(results) and not any(r["written"] for r in results)
        else "partial"
    )
    with cfg.db() as db:
        if sync.heartbeat(db, task, 100):
            db.execute(
                "UPDATE job SET state=%s,result=%s,finished_at=now(),lease_until=NULL WHERE id=%s",
                (state, Jsonb(results), task["id"]),
            )
            audit(db, "collection_" + state)
