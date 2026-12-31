"""备用板块行情和成员。源名称进入主体键，避免不同分类体系互相覆盖。"""

import json
import re
from datetime import datetime

from ..market.windows import ZONE
from . import public
from .public_catalog import DATASETS, DEFAULTS

PREFIXES = {
    "行业日线": "同花顺 · ",
    "概念日线": "同花顺 · ",
    "行业成员": "新浪 · ",
    "概念成员": "新浪 · ",
}


def subjects(name, plan):
    """按当前计划展开可见的原始和带来源的主体，不扩大选定名称。"""
    if name not in DATASETS or plan["source"] == "csv":
        return None
    if name in plan.get("all_boards", []) or (plan.get("all_members") and name in ("行业成员", "概念成员")):
        return None
    scope = DATASETS[name].scope
    names = plan.get("targets", {}).get(scope, DEFAULTS.get(scope))
    if name not in PREFIXES or plan["source"] == "akshare":
        return names
    alternative = [PREFIXES[name] + n for n in names]
    # 自动采集已固定东财，历史其他来源仍以带前缀的独立名称供浏览。
    return names + alternative if plan["source"] == "auto" else alternative


def history(call, name, start, end, cache):
    """同花顺独立指数，按真实日期投影，不转换为东财指数点位。"""
    jobs = list(public.requests_for(name, [], start, end, cache.get("targets", {})))
    for index, row in public.sdk(call, "ths:" + name, [kw for _, _, kw in jobs]):
        subject = PREFIXES[name] + jobs[index][0]
        record = {
            **row,
            **{key: row[key + "价"] for key in ("开盘", "最高", "最低", "收盘")},
        }
        fact = public.map_row(name, subject, end, record)
        if str(start) <= fact["trade_date"] <= str(end):
            yield fact


def members(call, name, end, cache):
    """只接受新浪目录中的精确同名项目，检查每个主体总量及重复证券。"""
    if end != datetime.now(ZONE).date():
        raise ValueError("invalid_period")
    scope = DATASETS[name].scope
    kind = "class" if scope == "concept" else "industry"
    text = call(
        "https://money.finance.sina.com.cn/q/view/newFLJK.php", params={"param": kind}
    ).content.decode("gb18030")
    directory = json.loads(text[text.index("{") :])
    nodes = {}
    for node, raw in directory.items():
        label = raw.split(",")[1]
        if label in nodes:
            nodes[label] = None
        elif re.fullmatch(r"[A-Za-z0-9_]+", node):
            nodes[label] = node
    base = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center."
    for target in cache.get("targets", {}).get(scope, DEFAULTS[scope]):
        node = nodes.get(target)
        if not node:
            raise ValueError("no_data")
        count = int(call(base + "getHQNodeStockCount", params={"node": node}).json())
        if not 0 < count <= 10000:
            raise ValueError("incomplete")
        seen = set()
        for page in range(1, (count + 79) // 80 + 1):
            rows = call(
                base + "getHQNodeData",
                params={
                    "node": node,
                    "page": page,
                    "num": 80,
                    "sort": "symbol",
                    "asc": 1,
                    "symbol": "",
                    "_s_r_a": "page",
                },
            ).json()
            for row in rows:
                code = row["code"]
                if (
                    not re.fullmatch(r"[0-9]{6}", code)
                    or code in seen
                    or row["symbol"] not in {m + code for m in ("sh", "sz", "bj")}
                ):
                    raise ValueError("identity")
                seen.add(code)
                yield public.map_row(
                    name,
                    PREFIXES[name] + target,
                    end,
                    {
                        "代码": code,
                        "名称": row["name"],
                        "最新价": row.get("trade"),
                        "涨跌幅": row.get("changepercent"),
                        "来源记录": row,
                    },
                )
        if len(seen) != count:
            raise ValueError("incomplete")
