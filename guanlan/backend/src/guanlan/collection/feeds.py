"""固定地址的采集协议。每次请求都经过调用者的租约、范围与限速检查。"""

import csv
import html
import json
import re
import subprocess
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

from ..market.providers.bse import quote_symbol
from ..market.windows import ZONE
from . import (
    bao_worker,
    boards,
    calendars,
    events,
    feeds_ext,
    hongkong,
    licensed,
    public,
)
from .catalog import STATEMENTS


def day(value):
    """接受源端紧凑或 ISO 日期，不以采集日补空值。"""
    return date.fromisoformat(str(value).split(" ")[0][:10].replace("/", "-")).isoformat()


def ratio(value):
    return None if value in (None, "", "-", "--") else str(Decimal(str(value)) / 100)


def files(root, ds, market):
    """读取固定目录中的 UTF-8 文件。文件名和字段均由服务端目录决定。"""
    path = Path(root) / f"{ds}-{market}.csv"
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing_file")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(
            reader.fieldnames
        ):
            raise ValueError("invalid_header")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("invalid_row")
            yield {k: v for k, v in row.items() if v != ""}


def cninfo(call, ds, market, symbols, start, end, cache):
    """先查交易所代码与机构映射，再按公告总数逐页拉取，不下载附件。"""
    headers = {"User-Agent": "Guanlan/1.0", "Referer": "https://www.cninfo.com.cn/"}
    column = "hke" if market == "HK" else "szse"
    base = "https://www.cninfo.com.cn/new/"
    if column not in cache:
        cache[column] = call(base + f"data/{column}_stock.json", headers=headers).json()["stockList"]
    directory = {}
    for row in cache[column]:
        code = row["code"]
        if row.get("category") != ("港股" if column == "hke" else "A股"):
            continue
        prefix = (
            "HK"
            if column == "hke"
            else "SH"
            if code.startswith("6")
            else "SZ"
            if code.startswith(("0", "3"))
            else "BJ"
        )
        if market == prefix:
            directory[f"{prefix}.{code}"] = row
    for symbol in symbols or sorted(directory):
        row = directory[symbol]
        code, org = row["code"], row["orgId"]
        if ds == "证券":
            # 名录只能证明观测当日的名称，不推断上市日。
            yield {
                "security_id": symbol,
                "code": code,
                "issuer_id": org,
                "name": row["zwjc"],
                "exchange": market,
                "valid_from": end.isoformat(),
                "observation_only": True,
            }
            continue
        page = 1
        seen = set()
        matched = False
        expected = None
        while True:
            result = call(
                base + "hisAnnouncement/query",
                headers=headers,
                data={
                    "pageNum": page,
                    "pageSize": 30,
                    "column": column,
                    "tabName": "relation" if ds == "调研" else "fulltext",
                    "stock": f"{code},{org}",
                    "seDate": f"{start}~{end}",
                    "isHLtitle": "false",
                },
            ).json()
            total = int(result["totalAnnouncement"])
            rows = result["announcements"] or []
            if expected is None:
                expected = total
            if total != expected or len(seen) + len(rows) > total or (
                not rows and (len(seen) < total or result.get("hasMore"))
            ):
                raise ValueError("incomplete")
            for item in rows:
                doc = str(item["announcementId"])
                if (
                    doc in seen
                    or item["secCode"] != code
                    or item.get("orgId", org) != org
                ):
                    raise ValueError("identity")
                seen.add(doc)
                stamp = datetime.fromtimestamp(
                    int(item["announcementTime"]) / 1000, ZONE
                )
                link = (
                    base
                    + "disclosure/detail?"
                    + urlencode(
                        {
                            "stockCode": code,
                            "announcementId": doc,
                            "orgId": org,
                            "announcementTime": stamp.date(),
                        }
                    )
                )
                attachment = item.get("adjunctUrl") or ""
                record = {
                    "security_id": symbol,
                    "document_id": doc,
                    "title": re.sub(
                        "<[^>]+>", "", html.unescape(item["announcementTitle"])
                    ),
                    "event_date": stamp.date().isoformat(),
                    "event_date_basis": "公告日",
                    "published_at": stamp.isoformat(),
                    "category": item.get("announcementType"),
                    "url": link,
                    "attachment_url": "https://static.cninfo.com.cn/" + attachment
                    if re.fullmatch(r"[\w/-]+\.pdf", attachment, re.IGNORECASE)
                    else None,
                }
                if ds in ("文件", "风险事件"):
                    record = feeds_ext.announcement(ds, record)
                    if record is None:
                        continue
                matched = True
                yield record
            if len(seen) == total:
                if result.get("hasMore"):
                    raise ValueError("incomplete")
                if len(symbols) == 1 and not matched and ds in ("调研", "风险事件"):
                    cache["confirmed_empty"] = True
                break
            page += 1


