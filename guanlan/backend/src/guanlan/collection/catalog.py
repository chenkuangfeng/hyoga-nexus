"""从同一份字段字典读取业务键和单位，按来源及市场限制调度能力。"""

import csv
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from ..service import TaskScope

GROUPS = {
    "reference": "证券 日历 交易状态 股本 板块目录 历史成分 代码沿革 交易规则 交易费用 成分变更 互联互通资格",
    "prices": "日线 指数 复权因子 分钟 交易时段状态 行情快照 盘口档位 逐笔成交 集合竞价",
    "flows": "市场汇总 六类池 龙虎榜 席位 热榜 资金分档 两融 南向汇总 南向持股 沽空 大宗交易",
    "reports": "估值 指数估值 财报头 财报原项 利润表 资产负债表 现金流量表 指标 预告快报 分部经营",
    "events": "公司行动 事件索引 回购 股东机构 研报预测 调研 文件 股东户数 股份解禁 股份质押 股东增减持 风险事件",
    "macro": "汇率 利率曲线 宏观发布",
}
OWNER = {ds: code for code, names in GROUPS.items() for ds in names.split()}
SOURCES = {
    "auto": "自动择源",
    "tencent": "腾讯",
    "eastmoney": "东方财富",
    "sina": "新浪",
    "ths": "同花顺",
    "baostock": "BaoStock",
    "cninfo": "巨潮资讯",
    "csv": "本地 CSV",
}
STOCK = "SH SZ"
ALL = "SH SZ BJ HK"
STATEMENTS = {"利润表": "benefit", "资产负债表": "debt", "现金流量表": "cash"}
FEEDS = {
    "cninfo": {"证券": ALL, "事件索引": ALL, "调研": ALL},
    "tencent": {"日线": ALL, "行情快照": ALL, "交易状态": "SH SZ BJ"},
    "eastmoney": {
        **dict.fromkeys([*STATEMENTS, "财报头", "财报原项", "公司行动"], "HK"),
        "日线": "SH SZ HK",
        "大宗交易": STOCK,
        "六类池": "SH SZ BJ",
        "利率曲线": STOCK,
        "资金分档": STOCK,
        "股东户数": STOCK,
        "龙虎榜": STOCK,
    },
    "sina": {"分钟": STOCK, **dict.fromkeys(STATEMENTS, STOCK)},
    "ths": dict.fromkeys(STATEMENTS, STOCK),
    "baostock": dict.fromkeys(
        ["日历", "日线", "估值", "复权因子", "交易状态", "证券"], STOCK
    ),
}
PUBLIC = {"证券", "日历", "龙虎榜", "六类池", "大宗交易", "利率曲线"}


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
    """一次只选择一个来源，所有子项均需支持所选市场。代码留空仅适用于公共数据或本地文件。"""

    source: str
    markets: list[Literal["SH", "SZ", "BJ", "HK"]] = Field(min_length=1, max_length=4)
    datasets: list[str] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def check(self):
        self.symbols = sorted(set(self.symbols))
        self.datasets = list(dict.fromkeys(self.datasets))
        self.markets = sorted(set(self.markets))
        if any(s.split(".")[0] not in self.markets for s in self.symbols):
            raise ValueError("invalid_input")
        if self.symbols and any(x in self.datasets for x in ("日历", "利率曲线")):
            raise ValueError("invalid_input")
        for ds in self.datasets:
            if ds not in OWNER or not set(self.markets) <= set(
                markets(self.source, ds)
            ):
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


def approved(selection: dict, verified: str) -> bool:
    """每个线上接口需显式登记 source:dataset:market，禁止通配。"""
    return all(
        candidates(selection["source"], ds, m, verified)
        for ds in selection["datasets"]
        for m in selection["markets"]
    )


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
