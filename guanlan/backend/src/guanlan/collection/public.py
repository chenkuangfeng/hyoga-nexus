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
from .public_catalog import DATASETS, DEFAULTS, TABLES


def sdk(call: Callable, name: str, params: list[dict], *, directory=None) -> Iterator[tuple[int, dict]]:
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
            request = [name, params]
            if directory is not None:
                request.append(directory)
            proc.stdin.write((json.dumps(request) + "\n").encode())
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
                if isinstance(msg, dict) and directory is not None:
                    directory.update(msg["sse_directory"])
                    continue
                if msg == "done":
                    return
                if msg == "network_error":
                    raise ConnectionError
                if msg == "source_rejected":
                    raise ValueError("source_rejected")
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


RANGED = {"同花顺行业日线", "同花顺概念日线", "行业日线", "概念日线", "互联互通机构统计", "港股分钟"}


def observed_days(db, name: str, market: str, symbols: list, start: date, end: date, targets: dict) -> dict:
    """按目标读取实收日期。只对支持日期参数的入口裁剪历史，新增对象独立回填。"""
    scope = DATASETS[name].scope
    if name not in RANGED and scope not in ("fund", "quarter"):
        return {}
    subjects = symbols if scope == "stock" else targets.get(scope, DEFAULTS.get(scope, [name]))
    rows = db.facts(
        TABLES[name],
        f"""SELECT subject,array_agg(DISTINCT business_date) AS days FROM "{TABLES[name]}"
            WHERE market=%s AND subject=ANY(%s) AND business_date BETWEEN %s AND %s GROUP BY subject""",
        (market, subjects, start, end), symbols=symbols or None, lo=start, hi=end,
    )
    return {row["subject"]: set(row["days"]) for row in rows}


def _ranges(start, end, days, lookback, requested_from):
    """新增历史与尾部修订分别查询，避免为补历史重读已覆盖的中段。"""
    if not days:
        return [(start, end)]
    # 上市前、板块创建前可能长期无记录。请求边界仅用于避免重复拉空段，不能代替实收日期。
    first = min(min(days), requested_from or end)
    tail = max(start, max(days) - timedelta(days=lookback))
    if tail <= first:
        return [(start, end)]
    ranges = [(tail, end)]
    if first > start:
        ranges.insert(0, (start, first - timedelta(days=1)))
    return ranges


def requests_for(
    name: str, symbols: list[str], start: date, end: date, targets: dict, observed: dict | None = None,
    requested: dict | None = None, mode=None, revision=0,
) -> Iterator[tuple[str, date, dict]]:
    """按自选或配置的板块、指数、基金、转债展开，日期参数不采用 SDK 示例日期。"""
    scope = DATASETS[name].scope

    observed = observed or {}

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
                # 季末专题可能延后发布，缺期一直补查，最近两季保留修订。
                seen = observed.get(name, set())
                if mode == "incremental" and seen and d <= max(seen) - timedelta(days=revision):
                    continue
                if start <= d <= end and (d not in seen or (end - d).days < (revision if mode else 185)):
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
        days = observed.get(subject, set())
        if scope == "fund":
            for year in range(start.year, end.year + 1):
                # 年度查询内任一季度缺失都不能用其他季度代替。
                quarters = [date(year, m, calendar.monthrange(year, m)[1]) for m in (3, 6, 9, 12)]
                if mode:
                    tail = max(days, default=date.min) + timedelta(days=1-revision) if days else start
                    if not any(start <= d <= end and (d >= tail if mode == "incremental" else d not in days)
                               for d in quarters):
                        continue
                elif year < end.year - 1 and all(d in days for d in quarters):
                    continue
                yield subject, end, dict(kw, date=str(year))
            continue
        if name in RANGED:
            minute = name == "港股分钟"
            first = (requested or {}).get(subject)
            if mode and days:
                from .modes import windows
                intervals = windows(mode, start, end, min(min(days), first or end), max(days), revision)
            else:
                intervals = _ranges(start, end, days, 3 if minute else 7, first)
            for lo, hi in intervals:
                if minute:
                    params = dict(kw, period="5", start_date=f"{lo} 09:00:00", end_date=f"{hi} 16:10:00")
                else:
                    params = dict(kw, start_date=fmt(lo), end_date=fmt(hi))
                yield subject, hi, params
            continue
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


