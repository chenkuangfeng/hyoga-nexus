"""从同一份字段字典读取业务键和单位，按来源及市场限制调度能力。"""

import csv
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from ..service import TaskScope

GROUPS = {
    "realtime": "行情快照 分钟 热榜 市场汇总 汇率 交易时段状态 盘口档位 逐笔成交 集合竞价",
    "reference": "证券 日历 交易状态 股本 板块目录 历史成分 代码沿革 交易规则 交易费用 成分变更 互联互通资格",
    "prices": "日线 指数 复权因子 分钟",
    "flows": "六类池 龙虎榜 席位 资金分档 两融 南向汇总 南向持股 沽空 大宗交易",
    "reports": "估值 指数估值 财报头 财报原项 利润表 资产负债表 现金流量表 指标 预告快报 分部经营",
    "events": "公司行动 事件索引 回购 股东机构 研报预测 调研 文件 股东户数 股份解禁 股份质押 股东增减持 风险事件",
    "macro": "利率曲线 宏观发布",
}
OWNER = {ds: code for code, names in GROUPS.items() for ds in names.split()}
OWNERS: dict[str, set[str]] = {}
for _code, _names in GROUPS.items():
    for _ds in _names.split():
        OWNERS.setdefault(_ds, set()).add(_code)
SOURCES = {
    "auto": "自动择源",
    "tencent": "腾讯",
    "eastmoney": "东方财富",
    "sina": "新浪",
    "ths": "同花顺",
    "baostock": "BaoStock",
    "cninfo": "巨潮资讯",
    "chinamoney": "外汇交易中心",
    "csv": "本地 CSV",
}
STOCK = "SH SZ"
ASHARE = "SH SZ BJ"
ALL = "SH SZ BJ HK"
STATEMENTS = {"利润表": "benefit", "资产负债表": "debt", "现金流量表": "cash"}
FEEDS = {
    "cninfo": {
        "证券": ALL,
        "事件索引": ALL,
        "调研": ALL,
        "文件": ALL,
        "风险事件": ALL,
    },
    "tencent": {"日线": ALL, "行情快照": ALL, "交易状态": ASHARE},
    "eastmoney": {
        **dict.fromkeys([*STATEMENTS, "财报头", "财报原项", "公司行动"], "HK"),
        "日线": "SH SZ HK",
        "指数": "SH SZ HK",
        "股本": ASHARE,
        "板块目录": STOCK,
        "互联互通资格": "SH SZ HK",
        "市场汇总": ALL,
        "六类池": ASHARE,
        "龙虎榜": STOCK,
        "席位": STOCK,
        "热榜": ASHARE,
        "资金分档": STOCK,
        "两融": STOCK,
        "南向汇总": "HK",
        "南向持股": "HK",
        "大宗交易": STOCK,
        "估值": ASHARE,
        "指标": ASHARE,
        "预告快报": ASHARE,
        "分部经营": ASHARE,
        "回购": ASHARE,
        "股东机构": ASHARE,
        "研报预测": ASHARE,
        "股东户数": STOCK,
        "股份解禁": ASHARE,
        "股份质押": ASHARE,
        "股东增减持": ASHARE,
        "利率曲线": STOCK,
        "宏观发布": STOCK,
    },
    "sina": {"分钟": STOCK, **dict.fromkeys(STATEMENTS, STOCK)},
    "ths": dict.fromkeys(STATEMENTS, STOCK),
    "baostock": dict.fromkeys(
        ["日历", "日线", "估值", "复权因子", "交易状态", "证券"], STOCK
    ),
    "chinamoney": {"汇率": "SH SZ HK"},
}
PUBLIC = {
    "证券",
    "日历",
    "板块目录",
    "互联互通资格",
    "指数",
    "市场汇总",
    "龙虎榜",
    "席位",
    "六类池",
    "热榜",
    "南向汇总",
    "大宗交易",
    "利率曲线",
    "汇率",
    "宏观发布",
}


def dictionary():
    """发行包内置字典，源码运行时直接读取文档原件。"""
    path = Path(__file__).with_name("fields.csv")
    if not path.exists():
        path = Path(__file__).resolve().parents[4] / "docs/design/collection-fields.csv"
    result = {}
    with path.open(encoding="utf-8-sig") as stream:
        for _, ds, market, _, _, _, key, field, name, unit, rule in list(
            csv.reader(stream)
        )[1:]:
            item = result.setdefault(
                ds, {"keys": key.split(","), "market": market, "fields": {}}
            )
            item["fields"][field] = [name, unit, rule]
    if set(result) - {"溯源", "覆盖"} != set(OWNER):
        raise RuntimeError("collection_dictionary_mismatch")
    return result


