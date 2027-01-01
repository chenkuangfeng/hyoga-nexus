"""同花顺免费页面的观测值。没有交易时间的页面只能按采集日查询。"""

import re

from bs4 import BeautifulSoup


def _f10(call, symbol: str, section: str) -> BeautifulSoup:
    """按证券代码校验 F10 页面，拒绝重定向后的非目标正文。"""
    if not re.fullmatch(r"(SH|SZ|BJ)\.[0-9]{6}", symbol):
        raise ValueError("identity")
    code = symbol[3:]
    response = call(
        f"https://basic.10jqka.com.cn/{code}/{section}.html",
        headers={"User-Agent": "Guanlan/1.0"},
    )
    page = BeautifulSoup(response.content, "html.parser")
    if not page.title or f"({code})" not in page.title.get_text():
        raise ValueError("identity")
    return page


def stock_concepts(call, symbol: str) -> dict:
    """交叉核对 F10 常规及其他概念表和概念对比列表。cid 为详情代码，clid 是指数代码。"""
    page = _f10(call, symbol, "concept")
    codes = {}
    for link in page.select("ul.otherList a.J_popLink"):
        name = link.get("tag", "").strip()
        code = link.get("cid", "")
        if (
            not name
            or name != link.get_text(strip=True)
            or name in codes
            or code in codes.values()
            or not re.fullmatch(r"[0-9]{6}", code)
            or any(t in name for t in ("�", "...", "…"))
        ):
            raise ValueError("identity")
        codes[name] = code
    items = {}
    for table in page.select("table.gnContent"):
        headers = [h.get_text(strip=True) for h in table.select("thead th")]
        if headers[:2] != ["序号", "概念名称"]:
            raise ValueError("incomplete")
        for pos, tr in enumerate(table.select("tbody > tr:not(.extend_content)"), 1):
            cells = tr.find_all("td", recursive=False)
            if len(cells) != len(headers) or cells[0].get_text(strip=True) != str(pos):
                raise ValueError("incomplete")
            cell = cells[1]
            name = cell.get_text(strip=True)
            if (
                name not in codes
                or name in items
                or cell.get("cid", codes[name]) != codes[name]
            ):
                raise ValueError("identity")
            items[name] = {
                "name": name,
                "code": codes[name],
                "quote_code": cell.get("clid"),
            }
    if not items or items.keys() != codes.keys():
        raise ValueError("incomplete")
    return {
        "股票代码": symbol[3:],
        "涉及概念": "，".join(items),
        "概念映射": list(items.values()),
        "来源页面": "F10概念题材",
    }


def stock_industry(call, symbol: str) -> dict:
    """从 F10 行业对比页读取原始层级。二级行可缺失，路径冲突时拒收。"""
    page = _f10(call, symbol, "field")
    paths = {}
    for node in page.select("p.threecate"):
        match = re.fullmatch(
            r"([二三])级行业分类[：:]\s*(.*?)\s*（共\s*\d+\s*家）",
            node.get_text(" ", strip=True),
        )
        if not match:
            raise ValueError("incomplete")
        levels = 3 if match[1] == "三" else 2
        parts = [s.strip() for s in match[2].split("--")]
        if (
            levels in paths
            or len(parts) != levels
            or any(not s or "�" in s or s == "-" for s in parts)
        ):
            raise ValueError("incomplete")
        paths[levels] = parts
    path = paths.get(3) or paths.get(2)
    if not path or paths.get(2, path[:2]) != path[:2]:
        raise ValueError("incomplete")
    return {
        "一级行业": path[0],
        "二级行业": path[1],
        "三级行业": path[2] if len(path) == 3 else None,
    }
