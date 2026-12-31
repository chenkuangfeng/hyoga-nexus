"""供应商只读探测。使用固定公开样本，不访问用户清单，不写市场事实。"""

from datetime import datetime, timedelta
from subprocess import TimeoutExpired

import httpx
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from ..collection import feeds, licensed, tushare
from ..market import SourceError
from ..market.pacing import cooldown, reserve
from ..market.providers import tencent
from ..market.quality import normalize
from ..market.routing import retry_seconds
from ..market.windows import ZONE, cutoff
from .sources import allowed

SAMPLES = {
    **dict.fromkeys(licensed.NAMES, "日线"),
    "akshare": "个股新闻",
    "csindex": "中证调样公告",
    "tencent": "日线",
    "eastmoney": "日线",
    "baostock": "日历",
    "exchange_calendars": "日历",
    "cninfo": "证券",
    "chinamoney": "汇率",
    "sina": "利润表",
    "ths": "利润表",
}


def probe(db, provider, cfg):
    """每源仅一次样本请求，iFinD 另需一次令牌兑换。正缓存五分钟，负缓存一分钟，429 沿用共享冷却。"""
    from ..collection import engine

    if provider not in SAMPLES:
        raise HTTPException(422, "invalid_input")
    if not allowed(db, provider, SAMPLES[provider]):
        raise HTTPException(409, "source_disabled")
    cached = db.execute(
        """SELECT result FROM research_probe WHERE provider=%s
          AND checked_at+CASE WHEN result->>'status'='ok' THEN interval '5 minutes'
          ELSE interval '1 minute' END>clock_timestamp()""",
        (provider,),
    ).fetchone()
    if cached:
        return {**cached["result"], "cached": True}
    ds = SAMPLES[provider]
    symbol = "SH.600519"
    end = cutoff(datetime.now(ZONE))
    start = end - timedelta(days=9)
    result = {"dataset": ds, "status": "no_data", "cached": False, "market": "SH"}
    try:
        if not reserve(db, provider, 50 if provider == "tushare_pro" else 60):
            return {**result, "status": "waiting"}
        with httpx.Client(timeout=8, follow_redirects=False) as client:
            cache = {}
            if provider in licensed.NAMES:
                try:
                    cache.update(provider=provider, token=licensed.credential(db, cfg, provider))
                except ValueError as exc:
                    raise SourceError(str(exc)) from None
            remaining = 2 if provider == "ifind" else 1

            def call(url, **kwargs):
                nonlocal remaining
                if not remaining:
                    raise ValueError("probe_budget")
                remaining -= 1
                if url:
                    return client.request(
                        "POST" if "data" in kwargs or "json" in kwargs else "GET", url, **kwargs
                    ).raise_for_status()

            if provider == "tencent":
                raw = tencent.primary(client, symbol, start, end)
                page = normalize(raw, provider, symbol, start, end)
                result.update(status="ok", sample_day=page.rows[-1]["day"])
            else:
                rows = feeds.ADAPTERS[provider](
                    call,
                    ds,
                    "SH",
                    [symbol] if ds not in ("日历", "汇率", "中证调样公告") else [],
                    start,
                    end,
                    cache,
                )
                for row in rows:
                    _, day, sid, _ = engine.normalize(ds, "SH", row)
                    if ds not in ("日历", "汇率", "中证调样公告") and sid != symbol:
                        raise ValueError("identity")
                    if ds == "日线" and not str(start) <= day <= str(end):
                        continue
                    result.update(status="ok", sample_day=day)
                    break
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        result["status"] = "denied" if status in (401, 403) else "http_error"
        if status == 429:
            cooldown(
                db, provider, retry_seconds(exc.response.headers.get("Retry-After"))
            )
            result["status"] = "rate_limited"
    except (httpx.HTTPError, TimeoutExpired):
        result["status"] = "network_error"
    except SourceError as exc:
        result["status"] = str(exc)
    except tushare.Limited as exc:
        cooldown(db, provider, exc.seconds)
        result["status"] = "rate_limited"
    except ValueError as exc:
        result["status"] = str(exc) if str(exc) in {"credential_invalid", "source_rejected"} else "invalid_response"
    except Exception:  # noqa: BLE001 -- 不将第三方响应或进程输出写入审计
        result["status"] = "invalid_response"
    db.execute(
        """INSERT INTO research_probe VALUES(%s,clock_timestamp(),%s)
        ON CONFLICT(provider) DO UPDATE SET checked_at=excluded.checked_at,result=excluded.result""",
        (provider, Jsonb(result)),
    )
    return result