QUOTE_BATCH_SIZE = 50


def tencent(call, ds, market, symbols, start, end, cache):
    """行情按最多 50 只批量获取，按响应代码映射，缺项由任务层报告。"""
    size = QUOTE_BATCH_SIZE if ds in ("行情快照", "交易状态") and market != "HK" else 1
    for offset in range(0, len(symbols), size):
        # 同一批可能同时包含北交所新旧代码。按出站代码验明身份后分发给原请求。
        keys: dict[str, list[str]] = {}
        for sym in symbols[offset : offset + size]:
            key = quote_symbol(sym).lower().replace(".", "")
            keys.setdefault(key, []).append(sym)
        text = call("https://qt.gtimg.cn/q=" + ",".join(keys)).content.decode("gb18030")
        for line in text.splitlines():
            if not line.strip() or line.startswith("v_pv_none="):
                continue
            match = re.fullmatch(r'v_([a-z]+[0-9]+)="([^"]*)";?', line.strip())
            if not match or match[1] not in keys:
                raise ValueError("identity")
            key = match[1]
            targets = keys.pop(key)
            parts = match[2].split("~")
            if not match[2]:
                continue
            if len(parts) < 41 or parts[2] != key[2:]:
                raise ValueError("identity")
            for symbol in targets:
                yield _quote_row(parts, symbol, market, ds)


def _quote_row(parts, symbol, market, ds):
    """解析单股原始字段。沪深京流通市值和总市值由亿元转换为元。"""
    stamp = datetime.strptime(
        parts[30], "%Y/%m/%d %H:%M:%S" if market == "HK" else "%Y%m%d%H%M%S"
    ).replace(tzinfo=ZONE)
    if ds == "交易状态":
        return {
            "security_id": symbol,
            "trade_date": str(stamp.date()),
            "suspended": parts[40] == "S",
            "limit_up": parts[47],
            "limit_down": parts[48],
            "source_status": parts[40],
            "quote_name": parts[1].strip(),
        }
    else:

        def _opt(idx: int, parts=parts):
            return (
                parts[idx]
                if len(parts) > idx and parts[idx] not in ("", "-", "--")
                else None
            )

        raw_vol = _opt(6)
        is_hk = market == "HK"
        vol_shares = None
        if raw_vol is not None:
            try:
                vol_shares = str(Decimal(raw_vol) * (1 if is_hk else 100))
            except Exception:  # noqa: BLE001
                vol_shares = None
        raw_amt = _opt(37)
        amt_yuan = None
        if raw_amt is not None:
            try:
                amt_yuan = str(Decimal(raw_amt) * (1 if is_hk else 10000))
            except Exception:  # noqa: BLE001
                amt_yuan = None
        return {
            "security_id": symbol,
            "quote_at": stamp.isoformat(),
            "last": parts[3],
            "prev_close": parts[4],
            "open": parts[5],
            "high": parts[33],
            "low": parts[34],
            "status": parts[40],
            "name": _opt(1),
            "change": _opt(31),
            "change_pct": ratio(_opt(32)),
            "cum_volume": vol_shares,
            "cum_amount": amt_yuan,
            "turnover": ratio(_opt(38)),
            "pe_ttm": _opt(39),
            # 沪深京第 49 号字段为量比，港股布局不同。可选字段异常不丢弃整条行情。
            "volume_ratio": _opt(49) if not is_hk and re.fullmatch(
                r"[0-9]+(?:[.][0-9]+)?", _opt(49) or ""
            ) else None,
            "amplitude": ratio(_opt(43)),
            # 港股第 46 号字段为英文名称，不能作为数值写入。
            "pb": None if is_hk else _opt(46),
            **{
                field: str(Decimal(parts[idx]) * 100000000)
                for field, idx in (("float_cap", 44), ("market_cap", 45))
                if not is_hk
                and _opt(idx)
                and re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", parts[idx])
            },
        }