SCHEMA = dictionary()


class Selection(TaskScope, extra="forbid"):
    """一次只选择一个来源；市场与代码留空时由「我的自选」与接口能力自动推导。"""

    source: str
    markets: list[Literal["SH", "SZ", "BJ", "HK"]] = Field(
        default_factory=list, max_length=4
    )
    datasets: list[str] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def check(self):
        if self.source not in SOURCES:
            raise ValueError("invalid_input")
        self.symbols = sorted(set(self.symbols))
        self.datasets = list(dict.fromkeys(self.datasets))
        self.markets = sorted(set(self.markets))
        if self.symbols and any(x in self.datasets for x in ("日历", "利率曲线")):
            raise ValueError("invalid_input")
        if self.markets and any(s.split(".")[0] not in self.markets for s in self.symbols):
            raise ValueError("invalid_input")
        for ds in self.datasets:
            if ds not in OWNER:
                raise ValueError("invalid_input")
            supported = set(markets(self.source, ds))
            if not supported:
                raise ValueError("invalid_input")
            if self.markets:
                if not set(self.markets) <= supported:
                    raise ValueError("invalid_input")
                if (
                    self.source != "csv"
                    and ds not in PUBLIC
                    and {s.split(".")[0] for s in self.symbols} != set(self.markets)
                ):
                    raise ValueError("invalid_input")
        return self


def markets(provider: str, ds: str) -> list[str]:
    """本地文件也按数据字典区分 A 股和港股特有项目。"""
    if provider == "auto":
        return sorted({m for p in FEEDS for m in markets(p, ds)})
    if provider == "csv":
        return {"A": "SH SZ BJ", "港": "HK"}.get(SCHEMA[ds]["market"], ALL).split()
    return FEEDS.get(provider, {}).get(ds, "").split()


def resolve_targets(
    selection: dict,
    watch_symbols: list[str],
    verified: str | None = None,
) -> list[tuple[str, str, list[str]]]:
    """将计划配置解析为实际执行的 (数据集, 市场, 证券列表) 切片。

    当配置未显式指定市场或代码时：
    - 公共/市场级数据集自动覆盖所选来源支持的市场（优先取已验收市场）；
    - 个股级数据集自动取「我的自选」中落在该数据集支持市场内的全部股票。
    """
    source = selection["source"]
    explicit_markets = selection.get("markets") or []
    explicit_symbols = selection.get("symbols") or []
    result: list[tuple[str, str, list[str]]] = []

    for ds in selection["datasets"]:
        if explicit_markets:
            for m in explicit_markets:
                syms = [s for s in explicit_symbols if s.startswith(m + ".")]
                result.append((ds, m, syms))
            continue

        supported = markets(source, ds)
        if ds in PUBLIC or source == "csv":
            if verified is not None:
                verified_mkts = [
                    m for m in supported if candidates(source, ds, m, verified)
                ]
                target_markets = verified_mkts or supported
            else:
                target_markets = supported
            for m in target_markets:
                result.append((ds, m, []))
        else:
            effective = explicit_symbols or watch_symbols
            watch_markets = sorted({s.split(".")[0] for s in effective})
            for m in watch_markets:
                if m in supported:
                    syms = [s for s in effective if s.startswith(m + ".")]
                    if syms:
                        result.append((ds, m, syms))
    return result


def approved(
    selection: dict,
    verified: str,
    watch_symbols: list[str] | None = None,
) -> bool:
    """每个线上接口需显式登记 source:dataset:market，禁止通配。"""
    source = selection["source"]
    explicit_markets = selection.get("markets") or []
    if explicit_markets:
        return all(
            candidates(source, ds, m, verified)
            for ds in selection["datasets"]
            for m in explicit_markets
        )

    watch_mkts = sorted({s.split(".")[0] for s in (watch_symbols or [])})
    for ds in selection["datasets"]:
        supported = markets(source, ds)
        if not supported:
            return False
        if ds not in PUBLIC and source != "csv" and watch_mkts:
            relevant = [m for m in watch_mkts if m in supported]
            check_markets = relevant or supported
        else:
            check_markets = supported
        if not any(candidates(source, ds, m, verified) for m in check_markets):
            return False
    return True


def candidates(source, ds, market, verified):
    """自动模式仅在同一子集和市场已验收的供应商间切换。"""
    if source == "csv":
        return ["csv"]
    return [
        p
        for p in FEEDS
        if source in ("auto", p)
        and market in markets(p, ds)
        and (
            p == "tencent"
            and ds == "日线"
            or f"{p}:{ds}:{market}" in verified.split(",")
        )
    ]
