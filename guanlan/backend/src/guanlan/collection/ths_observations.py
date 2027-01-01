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


def stock_industry(call, symbol: str) -> dict:
    """从 F10 行业对比页读取原始层级。二级行可缺失，路径冲突时拒收。"""
    if not re.fullmatch(r"(SH|SZ)\.[0-9]{6}", symbol):
        raise ValueError("identity")
    code = symbol[3:]
    response = call(
        f"https://basic.10jqka.com.cn/{code}/field.html",
        headers={"User-Agent": "Guanlan/1.0"},
    )
    page = BeautifulSoup(response.content, "html.parser")
    if not page.title or f"({code})" not in page.title.get_text():
        raise ValueError("identity")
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