POOLS = {
    "涨停": ("getTopicZTPool", "fbt:asc"),
    "昨日涨停": ("getYesterdayZTPool", "zs:desc"),
    "强势": ("getTopicQSPool", "zdp:desc"),
    "次新": ("getTopicCXPooll", "ods:asc"),
    "炸板": ("getTopicZBPool", "fbt:asc"),
    "跌停": ("getTopicDTPool", "fund:asc"),
}


def _seal_time(day: date, raw) -> str | None:
    """当日封板时间是本地 HHMMSS，昨日池的时间不能套用查询日。"""
    if raw in (None, "", "-", "--", 0, "0"):
        return None
    clock = datetime.strptime(str(raw).zfill(6), "%H%M%S").time()
    return datetime.combine(day, clock, ZONE).isoformat()


def pools(call, market, end, cache):
    """核实六类池日期和行数。market 为空时一次返回各市场，由事务统一替换。"""
    requested = end.strftime("%Y%m%d")
    for label, (path, sort) in POOLS.items():
        key = (path, requested)
        if key not in cache:
            payload = call(
                "https://push2ex.eastmoney.com/" + path,
                params={
                    "ut": "7eea3edcaed734bea9cbfc24409ed989",
                    "dpt": "wz.ztzt", "Pageindex": 0, "pagesize": 10000,
                    "sort": sort, "date": requested,
                },
            ).json()
            result = payload.get("data") or {}
            rows = result.get("pool")
            if (
                payload.get("rc") != 0 or str(result.get("qdate")) != requested
                or not isinstance(rows, list) or len(rows) >= 10000
                or type(result.get("tc")) is not int or result["tc"] != len(rows)
            ):
                raise ValueError("incomplete")
            cache[key] = rows
        seen = set()
        for item in cache[key]:
            code = item.get("c")
            if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
                raise ValueError("identity")
            exchange = feeds_ext._market_prefix(code, "")
            if not exchange:
                raise ValueError("identity")
            if code in seen:
                raise ValueError("incomplete")
            seen.add(code)
            if market and exchange != market:
                continue
            price = Decimal(str(item["p"])) / 1000
            if not price.is_finite() or price <= 0:
                raise ValueError("invalid_bar")
            stats = item.get("zttj") or {}
            yield {
                "security_id": f"{exchange}.{code}", "pool": label, "trade_date": str(end),
                "price": str(price), "change_pct": ratio(item.get("zdp")),
                "turnover": ratio(item.get("hs")), "amount": item.get("amount"),
                "industry": item.get("hybk"), "streak": item.get("lbc"),
                "prev_streak": item.get("ylbc"), "break_count": item.get("zbc"),
                "seal_amount": item.get("fund"), "float_cap": item.get("ltsz"),
                "market_cap": item.get("zsz"),
                "first_seal": _seal_time(end, item.get("fbt")) if label in ("涨停", "炸板") else None,
                "last_seal": _seal_time(end, item.get("lbt")) if label == "涨停" else None,
                "limit_stats": f"{stats['days']}/{stats['ct']}" if "days" in stats and "ct" in stats else None,
                "raw_pool": item,
            }


