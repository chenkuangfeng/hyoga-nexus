"""同花顺公开板块详情与年度指数。目录代码、行情代码和东财代码不可互换。"""

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal

import httpx
from bs4 import BeautifulSoup

from ..market.windows import ZONE
from . import public
from .public_catalog import DATASETS, DEFAULTS

ROOT = "https://q.10jqka.com.cn/"
KINDS = {"industry": ("thshy", "881121"), "concept": ("gn", "308760")}
PREFIX = "同花顺 · "


def _html(call, path, referer, *, paging=False):
    headers = {"User-Agent": "Guanlan/1.0", "Referer": ROOT + referer}
    if paging:
        headers["X-Requested-With"] = "XMLHttpRequest"
    response = call(ROOT + path, headers=headers)
    if not response.content:
        raise ValueError("no_data")
    return BeautifulSoup(response.content.decode("gb18030", "replace"), "html.parser")


def _directory(call, kind, cache):
    """导航仅代表公开列出的板块，不以行情排行榜补充或猜测同名代码。"""
    saved = cache.setdefault("ths_navigation", {})
    if kind not in saved:
        path, seed = KINDS[kind]
        page = _html(call, f"{path}/detail/code/{seed}/", path + "/")
        names = {}
        for link in page.select(".cate_inner a"):
            match = re.fullmatch(
                rf"https?://q\.10jqka\.com\.cn/{path}/detail/code/(\d{{6}})/",
                link.get("href", ""),
            )
            name = link.get_text(strip=True)
            if (
                not match
                or not name
                or "�" in name
                or name in names
                or match[1] in names.values()
            ):
                raise ValueError("identity")
            names[name] = match[1]
        if seed not in names.values():
            raise ValueError("incomplete")
        saved[kind] = names
        cache.setdefault("ths_seeds", {})[kind] = page
    return saved[kind]


def _detail(call, kind, name, cache):
    path, seed = KINDS[kind]
    code = _directory(call, kind, cache).get(name)
    if not code:
        raise ValueError("no_data")
    address = f"{path}/detail/code/{code}/"
    page = (
        cache["ths_seeds"][kind] if code == seed else _html(call, address, path + "/")
    )
    header = page.select_one(".board-hq h3")
    ticker = page.select_one("#clid")
    quote = ticker.get("value", "") if ticker else ""
    if (
        not header
        or not re.fullmatch(r"\d{6}", quote)
        or list(header.stripped_strings) != [name, quote]
    ):
        raise ValueError("identity")
    if kind == "industry" and code != quote:
        raise ValueError("identity")
    return page, code, quote


def _members(call, kind, name, cache):
    """按公开分页核对页码、序号、证券及前后总页数，最后一页完成后才返回。"""
    first, code, _ = _detail(call, kind, name, cache)
    path = KINDS[kind][0]
    info = first.select_one(".page_info")
    match = re.fullmatch(r"1/(\d+)", info.get_text(strip=True) if info else "1/1")
    if not match or not 1 <= int(match[1]) <= 500:
        raise ValueError("incomplete")
    pages = int(match[1])
    records = {}
    for index in range(1, pages + 1):
        page = first
        if index > 1:
            page = _html(
                call,
                f"{path}/detail/field/199112/order/desc/page/{index}/ajax/1/code/{code}",
                f"{path}/detail/code/{code}/",
                paging=True,
            )
            info = page.select_one(".page_info")
            if not info or info.get_text(strip=True) != f"{index}/{pages}":
                raise ValueError("incomplete")
        rows = page.select(".m-pager-table tbody tr")
        if (
            not 1 <= len(rows) <= 20
            or (index < pages and len(rows) != 20)
            or (not info and len(rows) == 20)
        ):
            raise ValueError("incomplete")
        for row in rows:
            fields = [td.get_text(strip=True) for td in row.select("td")]
            if len(fields) < 5 or fields[0] != str(len(records) + 1):
                raise ValueError("incomplete")
            _, symbol, title, price, change = fields[:5]
            if not re.fullmatch(r"\d{6}", symbol) or symbol in records or not title:
                raise ValueError("identity")
            records[symbol] = {
                "代码": symbol,
                "名称": title,
                "最新价": price,
                "涨跌幅": change,
                "板块代码": code,
            }
    return records.values()


def missing_years(start, end, observed, calendar):
    """只跳过能逐日确认已收或休市的年份，日历未知时保守补查。"""
    return {
        day.year
        for offset in range((end - start).days + 1)
        if (day := start + timedelta(days=offset)) not in observed
        and calendar.get(day) is not False
    }


def _history(call, kind, name, start, end, cache):
    """按实际指数代码和年份校验响应，禁止执行返回的脚本。"""
    _, code, quote = _detail(call, kind, name, cache)
    previous = None
    for year in range(start.year, end.year + 1):
        if "ths_years" in cache and year not in cache["ths_years"]:
            previous = None
            continue
        try:
            response = call(
                f"https://d.10jqka.com.cn/v4/line/bk_{quote}/01/{year}.js",
                headers={"User-Agent": "Guanlan/1.0", "Referer": ROOT},
            )
        except httpx.HTTPStatusError as exc:
            # 年初尚未开市、指数设立前可能没有年度文件，不生成空行情。
            if exc.response.status_code == 404 and (
                previous is None or year == end.year
            ):
                continue
            raise
        frame = re.fullmatch(
            rf"quotebridge_v4_line_bk_{quote}_01_{year}\((.*)\);?",
            response.text.strip(),
            re.DOTALL,
        )
        if not frame:
            raise ValueError("identity")
        for line in json.loads(frame[1])["data"].rstrip(";").split(";"):
            values = line.split(",")
            if len(values) < 7:
                raise ValueError("incomplete")
            day = datetime.strptime(values[0], "%Y%m%d").date()
            if day.year != year or (previous and day <= previous[0]):
                raise ValueError("identity")
            close = Decimal(values[4])
            if start <= day <= end:
                row = dict(
                    zip(
                        ("开盘", "最高", "最低", "收盘", "成交量", "成交额"),
                        values[1:7],
                        strict=True,
                    )
                )
                row.update(日期=str(day), 板块代码=code, 指数代码=quote)
                if previous and previous[1]:
                    row["涨跌幅"] = str(round((close / previous[1] - 1) * 100, 4))
                yield row
            previous = day, close


def extract(call, ds, start, end, cache):
    """仅在明确选择同花顺时使用，成员按观测日保存，指数按实际交易日保存。"""
    if ds == "板块目录":
        for kind in KINDS:
            for name, code in _directory(call, kind, cache).items():
                yield {
                    "group_id": "THS." + code,
                    "valid_from": str(end),
                    "taxonomy": "ths",
                    "group_type": kind,
                    "name": name,
                }
        return
    kind = DATASETS[ds].scope
    snapshot = ds.endswith("成员")
    if snapshot and end != datetime.now(ZONE).date():
        raise ValueError("invalid_period")
    for name in cache.get("targets", {}).get(kind, DEFAULTS[kind]):
        rows = (
            _members(call, kind, name, cache)
            if snapshot
            else _history(call, kind, name, start, end, cache)
        )
        for row in rows:
            yield public.map_row(ds, PREFIX + name, end, row)
