"""公开数据采集。区分来源观测、公告时间与报告期，保留 SDK 原字段和数值单位。"""

import calendar
import json
import os
import re
import select
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta

from ..market.windows import ZONE
from .catalog import SCHEMA
from .public_catalog import DATASETS, DEFAULTS


def sdk(call: Callable, name: str, params: list[dict]) -> Iterator[tuple[int, dict]]:
    """逐行读取隔离进程；每次 HTTP 申请都按任务授权与限速，取消或超时回收子进程。"""
    cmd = [sys.executable, "-m", "guanlan.collection.public_worker"]
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        in {
            "PATH",
            "LANG",
            "PYTHONPATH",
            "SSL_CERT_FILE",
            "REQUESTS_CA_BUNDLE",
            "HOME",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "https_proxy",
            "http_proxy",
            "no_proxy",
        }
    }
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
    ) as proc:
        try:
            proc.stdin.write((json.dumps([name, params]) + "\n").encode())
            proc.stdin.flush()
            pending = b""
            while True:
                if b"\n" not in pending:
                    if not select.select([proc.stdout], [], [], 23)[0]:
                        raise TimeoutError
                    block = os.read(proc.stdout.fileno(), 65536)
                    if not block or len(pending) > 4000000:
                        raise ValueError("invalid_response")
                    pending += block
                    continue
                raw, pending = pending.split(b"\n", 1)
                msg = json.loads(raw)
                if msg == "done":
                    return
                if msg == "network_error":
                    raise ConnectionError
                if msg == "rate_limited":
                    raise ValueError("rate_limited")
                if msg == "gate":
                    call(None)
                    proc.stdin.write(b"ok\n")
                    proc.stdin.flush()
                else:
                    yield msg
        finally:
            if proc.poll() is None:
                proc.kill()


def requests_for(
    name: str, symbols: list[str], start: date, end: date, targets: dict
) -> Iterator[tuple[str, date, dict]]:
    """按自选或配置的板块、指数、基金、转债展开，日期参数不采用 SDK 示例日期。"""
    scope = DATASETS[name].scope

    def fmt(d: date) -> str:
        return d.strftime("%Y%m%d")

    if scope == "daily":
        # 仅取最近工作日，避免首跑逐日展开十年两融明细。
        day = end - timedelta(days=max(0, end.weekday() - 4))
        if day >= start:
            yield name, day, {"date": fmt(day)}
        return
    if scope == "quarter":
        for year in range(start.year, end.year + 1):
            for month in (3, 6, 9, 12):
                d = date(year, month, calendar.monthrange(year, month)[1])
                if start <= d <= end:
                    yield name, d, {"date": fmt(d)}
        return
    subjects = (
        symbols if scope == "stock" else targets.get(scope, DEFAULTS.get(scope, [name]))
    )
    for subject in subjects:
        kw = {}
        if scope == "stock":
            kw["symbol"] = subject.split(".")[1]
        elif scope in DEFAULTS:
            kw["symbol"] = subject
        if scope == "fund":
            for year in range(start.year, end.year + 1):
                yield subject, end, dict(kw, date=str(year))
            continue
        if name in ("行业日线", "概念日线", "互联互通机构统计"):
            kw.update(start_date=fmt(start), end_date=fmt(end))
        if name == "港股分钟":
            kw.update(
                period="5", start_date=f"{start} 09:00:00", end_date=f"{end} 16:10:00"
            )
        if name == "盘前分钟":
            kw.update(start_time="09:15:00", end_time="09:25:00")
        if name == "个股投票":
            kw["indicator"] = "股票"
        if name == "港股盈利预测":
            kw["indicator"] = "综合盈利预测"
        yield subject, end, kw


def business_day(field: str, raw: str) -> date:
    """月报和季报按期末定位，来源没有日期时由调用方明确指定观测日。"""
    if re.fullmatch(r"\d{13}", raw):
        return datetime.fromtimestamp(int(raw) / 1000, ZONE).date()
    parts = re.findall(r"\d+", raw)
    if field in ("月份", "季度"):
        year = int(parts[0][:4])
        month = int(parts[0][4:6] or parts[1])
        if field == "季度" and month <= 4 and "季度" in raw:
            month *= 3
        return date(year, month, calendar.monthrange(year, month)[1])
    return date.fromisoformat(raw[:10].replace("/", "-"))


def map_row(name: str, subject: str, observed: date, row: dict) -> dict:
    """构造稳定业务键并投影常用列；不猜测来源金额、占比或复权方式。"""
    spec = DATASETS[name]
    if not any(k in row for k in spec.columns):
        raise ValueError("missing_field")
    day = observed if spec.day == "-" else business_day(spec.day, str(row[spec.day]))
    dimension = spec.dimension
    if dimension == "*":
        key = (
            next(iter(row.values()))
            if name == "港股盈利预测"
            else json.dumps(row, sort_keys=True, ensure_ascii=False)
        )
    elif dimension == "-":
        key = subject
    else:
        key = row.get(dimension)
    if key is None or not str(key).strip():
        raise ValueError("missing_field")
    if name == "沪市互动问答":
        key = f"{row['问题时间']} {key}"
    result = {
        "trade_date": str(day),
        "subject": subject,
        "record_id": str(key),
        "original": row,
    }
    if spec.scope == "stock":
        if (
            row.get("股票代码")
            and str(row["股票代码"]).zfill(6) != subject.split(".")[1]
        ):
            raise ValueError("identity")
        result["security_id"] = subject
    for field, (column, unit, rule) in SCHEMA[name]["fields"].items():
        if rule != "来源原值" or row.get(column) is None:
            continue
        value = str(row[column]).strip()
        if unit == "十进制":
            value = value.replace(",", "").removesuffix("%")
        result[field] = value
    return result


def notices(call: Callable) -> Iterator[dict]:
    """参考 Qlib 的中证公告检索，保存调样公告索引，不从公告日推断调样生效日。"""
    url = "https://www.csindex.com.cn/csindex-home/search/search-content"
    for page in range(1, 101):
        doc = call(
            url,
            params={
                "lang": "cn",
                "searchInput": "关于调整沪深300",
                "pageNum": page,
                "pageSize": 50,
                "sortField": "date",
                "dateRange": "all",
                "contentType": "announcement",
            },
        ).json()
        for item in doc["data"]:
            yield {
                "id": item["id"],
                "标题": item["title"],
                "公告日期": item.get("publishDate")
                or item.get("date")
                or item.get("publishTime"),
                "公告": item,
            }
        if page * 50 >= int(doc["total"]):
            return
    raise ValueError("incomplete")


def extract(
    call: Callable,
    name: str,
    market: str,
    symbols: list[str],
    start: date,
    end: date,
    cache: dict,
) -> Iterator[dict]:
    """只提交确有返回的业务日，过期任务不得把当前快照倒签到过去。"""
    spec = DATASETS[name]
    if spec.scope == "notice":
        for row in notices(call):
            yield map_row(name, name, end, row)
        return
    if (
        spec.day == "-"
        and spec.scope not in ("daily", "quarter")
        and end != datetime.now(ZONE).date()
    ):
        raise ValueError("invalid_period")
    jobs = list(requests_for(name, symbols, start, end, cache.get("targets", {})))
    if not jobs:
        return
    for i, row in sdk(call, name, [kw for _, _, kw in jobs]):
        subject, day, _ = jobs[i]
        yield map_row(name, subject, day, row)