EASTMONEY_EXT = {
    "板块目录",
    "互联互通资格",
    "指数",
    "市场汇总",
    "热榜",
    "热门题材榜",
    "题材龙头",
    "南向汇总",
    "宏观发布",
    "股本",
    "两融",
    "南向持股",
    "估值",
    "指标",
    "预告快报",
    "分部经营",
    "股东机构",
    "研报预测",
    "股份质押",
}


def _close_ratios(call, market: str, symbol: str, start: date, end: date):
    """用同股同日两种收盘价估算后复权比值，保留舍入误差与正式因子的区别。"""
    exchange = {"SH": 1, "SZ": 0}[market]
    code = symbol.split(".")[1]

    def closes(adjust: int) -> dict[str, Decimal]:
        data = call(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            params={
                "secid": f"{exchange}.{code}", "beg": start.strftime("%Y%m%d"),
                "end": end.strftime("%Y%m%d"), "klt": 101, "fqt": adjust, "lmt": 10000,
                "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53",
            },
        ).json()["data"]
        if data["code"] != code or int(data["market"]) != exchange:
            raise ValueError("identity")
        prices = {}
        for line in data["klines"]:
            fields = line.split(",")
            stamp = day(fields[0])
            if not str(start) <= stamp <= str(end):
                continue
            price = Decimal(fields[2])
            if stamp in prices or not price.is_finite() or price <= 0:
                raise ValueError("invalid_bar")
            prices[stamp] = price
        return prices

    raw = closes(0)
    adjusted = closes(2)
    if raw.keys() != adjusted.keys():
        raise ValueError("incomplete")
    for stamp, price in raw.items():
        yield {
            "security_id": symbol, "trade_date": stamp, "base_date": str(end),
            "method": "back_close_ratio", "factor": str(adjusted[stamp] / price),
            "dividend_policy": "东财后复权收盘价比值（估算）",
        }


