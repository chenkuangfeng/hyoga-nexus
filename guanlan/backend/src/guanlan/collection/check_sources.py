"""限量核验已配数据集。输出固定样本的首行校验结果，不记录响应、凭据和个人清单。"""

import argparse
import csv
import sys
import time
from datetime import datetime, timedelta

import httpx

from ..config import Settings
from ..market.pacing import SourceError, cooldown, reserve
from ..market.providers import tencent
from ..market.quality import normalize as daily_page
from ..market.routing import retry_seconds
from ..market.windows import ZONE, cutoff
from ..research.sources import allowed
from . import engine, indicators, licensed
from .catalog import available_markets, candidates, is_market_wide
from .public_catalog import DEFAULTS
from .tet import Fetcher

SAMPLES = {"SH": "SH.600519", "SZ": "SZ.300059", "HK": "HK.00700", "BJ": "BJ.920001"}


class BudgetExceeded(Exception):
    """不能用未读完的分页判断来源无数据。"""


def sample(cfg, client, name, provider, market, rate, budget=12):
    """使用固定公开样本，默认最多十二次出站申请；命中首条合格数据即停止。"""
    end = cutoff(datetime.now(ZONE))
    start = end - timedelta(days=180)
    symbol = SAMPLES[market]
    symbols = [] if is_market_wide(provider, name) else [symbol]
    fetcher = Fetcher(engine.normalize)
    window = fetcher.transform_query(provider, name, market, symbols, start, end)
    remaining = budget

    def call(url, **kw):
        nonlocal remaining
        if not remaining:
            raise BudgetExceeded
        remaining -= 1
        while True:
            with cfg.db() as db:
                if not allowed(db, provider, name):
                    raise SourceError("source_disabled")
                if reserve(db, provider, rate):
                    break
            time.sleep(0.25)
        if url:
            method = "POST" if "data" in kw or "json" in kw else "GET"
            return client.request(method, url, **kw).raise_for_status()

    if provider == "local":
        with cfg.db() as db:
            rows = indicators.derive(db, window)
    elif provider == "tencent" and name == "日线":
        call(None)
        page = daily_page(
            tencent.primary(client, symbol, start, end), provider, symbol, start, end
        )
        return str(page.rows[-1]["day"])
    else:
        cache = {"targets": {k: v[:1] for k, v in DEFAULTS.items()}}
        rows = fetcher.extract_data(window, call, cfg.inbox, cache)
    for row in rows:
        fact = fetcher.transform_data(window, row)
        if fact:
            return fact.business
    return None


def main():
    """检查所有已配置的公开入口或命令行列出的数据集，CSV 输出逐源状态。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--budget", type=int, choices=range(1, 81), default=12, metavar="1..80"
    )
    parser.add_argument("datasets", nargs="*")
    args = parser.parse_args()
    cfg = Settings()
    with cfg.db() as db:
        plans = db.execute(
            "SELECT schedule_config FROM schedule_task ORDER BY code"
        ).fetchall()
    work = {}
    for row in plans:
        config = row["schedule_config"]
        plan = config.get("collection") or {}
        for name in plan.get("datasets", []):
            if args.datasets and name not in args.datasets:
                continue
            source = plan["source"]
            market = next(
                (m for m in SAMPLES if m in available_markets(source, name)), None
            )
            if market:
                for provider in candidates(source, name, market):
                    key = (name, provider, market)
                    work[key] = min(
                        work.get(key, 60), config.get("requests_per_minute", 60)
                    )
    out = csv.writer(sys.stdout)
    out.writerow(["数据集", "来源", "市场", "状态", "样本日期"])
    with httpx.Client(timeout=8) as client:
        for (name, provider, market), rate in work.items():
            day = None
            try:
                if provider in licensed.NAMES or provider == "csv":
                    status = "not_public"
                else:
                    day = sample(cfg, client, name, provider, market, rate, args.budget)
                    status = "ok" if day else "no_data"
            except BudgetExceeded:
                status = "budget"
            except Exception as exc:  # noqa: BLE001 -- 单个来源异常只输出脱敏错误码
                status = engine._adapter_error(exc)
                if (
                    isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code == 429
                ):
                    status = "rate_limited"
                if status == "rate_limited":
                    response = getattr(exc, "response", None)
                    with cfg.db() as db:
                        cooldown(
                            db,
                            provider,
                            retry_seconds(
                                response.headers.get("Retry-After")
                                if response is not None
                                else None
                            ),
                        )
            out.writerow([name, provider, market, status, day])
            sys.stdout.flush()


if __name__ == "__main__":
    main()