def _sse_time(raw: str) -> str:
    """只转换明确的年月日，无法确定年份的时间不推断为当年。"""
    if re.fullmatch(r"\d{4}年\d{1,2}月\d{1,2}日 \d{1,2}:\d{2}", raw):
        return datetime.strptime(raw, "%Y年%m月%d日 %H:%M").isoformat(timespec="minutes")
    return raw


def map_row(name: str, subject: str, observed: date, row: dict) -> dict:
    """构造稳定业务键并投影常用列；不猜测来源金额、占比或复权方式。"""
    spec = DATASETS[name]
    if not any(k in row for k in spec.columns):
        raise ValueError("missing_field")
    if name == "沪市互动问答":
        # 原始时间保留在 original 和业务键中，投影供按时点读取的研究页使用。
        asked = _sse_time(str(row["问题时间"]))
        day = business_day(spec.day, asked)
    else:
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
        if name == "沪市互动问答" and column == "回答时间":
            value = _sse_time(value)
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
                "标题": re.sub(r"</?b>", "", item.get("title") or item["headline"]),
                "公告日期": item.get("publishDate")
                or item.get("date")
                or item.get("publishTime")
                or item.get("itemDate"),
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
    jobs = list(requests_for(
        name, symbols, start, end, cache.get("targets", {}), cache.get("observed"), cache.get("requested"),
        cache.get("operation"), cache.get("revision", 0),
    ))
    if not jobs:
        if cache.get("operation") in ("incremental", "history"):
            cache["covered"] = cache["confirmed_empty"] = True
        return
    if name in {"北交所两融汇总", "北交所两融明细"}:
        # 日报可能晚于收盘发布。仅空表补查一次，不能把连接失败视作休市。
        subject, day, params = jobs[0]
        received = False
        for _, row in sdk(call, name, [params]):
            received = True
            yield map_row(name, subject, day, row)
        if received:
            return
        jobs = list(requests_for(name, symbols, start, day - timedelta(days=1), {}))
        if not jobs:
            return
    # 锁定版 SDK 每个新进程都会重新请求 72 页目录。仅在同一任务复用代码映射。
    options = {"directory": cache.setdefault("sse_directory", {})} if name == "沪市互动问答" else {}
    # 只替换出站参数，入库主体和查缺水位仍按计划中的名称关联。
    codes = cache.get("board_codes", {}).get(spec.scope, {})
    params = [dict(kw, symbol=codes[subject]) if subject in codes else kw for subject, _, kw in jobs]
    for i, row in sdk(call, name, params, **options):
        subject, day, params = jobs[i]
        # 未上会的申请没有业务日期，不能用抓取日替代，也不应丢弃整批历史。
        if name == "IPO审核进度" and row["上会日期"] is None and row.get("审核状态") == "未上会":
            continue
        mapped = map_row(name, subject, day, row)
        actual = date.fromisoformat(mapped["trade_date"])
        if not start <= actual <= end:
            continue
        if name in RANGED:
            lo = date.fromisoformat(params["start_date"].split()[0])
            if not lo <= actual <= day:
                continue
            starts = cache.setdefault("public_starts", {})
            starts[subject] = min(lo, starts.get(subject, lo))
        if spec.scope == "fund" and actual.year != int(params["date"]):
            continue
        yield mapped

def record_starts(db, name: str, market: str, starts: dict) -> None:
    """只记录有有效实收的目标请求起点。写入与该次数据提交共用事务。"""
    for subject, lo in sorted(starts.items()):
        db.execute(
            """INSERT INTO sync_cursor(dataset, market, symbol, requested_from)
               VALUES (%s,%s,%s,%s) ON CONFLICT (dataset, market, symbol)
               DO UPDATE SET requested_from=least(sync_cursor.requested_from,excluded.requested_from),
                             last_synced_at=clock_timestamp()""",
            (name,market,subject,lo),
        )