def eastmoney(call, ds, market, symbols, start, end, cache):
    """行情与分档资金读取原始列；数据中心报表严格按页读取。"""
    if ds == "复权因子":
        for symbol in symbols:
            yield from _close_ratios(call, market, symbol, start, end)
        return
    if ds in events.REPORTS:
        if ds in events.STOCK_FILTERS:
            for stock in symbols:
                yield from events.collect(call, ds, [market], start, end, stock)
        else:
            yield from events.collect(call, ds, [market], start, end)
        return
    if ds in EASTMONEY_EXT:
        yield from feeds_ext.eastmoney_ext(call, ds, market, symbols, start, end, cache)
        return
    if market == "HK" and ds != "日线":
        for symbol in symbols:
            yield from hongkong.collect(call, ds, symbol, start, end, cache)
        return
    if ds == "六类池":
        yield from pools(call, market, end, cache)
        return
    for symbol in symbols or [None]:
        code = symbol.split(".")[1] if symbol else ""
        if ds in ("日线", "资金分档"):
            hist = ds == "日线"
            key = "kline" if hist else "fflow/daykline"
            exchange = {"SH": 1, "SZ": 0, "HK": 116}[market]
            host = (
                "33.push2his.eastmoney.com"
                if market == "HK"
                else "push2his.eastmoney.com"
            )
            result = call(
                "https://" + host + "/api/qt/stock/" + key + "/get",
                params={
                    "secid": f"{exchange}.{code}",
                    "beg": start.strftime("%Y%m%d"),
                    "end": end.strftime("%Y%m%d"),
                    "klt": 101,
                    "fqt": 0,
                    "lmt": 0 if not hist else 10000,
                    "fields1": "f1,f2,f3,f4,f5,f6",
                    "fields2": ",".join(
                        f"f{i}" for i in range(51, 66 if not hist else 62)
                    ),
                },
            ).json()["data"]
            if result["code"] != code or int(result["market"]) != exchange:
                raise ValueError("identity")
            for line in result["klines"]:
                p = line.split(",")
                if hist:
                    raw_vol = p[5]
                    is_hk = market == "HK"
                    vol_val = (
                        str(Decimal(str(raw_vol)) * (1 if is_hk else 100))
                        if raw_vol not in (None, "", "-", "--")
                        else None
                    )
                    yield {
                        "security_id": symbol,
                        "trade_date": day(p[0]),
                        "adjust": "none",
                        "open": p[1],
                        "close": p[2],
                        "high": p[3],
                        "low": p[4],
                        "raw_volume": raw_vol,
                        "volume_unit": "share" if is_hk else "lot_100",
                        "volume": vol_val,
                        "amount": p[6],
                        "amplitude": ratio(p[7]),
                        "change_pct": ratio(p[8]),
                        "change": p[9],
                        "turnover": ratio(p[10]),
                    }
                else:
                    for i, bucket in enumerate(
                        ("主力", "小单", "中单", "大单", "超大单"), 1
                    ):
                        yield {
                            "security_id": symbol,
                            "trade_date": day(p[0]),
                            "bucket": bucket,
                            "net": p[i],
                            "net_ratio": ratio(p[i + 5]),
                        }
            continue
        holders = ds == "股东户数"
        col = "END_DATE" if holders else "TRADE_DATE"
        where = f"({col}>='{start}')({col}<='{end}')"
        if code:
            where += f'(SECURITY_CODE="{code}")'
        page = 1
        while True:
            data = call(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params={
                    "reportName": {
                        "股东户数": "RPT_HOLDERNUM_DET",
                        "利率曲线": "RPTA_WEB_RATE",
                    }[ds],
                    "columns": "ALL",
                    "filter": where,
                    "pageNumber": page,
                    "pageSize": 500,
                    "sortColumns": col,
                    "sortTypes": "-1",
                    "source": "WEB",
                    "client": "WEB",
                },
            ).json()["result"]
            if data is None:
                raise ValueError("no_data")
            for row in data["data"]:
                if ds == "利率曲线":
                    for field in ["LPR1Y", "LPR5Y"]:
                        if row.get(field) is not None:
                            yield {
                                "curve_id": "CN_LPR",
                                "trade_date": day(row[col]),
                                "tenor": field[3:],
                                "yield_rate": ratio(row[field]),
                            }
                    continue
                if holders:
                    if row["SECURITY_CODE"] != code:
                        raise ValueError("identity")
                    yield {
                        "security_id": symbol,
                        "as_of_date": day(row[col]),
                        "holders": row["HOLDER_NUM"],
                        "avg_shares": row.get("AVG_HOLD_NUM"),
                        "filing_date": row.get("HOLD_NOTICE_DATE"),
                    }
            if page >= int(data["pages"]):
                break
            page += 1


ACCOUNTS = {
    "营业收入": "revenue",
    "营业成本": "cost",
    "营业利润": "operating_profit",
    "净利润": "net_income",
    "归属于母公司股东的净利润": "parent_profit",
    "归属于上市公司股东的净利润": "parent_profit",
    "扣除非经常性损益后的归属于母公司股东的净利润": "adjusted_profit",
    "归属于上市公司股东的扣除非经常性损益的净利润": "adjusted_profit",
    "基本每股收益": "basic_eps",
    "所有者权益合计": "equity",
    "股东权益合计": "equity",
    "所有者权益(或股东权益)合计": "equity",
    "流动资产合计": "current_assets",
    "流动负债合计": "current_liabilities",
    "商誉": "goodwill",
    "留存收益": "retained_earnings",
    "息税前利润": "ebit",
    "短期借款": "short_debt",
    "长期借款": "long_debt",
    "长期有息负债": "long_term_debt",
    "企业自由现金流": "fcff",
    "购建固定资产、无形资产和其他长期资产支付的现金": "capex",
    "资产总计": "assets",
    "负债合计": "liabilities",
    "货币资金": "cash",
    "存货": "inventory",
    "经营活动产生的现金流量净额": "operating",
    "投资活动产生的现金流量净额": "investing",
    "筹资活动产生的现金流量净额": "financing",
}


