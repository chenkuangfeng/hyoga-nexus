"""从同一份字段字典读取业务键和单位，按来源及市场限制调度能力。"""

import csv
import re
from importlib.util import find_spec
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..service import TaskScope
from . import licensed, tushare
from .events import REPORTS, STOCK_FILTERS
from .public_catalog import DATASETS, DEFAULTS, THS_DATASETS

BOARD_KINDS = {n: d.scope for n, d in DATASETS.items() if d.scope in {"industry", "concept"}}

# 线上固定上游。AKShare 仅作为东方财富成员、日线和资金接口的调用适配器。
EASTMONEY_ROUTES = {
    **dict.fromkeys(BOARD_KINDS, "akshare"),
    **dict.fromkeys(("板块目录", "热门题材榜", "题材龙头", "六类池", "龙虎榜", "席位"), "eastmoney"),
}

THS_KINDS = {n: d.scope for n, d in THS_DATASETS.items() if d.scope.startswith("ths_")}
GROUPS = {
    # 保留各数据集原本的主计划，扩展授权仅由全市场计划显式选择。
    "universe": "日线 复权因子 交易状态 估值 股本 指标 资金分档",
    "quotes": "行情快照",
    "realtime": "行情快照 分钟 热榜 热门题材榜 市场汇总 交易时段状态 盘口档位 逐笔成交 集合竞价",
    "reference": "证券 日历 交易状态 股本 板块目录 历史成分 代码沿革 交易规则 交易费用 成分变更 互联互通资格",
    "prices": "日线 指数 复权因子 分钟 技术指标",
    "flows": "六类池 龙虎榜 席位 资金分档 两融 南向汇总 南向持股 沽空 大宗交易 筹码分布 题材龙头",
    "reports": "估值 指数估值 财报头 财报原项 利润表 资产负债表 现金流量表 指标 预告快报 分部经营",
    "events": "公司行动 事件索引 回购 股东机构 研报预测 调研 文件 股东户数 股份解禁 股份质押 股东增减持 风险事件",
    "macro": "利率曲线 宏观发布 汇率",
}
for _name, _item in DATASETS.items():
    GROUPS[_item.group] = (GROUPS.get(_item.group, "") + " " + _name).strip()
OWNER = {ds: code for code, names in GROUPS.items() for ds in names.split()}
OWNERS: dict[str, set[str]] = {}
for _code, _names in GROUPS.items():
    for _ds in _names.split():
        OWNERS.setdefault(_ds, set()).add(_code)
