"""同花顺免费页面的观测值。没有交易时间的页面只能按采集日查询。"""

import re

from bs4 import BeautifulSoup


def stock_concepts(call, symbol: str, directory: dict[str, str]) -> dict:
    """校验证券身份，读取完整 title，保留同花顺目录内唯一精确匹配的代码。"""
    market, code = symbol.split(".")
    if market not in ("SH", "SZ") or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("identity")
    response = call(
        f"https://stockpage.10jqka.com.cn/{code}/index/",
        headers={"User-Agent": "Guanlan/1.0"},
    )
    page = BeautifulSoup(response.content, "html.parser")
    if not page.title or f"({code})" not in page.title.get_text():
        raise ValueError("identity")
    label = page.find("dt", string=re.compile(r"^\s*涉及概念[：:]?\s*$"))
    value = label.find_next_sibling("dd") if label else None
    raw = value.get("title", "").strip() if value else ""
    names = list(dict.fromkeys(s.strip() for s in raw.split("，") if s.strip()))
    if not names or any(
        s in ("-", "--") or "�" in s or "..." in s or "…" in s for s in names
    ):
        raise ValueError("incomplete")
    return {
        "股票代码": code,
        "涉及概念": raw,
        "概念映射": [{"name": name, "code": directory.get(name)} for name in names],
    }


def industry_leaders(page: BeautifulSoup) -> dict[str, str]:
    """首页可能只列部分行业。按表头及行业代码提取明确标注的领涨股。"""
    result = {}
    for table in page.select("table"):
        fields = [x.get_text(strip=True) for x in table.select("thead th")]
        if "板块" not in fields or "领涨股" not in fields:
            continue
        for row in table.select("tbody tr"):
            cells = row.select("td")
            if len(cells) != len(fields):
                continue
            board = cells[fields.index("板块")].select_one("a[href]")
            match = (
                re.search(r"/thshy/detail/code/(\d{6})/", board["href"])
                if board
                else None
            )
            if match:
                result[match[1]] = cells[fields.index("领涨股")].get_text(strip=True)
    return result


def snapshot(page: BeautifulSoup, code: str, quote: str, leader: str | None) -> dict:
    """只投影详情页原值。涨幅排名保存分母，不当作热度，净额使用亿元。"""
    result = {"详情代码": code, "指数代码": quote, "领涨股": leader}
    for label in page.select("dt"):
        name = label.get_text(strip=True)
        dd = label.find_next_sibling("dd")
        if not dd:
            continue
        if name == "涨跌家数":
            for selector, key in (
                (".arr-rise-s", "上涨家数"),
                (".arr-fall-s", "下跌家数"),
            ):
                cell = dd.select_one(selector)
                if cell and cell.get_text(strip=True).isdigit():
                    result[key] = cell.get_text(strip=True)
        elif name in (
            "板块涨幅",
            "涨幅排名",
            "资金净流入(亿)",
            "成交额(亿)",
            "成交量(万手)",
        ):
            result[name] = dd.get_text(strip=True)
    rank = re.fullmatch(r"(\d+)/(\d+)", result.get("涨幅排名", ""))
    if not rank or not 0 < int(rank[1]) <= int(rank[2]):
        raise ValueError("incomplete")
    return result