def statement(symbol, period, pairs, **metadata):
    """保留原始科目与原单位，避免将不同报表结构中的同名科目错误合并。"""
    items = list(pairs)
    if not items:
        raise ValueError("empty_report")
    result = dict(
        security_id=symbol,
        report_id=f"{symbol}/{day(period)}",
        report_period=day(period),
        raw_items=items,
        **metadata,
    )
    for name, value in items:
        if name in ACCOUNTS and value not in ("--", "-", None, ""):
            result.setdefault(ACCOUNTS[name], value)
    return result


def _sina_quotes(call, symbols, *, depth=False):
    """按响应变量核对沪深代码，成交量为股、成交额为元，空记录留给缺项检查。"""
    codes = {s.lower().replace(".", ""): s for s in symbols}
    if not codes:
        return
    response = call("https://hq.sinajs.cn/list=" + ",".join(codes),
                    headers={"Referer": "https://finance.sina.com.cn/"})
    for line in response.content.decode("gb18030").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'var hq_str_([a-z]{2}[0-9]{6})="([^"]*)";?', line.strip())
        if not match or match[1] not in codes:
            raise ValueError("identity")
        symbol = codes.pop(match[1])
        if not match[2]:
            continue
        fields = match[2].split(",")
        stamp = datetime.fromisoformat(fields[30] + "T" + fields[31]).replace(tzinfo=ZONE)
        if depth:
            for side, offset in (("buy", 10), ("sell", 20)):
                for level in range(5):
                    volume, price = fields[offset + 2*level:offset + 2*level + 2]
                    for suffix, value in (("", price), ("_vol", volume)):
                        yield public.map_row("盘口快照", symbol, stamp.date(), {
                            "item": f"{side}_{level+1}{suffix}", "value": value, "报价时间": stamp.isoformat(),
                        })
            continue
        if Decimal(fields[3]) <= 0:
            continue
        yield {
            "security_id": symbol, "quote_at": stamp.isoformat(), "name": fields[0],
            "open": fields[1], "prev_close": fields[2], "last": fields[3],
            "high": fields[4], "low": fields[5], "cum_volume": fields[8], "cum_amount": fields[9],
        }


def sina(call, ds, market, symbols, start, end, cache):
    """沪深快照与不复权日线备用入口。JSONP 只解析数组，三表独立保留披露日。"""
    if ds in ("行业成员", "概念成员"):
        yield from boards.members(call, ds, end, cache)
        return
    if ds in ("行情快照", "盘口快照"):
        yield from _sina_quotes(call, symbols, depth=ds == "盘口快照")
        return
    for symbol in symbols:
        key = symbol.lower().replace(".", "")
        base = "https://quotes.sina.cn/cn/api/"
        if ds == "日线":
            # 接口只能按最新 N 条返回，达到上限且未覆盖起点不能推进历史水位。
            length = min(1970, max(2, (datetime.now(ZONE).date() - start).days + 2))
            text = call(
                base + "jsonp_v2.php/=/CN_MarketDataService.getKLineData",
                params={"symbol": key, "scale": 240, "ma": "no", "datalen": length},
            ).text
            rows = json.loads(text.split("=(", 1)[1].split(");", 1)[0])
            if len(rows) >= 1970 and min(day(r["day"]) for r in rows) > str(start):
                raise ValueError("incomplete")
            for row in rows:
                trade_day = day(row["day"])
                if str(start) <= trade_day <= str(end):
                    yield dict(security_id=symbol, trade_date=trade_day, adjust="none",
                               volume_unit="share", raw_volume=row["volume"],
                               **{k: row[k] for k in ("open", "high", "low", "close", "volume")})
            continue
        if ds == "分钟":
            # 新浪只返回最近 N 根。按请求起点到实际今天估算，留足每天 48 根及集合竞价。
            days = max(1, (datetime.now(ZONE).date() - start).days + 1)
            text = call(
                base + "jsonp_v2.php/=/CN_MarketDataService.getKLineData",
                params={"symbol": key, "scale": 5, "ma": "no", "datalen": min(1970, 50 * days)},
            ).text
            for row in json.loads(text.split("=(", 1)[1].split(");", 1)[0]):
                stamp = datetime.fromisoformat(row["day"]).replace(tzinfo=ZONE)
                yield dict(
                    security_id=symbol,
                    interval="5m",
                    end_at=stamp.isoformat(),
                    **{k: row[k] for k in ("open", "high", "low", "close", "volume")},
                )
            continue
        data = call(
            base + "openapi.php/CompanyFinanceService.getFinanceReport2022",
            params={
                "paperCode": key,
                "source": {"利润表": "lrb", "资产负债表": "fzb", "现金流量表": "llb"}[
                    ds
                ],
                "type": 0,
                "page": 1,
                "num": 1000,
            },
        ).json()["result"]["data"]
        for period, report in data["report_list"].items():
            yield statement(
                symbol,
                period,
                ((i["item_title"], i["item_value"]) for i in report["data"]),
                filing_date=report.get("publish_date"),
                currency=report.get("rCurrency"),
                report_type=report.get("rType"),
            )


