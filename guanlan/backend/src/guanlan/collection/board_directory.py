"""东方财富行业与概念目录。只有两类均解析完成后，才允许切换到页面目录。"""

import re
from html import unescape

import httpx

PAGE = "https://data.eastmoney.com/bkzj/"
GROUPS = (("industry", "m:90+t:2+f:!50"), ("concept", "m:90+t:3+f:!50"))


def parse_page(text: str) -> list[tuple[str, str, str]]:
    """核对资金页选择器的分类顺序、完整容器及唯一代码，排除地域板块。"""
    section = text.partition('class="bkselectorpop"')[2]
    tabs = re.search(r'<ul class="pop_slider">(.*?)</ul>', section, re.DOTALL)
    if not tabs or re.findall(r"<li[^>]*>\s*([^<]+?)\s*</li>", tabs[1]) != ["行业", "概念", "地域"]:
        raise ValueError("invalid_response")
    blocks = re.findall(r'<div class="pop-cont"[^>]*>(.*?)</div>', section, re.DOTALL)
    if len(blocks) != 3:
        raise ValueError("incomplete")
    rows = []
    codes = set()
    for (kind, _), block in zip(GROUPS, blocks[:2], strict=True):
        names = set()
        links = re.findall(r'<a href="/bkzj/(BK[0-9]{4,6})\.html">([^<]+)</a>', block)
        if not links or len(links) != block.count("<a "):
            raise ValueError("incomplete")
        for code, raw in links:
            name = unescape(raw).strip()
            if not name or code in codes or name in names:
                raise ValueError("identity")
            codes.add(code)
            names.add(name)
            rows.append((kind, code, name))
    return rows


def fetch(call, market_rows, end, cache):
    """在连接中断或超时时整批回退。限流、拒绝访问、授权变化和取消直接向上传递。"""
    if "em_board_directory" not in cache:
        try:
            rows = [
                (kind, str(row["f12"]), row["f14"])
                for kind, fs in GROUPS
                for row in market_rows(call, "17.push2.eastmoney.com", fs, "f12,f14")
            ]
        except (httpx.NetworkError, httpx.RemoteProtocolError, httpx.TimeoutException):
            rows = parse_page(call(PAGE).text)
        cache["em_board_directory"] = rows
    for kind, code, name in cache["em_board_directory"]:
        yield {"group_id": code, "valid_from": str(end), "taxonomy": "eastmoney",
               "group_type": kind, "name": name}


def codes(db, kind, end):
    """仅采用截止日前最新东财目录。名称不唯一、代码格式异常时不猜测映射。"""
    rows = db.execute(
        """SELECT name, min(group_id) AS code FROM board_catalog
           WHERE taxonomy='eastmoney' AND group_type=%s AND business_date=(
             SELECT max(business_date) FROM board_catalog WHERE taxonomy='eastmoney'
             AND group_type=%s AND business_date<=%s)
           GROUP BY name HAVING count(DISTINCT group_id)=1""",
        (kind, kind, end),
    )
    return {r["name"]: r["code"] for r in rows if re.fullmatch(r"BK[0-9]{4,6}", r["code"])}
