"""同花顺即时资金榜公开首页。完整校验后才允许替换当天的页面。"""

import re

from bs4 import BeautifulSoup

from .public_catalog import THS_FLOWS

_HEADER = (
    "序号",
    "行业",
    "行业指数",
    "涨跌幅",
    "流入资金(亿)",
    "流出资金(亿)",
    "净额(亿)",
    "公司家数",
    "领涨股",
    "涨跌幅",
    "当前价(元)",
)


def _code(cell, prefix):
    """只接受指向预期板块类别或个股页的链接。"""
    link = cell.select_one("a[href]")
    match = link and re.fullmatch(
        r"https?://" + re.escape(prefix) + r"([0-9]{6})/", link["href"]
    )
    if not match:
        raise ValueError("identity")
    return match[1]


def first_page(call, ds):
    """读取即时页的 50 行原值，拒绝错页、断行、重复板块和表头变化。"""
    path, kind = {
        "同花顺行业资金首页": ("hyzjl", "thshy"),
        "同花顺概念资金首页": ("gnzjl", "gn"),
    }[ds]
    response = call(
        f"https://data.10jqka.com.cn/funds/{path}/",
        headers={"User-Agent": "Guanlan/1.0", "Referer": "https://data.10jqka.com.cn/"},
    )
    page = BeautifulSoup(response.content.decode("gb18030", "replace"), "html.parser")
    current = page.select_one(".cur.J-board-item")
    info = page.select_one(".page_info")
    table = page.select_one("table.J-ajax-table")
    if not current or current.get_text(strip=True) != "即时" or not table or not info:
        raise ValueError("incomplete")
    number = info.get_text(strip=True)
    if (
        not re.fullmatch(r"1/[1-9][0-9]*", number)
        or tuple(c.get_text(strip=True) for c in table.select("thead th")) != _HEADER
    ):
        raise ValueError("incomplete")
    rows = {}
    for position, tr in enumerate(table.select("tbody tr"), 1):
        cells = tr.select("td")
        values = [c.get_text(strip=True) for c in cells]
        if (
            len(values) != len(_HEADER)
            or values[0] != str(position)
            or not values[1]
            or "�" in "".join(values)
        ):
            raise ValueError("incomplete")
        code = _code(cells[1], f"q.10jqka.com.cn/{kind}/detail/code/")
        if code in rows:
            raise ValueError("identity")
        leader = (
            None
            if values[8] in ("", "--", "-")
            else _code(cells[8], "stockpage.10jqka.com.cn/")
        )
        # 净额保留页面值。流入和流出分别取整后相减会有误差。
        data = (code, values[1], values[0], number, *values[2:9], leader, *values[9:])
        rows[code] = dict(zip(THS_FLOWS[ds].columns, data, strict=True))
    if len(rows) != 50:
        raise ValueError("incomplete")
    return list(rows.values())