def ths(call, ds, market, symbols, start, end, cache):
    """同花顺板块按独立主体保存，财务矩阵按报告期转行。"""
    from .public_catalog import THS_DATASETS

    if ds in THS_DATASETS:
        from . import ths_boards

        yield from ths_boards.extract(call, ds, start, end, cache, symbols)
        return
    for symbol in symbols:
        code = symbol.split(".")[1]
        data = json.loads(
            call(
                f"https://basic.10jqka.com.cn/api/stock/finance/{code}_{STATEMENTS[ds]}.json"
            ).json()["flashData"]
        )
        titles = [t[0] if isinstance(t, list) else t for t in data["title"]]
        for period, *values in zip(*data["report"], strict=True):
            yield statement(symbol, period, zip(titles[1:], values, strict=True))


def baostock(call, ds, market, symbols, start, end, cache):
    """隔离 SDK 全局登录态，超时终止子进程。每个查询固定函数与参数。"""
    targets = bao_worker.MEMBERS if ds == "历史成分" else symbols or [""]
    for symbol in targets:
        call(None)
        query = json.dumps([ds, market, symbol, str(start), str(end)])
        args = [sys.executable, "-I", str(Path(__file__).with_name("bao_worker.py"))]
        if ds in ("证券", "全市场交易状态") and cache.get("heartbeat"):
            # 全量名录可能超过单次租期，等待期间响应停止并保证回收子进程。
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as child:
                try:
                    for step in range(9):
                        try:
                            out, err = child.communicate(query if not step else None, timeout=5)
                            proc = subprocess.CompletedProcess(args, child.returncode, out, err)
                            break
                        except subprocess.TimeoutExpired:
                            if step == 8:
                                raise
                            cache["heartbeat"]()
                finally:
                    if child.poll() is None:
                        child.kill()
        else:
            proc = subprocess.run(args, input=query, capture_output=True, text=True,
                                  timeout=15, check=False)
        # 子进程识别到证券错配时保留错误类型，阻止自动切源。
        if proc.returncode == 42:
            raise ValueError("identity")
        if proc.returncode == 43:
            raise ValueError("incomplete")
        proc.check_returncode()
        yield from json.loads(proc.stdout)


ADAPTERS = {
    **dict.fromkeys(licensed.NAMES, licensed.daily),
    "akshare": public.extract,
    "csindex": public.extract,
    "tencent": tencent,
    "cninfo": cninfo,
    "eastmoney": eastmoney,
    "sina": sina,
    "ths": ths,
    "baostock": baostock,
    "exchange_calendars": calendars.exchange_days,
    "chinamoney": feeds_ext.chinamoney,
}