SOURCES = {
    "auto": "自动择源",
    "akshare": "AKShare 公开数据",
    "csindex": "中证指数",
    "tencent": "腾讯",
    "eastmoney": "东方财富",
    "sina": "新浪",
    "ths": "同花顺",
    **licensed.NAMES,
    "baostock": "BaoStock",
    "exchange_calendars": "本地交易日历（沪港）",
    "cninfo": "巨潮资讯",
    "chinamoney": "外汇交易中心",
    "csv": "本地 CSV",
}
STOCK = "SH SZ"
ASHARE = "SH SZ BJ"
ALL = "SH SZ BJ HK"
STATEMENTS = {"利润表": "benefit", "资产负债表": "debt", "现金流量表": "cash"}
FEEDS = {
    "ifind": {"日线": STOCK},
    "tushare_pro": tushare.MARKETS,
    "akshare": {n: spec.markets for n, spec in DATASETS.items() if spec.scope != "notice" and n not in THS_DATASETS},
    "csindex": {"中证调样公告": "SH"},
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
        "复权因子": STOCK,
        "股本": ASHARE,
        "板块目录": STOCK,
        "互联互通资格": "SH SZ HK",
        "市场汇总": ALL,
        "六类池": ASHARE,
        "龙虎榜": ASHARE,
        "席位": ASHARE,
        "热榜": ASHARE,
        "热门题材榜": "SH",
        "题材龙头": "SH",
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
    "sina": {"盘口快照": STOCK, "行情快照": STOCK, "日线": STOCK, "分钟": STOCK, **dict.fromkeys(STATEMENTS, STOCK)},
    "ths": {
        **{n: spec.markets for n, spec in THS_DATASETS.items()},
        **dict.fromkeys(STATEMENTS, STOCK),
    },
    "baostock": dict.fromkeys(
        ["日历", "日线", "估值", "复权因子", "交易状态", "证券", "公司行动", "历史成分"], STOCK
    ),
    "exchange_calendars": {"日历": "SH HK"},
    "chinamoney": {"汇率": "SH SZ HK"},
}
DERIVED = {"技术指标", "筹码分布"}
PUBLIC = {
    *(n for n, spec in DATASETS.items() if spec.scope != "stock"),
    "热门题材榜",
    "题材龙头",
    *(REPORTS.keys() - STOCK_FILTERS.keys()),
    "证券",
    "日历",
    "板块目录",
    "历史成分",
    "互联互通资格",
    "指数",
    "市场汇总",
    "六类池",
    "热榜",
    "南向汇总",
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
        for batch, ds, market, _, _, _, key, field, name, unit, rule in list(
            csv.reader(stream)
        )[1:]:
            item = result.setdefault(
                ds, {"keys": key.split(","), "market": market, "fields": {}, "batch": batch}
            )
            item["fields"][field] = [name, unit, rule]
    if set(result) - {"溯源", "覆盖"} != set(OWNER):
        raise RuntimeError("collection_dictionary_mismatch")
    return result


SCHEMA = dictionary()


class Rule(BaseModel, extra="forbid"):
    """数据集局部覆盖，空值继承计划默认值。"""

    scope: Literal[
        "inherit", "watch", "dragon", "union", "picks", "stocks", "board", "mix"
    ] = "inherit"
    pools: list[Literal["watch", "dragon", "picks", "pending"]] = Field(
        default_factory=list, max_length=4
    )
    dragon_days: int = Field(default=5, strict=True, ge=1, le=2147483647)
    pick_days: int = Field(default=5, strict=True, ge=1, exclude=True)
    years: int | None = Field(default=None, strict=True, ge=1, le=10)
    source: str | None = None
    kind: Literal["行业成员", "概念成员"] = "行业成员"
    board: str = Field(default="", max_length=32)
    stocks: list[str] = Field(default_factory=list, max_length=500)


class Selection(TaskScope, extra="forbid"):
    """计划默认来源、回溯期与分项策略。未指定范围的个股项目沿用自选。"""

    rules: dict[str, Rule] = Field(default_factory=dict)
    source: str
    exchanges: list[Literal["SH", "SZ", "BJ"]] = Field(
        default_factory=list, max_length=3
    )
    all_boards: list[str] = Field(default_factory=list, max_length=12)
    all_members: bool = Field(default=False, strict=True)
    targets: dict[str, list[str]] = Field(default_factory=dict)
    retries: int = Field(default=1, strict=True, ge=0, le=3)
    retry_delay: int = Field(default=2, strict=True, ge=1, le=30)
    markets: list[Literal["SH", "SZ", "BJ", "HK"]] = Field(
        default_factory=list, max_length=4
    )
    datasets: list[str] = Field(min_length=1, max_length=18)

    @model_validator(mode="after")
    def check(self):
        if len(set(self.all_boards)) != len(self.all_boards):
            raise ValueError("invalid_input")
        full = set(self.all_boards)
        if self.all_members:
            full.update(ds for ds in self.datasets if ds in BOARD_KINDS and ds.endswith("成员"))
        for ds in full:
            rule = self.rules.get(ds)
            provider = (rule and rule.source) or self.source
            if ds not in self.datasets or not (
                (ds in BOARD_KINDS and provider in ("auto", "akshare"))
                or (ds in THS_KINDS and provider in ("auto", "ths"))
            ):
                raise ValueError("invalid_input")
        for ds, rule in self.rules.items():
            provider = rule.source or self.source
            if (
                ds not in self.datasets
                or ds not in OWNER
                or self.source == "csv"
                or provider == "csv"
                or self.exchanges
                or self.symbols
                or self.markets
                or provider not in SOURCES
                or not available_markets(provider, ds)
                or (ds in PUBLIC and rule.scope != "inherit")
                or ((rule.scope == "mix") != bool(rule.pools))
                or len(set(rule.pools)) != len(rule.pools)
                or (rule.scope == "board" and not rule.board.strip())
                or (rule.scope == "stocks" and not rule.stocks)
            ):
                raise ValueError("invalid_input")
            TaskScope(years=1, symbols=rule.stocks)
        for kind, items in self.targets.items():
            pattern = r"[0-9]{6}" if kind in ("index", "fund", "bond") else r"[一-鿿a-zA-Z0-9 +&()（）.-]{1,32}"
            if kind in ("industry", "concept", "ths_industry", "ths_concept"):
                pattern = r"[一-鿿a-zA-Z0-9Ⅰ-Ⅻ +&()（）._/-]{1,32}"
            if kind not in DEFAULTS or not 1 <= len(items) <= 20 or any(
                not t.strip() or not re.fullmatch(pattern, t) for t in items
            ):
                raise ValueError("invalid_input")
            self.targets[kind] = list(dict.fromkeys(t.strip() for t in items))
        if self.source not in SOURCES:
            raise ValueError("invalid_input")
        self.symbols = sorted(set(self.symbols))
        self.datasets = list(dict.fromkeys(self.datasets))
        self.markets = sorted(set(self.markets))
        if self.source == "csv" and self.symbols and any(x in self.datasets for x in ("日历", "利率曲线")):
            raise ValueError("invalid_input")
        if self.markets and any(s.split(".")[0] not in self.markets for s in self.symbols):
            raise ValueError("invalid_input")
        for ds in self.datasets:
            if ds not in OWNER:
                raise ValueError("invalid_input")
            supported = set(markets(self.source, ds))
            if not supported:
                raise ValueError("invalid_input")
            if self.markets and not is_market_wide(self.source, ds):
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
    if ds in THS_DATASETS and provider not in ("auto", "ths", "csv"):
        return []
    if ds in EASTMONEY_ROUTES and provider not in ("auto", "csv", EASTMONEY_ROUTES[ds]):
        return []
    if ds in DERIVED and provider == "local":
        return ALL.split()
    if ds in DERIVED and provider in FEEDS:
        return FEEDS[provider].get("日线", "").split()
    if provider == "auto":
        return sorted({m for p in FEEDS if p not in licensed.NAMES for m in markets(p, ds)})
    if provider == "csv":
        return {"A": "SH SZ BJ", "港": "HK"}.get(SCHEMA[ds]["market"], ALL).split()
    return FEEDS.get(provider, {}).get(ds, "").split()


def is_market_wide(source: str, ds: str) -> bool:
    """联网公共数据按来源覆盖市场，CSV 的显式范围保持不变。"""
    return source != "csv" and ds in PUBLIC


def resolve_targets(
    selection: dict,
    watch_symbols: list[str],
) -> list[tuple[str, str, list[str]]]:
    """将计划配置解析为实际执行的 (数据集, 市场, 证券列表) 切片。

    当配置未显式指定市场或代码时：
    - 公共/市场级数据集自动覆盖所选来源支持的市场；
    - 个股级数据集自动取「我的自选」中落在该数据集支持市场内的全部股票。
    """
    source = selection["source"]
    explicit_markets = selection.get("markets") or []
    explicit_symbols = selection.get("symbols") or []
    result: list[tuple[str, str, list[str]]] = []

    for ds in selection["datasets"]:
        if is_market_wide(source, ds):
            result.extend((ds, m, []) for m in available_markets(source, ds))
            continue
        if ds in STOCK_FILTERS and source != "csv":
            # 旧公共计划可能只保存市场，不能据此展开全市场或请求空代码。
            for m in available_markets(source, ds):
                if explicit_markets and m not in explicit_markets:
                    continue
                syms = [s for s in explicit_symbols or watch_symbols if s.startswith(m + ".")]
                if syms:
                    result.append((ds, m, syms))
            continue
        if explicit_markets:
            for m in explicit_markets:
                syms = [s for s in explicit_symbols if s.startswith(m + ".")]
                result.append((ds, m, syms))
            continue

        supported = available_markets(source, ds)
        if source == "csv":
            for m in supported:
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


# API 和 Worker 使用相同部署依赖。网络状态只影响本次执行，不改变来源目录。
HAS_BAOSTOCK = find_spec("baostock") is not None


def available_markets(source: str, ds: str) -> list[str]:
    """从适配器协议范围排除缺失的 SDK，保留历史计划的读取能力。"""
    if source == "auto":
        return sorted({m for p in FEEDS if p not in licensed.NAMES for m in available_markets(p, ds)})
    if source == "baostock" and not HAS_BAOSTOCK:
        return []
    return markets(source, ds)


def supported(selection: dict) -> bool:
    """旧计划允许读取和停用，启动时检查每项及所有显式市场。"""
    required = set(selection.get("markets") or [])
    return all(
        (
            allowed := available_markets(
                selection.get("rules", {}).get(ds, {}).get("source")
                or selection["source"],
                ds,
            )
        )
        and (is_market_wide(selection["source"], ds) or required.issubset(allowed))
        for ds in selection["datasets"]
    )


def candidates(source: str, ds: str, market: str, *, prefer_tushare=False) -> list[str]:
    """按供应商优先级返回该市场可执行的来源。"""
    if ds in DERIVED and source != "csv":
        return ["local"] if market in available_markets(source, ds) else []
    if ds in EASTMONEY_ROUTES and source != "csv":
        route = EASTMONEY_ROUTES[ds]
        return [route] if market in available_markets(source, ds) else []
    # 东财日线包含成交额、换手率、振幅与涨跌幅，优先于基础价格源。
    providers = [p for p in FEEDS if p not in licensed.NAMES] if source == "auto" else [source]
    if source == "auto" and ds == "日线":
        providers.sort(key=lambda p: {"eastmoney": 0, "baostock": 1}.get(p, 2))
    if source == "auto" and ds in ("复权因子", "交易状态", "证券"):
        providers.sort(key=lambda p: p != "baostock")
    if source == "auto" and prefer_tushare and ds in tushare.APIS:
        providers.insert(0, tushare.PROVIDER)
    return [p for p in providers if market in available_markets(p, ds)]
