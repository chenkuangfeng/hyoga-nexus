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

from ..market.windows import ZONE
from . import feeds_ext, hongkong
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
    if ds in ("文件", "风险事件"):
        yield from feeds_ext.cninfo_ext(call, ds, market, symbols, start, end, cache)
        return
    column = "hke" if market == "HK" else "szse"
    base = "https://www.cninfo.com.cn/new/"
    if column not in cache:
        cache[column] = call(base + f"data/{column}_stock.json").json()["stockList"]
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
        while True:
            result = call(
                base + "hisAnnouncement/query",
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
            if not rows and len(seen) < total:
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
                yield {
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
            if len(seen) >= total:
                break
            page += 1


def tencent(call, ds, market, symbols, start, end, cache):
    """读取逐证券快照，港股成交量单位与沪深京分开，原始量不强行换算。"""
    for symbol in symbols:
        key = symbol.lower().replace(".", "")
        text = call("https://qt.gtimg.cn/q=" + key).content.decode("gb18030")
        if not text.startswith(f'v_{key}="'):
            raise ValueError("identity")
        parts = text.split('"')[1].split("~")
        if parts[2] != key[2:]:
            raise ValueError("identity")
        stamp = datetime.strptime(
            parts[30], "%Y/%m/%d %H:%M:%S" if market == "HK" else "%Y%m%d%H%M%S"
        ).replace(tzinfo=ZONE)
        if ds == "交易状态":
            yield {
                "security_id": symbol,
                "trade_date": str(stamp.date()),
                "suspended": parts[40] == "S",
                "limit_up": parts[47],
                "limit_down": parts[48],
                "source_status": parts[40],
            }
        else:
            def _opt(idx: int):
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

            yield {
                "security_id": symbol,
                "quote_at": stamp.isoformat(),
                "last": parts[3],
                "prev_close": parts[4],
                "open": parts[5],
                "high": parts[33],
                "low": parts[34],
                "raw_volume": parts[6],
                "status": parts[40],
                "name": _opt(1),
                "change": _opt(31),
                "change_pct": ratio(_opt(32)),
                "volume": vol_shares,
                "amount": amt_yuan,
                "turnover": ratio(_opt(38)),
                "pe_ttm": _opt(39),
                "amplitude": ratio(_opt(43)),
                "pb": _opt(46),
            }


POOLS = {
    "涨停": ("getTopicZTPool", "fbt:asc"),
    "昨日涨停": ("getYesterdayZTPool", "zs:desc"),
    "强势": ("getTopicQSPool", "zdp:desc"),
    "次新": ("getTopicCXPooll", "ods:asc"),
    "炸板": ("getTopicZBPool", "fbt:asc"),
    "跌停": ("getTopicDTPool", "fund:asc"),
}


def pools(call, market, end, cache):
    """日快照只取指定交易日，按市场拆分同一份公共响应，禁止用今天补历史。"""
    for label, (path, sort) in POOLS.items():
        if path not in cache:
            result = call(
                "https://push2ex.eastmoney.com/" + path,
                params={
                    "dpt": "wz.ztzt",
                    "Pageindex": 0,
                    "pagesize": 10000,
                    "sort": sort,
                    "date": end.strftime("%Y%m%d"),
                },
            ).json()["data"]
            if (
                result is None
                or len(result["pool"]) >= 10000
                or int(result.get("tc", len(result["pool"]))) > len(result["pool"])
            ):
                raise ValueError("incomplete")
            cache[path] = result["pool"]
        for item in cache[path]:
            code = item["c"]
            exchange = (
                "SH"
                if code.startswith("6")
                else "SZ"
                if code.startswith(("0", "3"))
                else "BJ"
            )
            if exchange != market:
                continue
            yield {
                "security_id": market + "." + code,
                "pool": label,
                "trade_date": str(end),
                "price": str(Decimal(str(item["p"])) / 1000),
                "change_pct": ratio(item.get("zdp")),
                "turnover": ratio(item.get("hs")),
                "amount": item.get("amount"),
                "industry": item.get("hybk"),
                "streak": item.get("lbc"),
                "break_count": item.get("zbc"),
                "seal_amount": item.get("fund"),
                "raw_pool": item,
            }


EASTMONEY_EXT = {
    "板块目录",
    "互联互通资格",
    "指数",
    "市场汇总",
    "席位",
    "热榜",
    "南向汇总",
    "宏观发布",
    "股本",
    "两融",
    "南向持股",
    "估值",
    "指标",
    "预告快报",
    "分部经营",
    "回购",
    "股东机构",
    "研报预测",
    "股份解禁",
    "股份质押",
    "股东增减持",
}


def eastmoney(call, ds, market, symbols, start, end, cache):
    """行情与分档资金读取原始列；数据中心报表严格按页读取。"""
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
        if ds == "大宗交易":
            where += "(SECURITY_TYPE_WEB=1)"
        if code:
            where += f'(SECURITY_CODE="{code}")'
        page = 1
        trade_counts = {}
        while True:
            data = call(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params={
                    "reportName": {
                        "股东户数": "RPT_HOLDERNUM_DET",
                        "龙虎榜": "RPT_DAILYBILLBOARD_DETAILSNEW",
                        "大宗交易": "RPT_DATA_BLOCKTRADE",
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
                else:
                    if not row["SECUCODE"].endswith("." + market):
                        continue
                    sid = market + "." + row["SECURITY_CODE"]
                    if ds == "大宗交易":
                        values = {
                            "security_id": sid,
                            "trade_date": day(row[col]),
                            "price": row["DEAL_PRICE"],
                            "shares": row["DEAL_VOLUME"],
                            "amount": row["DEAL_AMT"],
                            "buyer": row.get("BUYER_NAME"),
                            "seller": row.get("SELLER_NAME"),
                        }
                        key = json.dumps(values, sort_keys=True)
                        trade_counts[key] = trade_counts.get(key, 0) + 1
                        yield {**values, "trade_id": key + "#" + str(trade_counts[key])}
                        continue
                    reason = row["EXPLANATION"]
                    yield {
                        "security_id": sid,
                        "trade_date": day(row[col]),
                        "event_id": f"{sid}/{day(row[col])}/{reason}",
                        "reason": reason,
                        "close": row["CLOSE_PRICE"],
                        "change_pct": ratio(row["CHANGE_RATE"]),
                        "turnover": ratio(row["TURNOVERRATE"]),
                        "buy": row["BILLBOARD_BUY_AMT"],
                        "sell": row["BILLBOARD_SELL_AMT"],
                        "net": row["BILLBOARD_NET_AMT"],
                        "amount": row["ACCUM_AMOUNT"],
                    }
            if page >= int(data["pages"]):
                break
            page += 1


ACCOUNTS = {
    "营业收入": "revenue",
    "营业成本": "cost",
    "营业利润": "operating_profit",
    "净利润": "net_income",
    "基本每股收益": "basic_eps",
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


def sina(call, ds, market, symbols, start, end, cache):
    """新浪五分钟线仅读取 JSONP 数据段，不执行脚本。三表独立保留披露日。"""
    for symbol in symbols:
        key = symbol.lower().replace(".", "")
        base = "https://quotes.sina.cn/cn/api/"
        if ds == "分钟":
            text = call(
                base + "jsonp_v2.php/=/CN_MarketDataService.getKLineData",
                params={"symbol": key, "scale": 5, "ma": "no", "datalen": 1970},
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
    """同花顺财务矩阵按报告期转行，列数不符时拒绝整批。"""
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
    for symbol in symbols or [""]:
        call(None)
        query = json.dumps([ds, market, symbol, str(start), str(end)])
        proc = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("bao_worker.py"))],
            input=query,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        yield from json.loads(proc.stdout)


ADAPTERS = {
    "tencent": tencent,
    "cninfo": cninfo,
    "eastmoney": eastmoney,
    "sina": sina,
    "ths": ths,
    "baostock": baostock,
    "chinamoney": feeds_ext.chinamoney,
}
