"""分组行情的查询转换、受控提取、领域映射。按流消费，保持取消和限流边界。"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from . import feeds
from .catalog import PRIMARY_PLAN, markets


@dataclass(frozen=True)
class Window:
    """经过范围检查的单市场、单来源、单数据集闭区间。"""

    provider: str
    dataset: str
    market: str
    symbols: tuple[str, ...]
    start: date
    end: date


@dataclass(frozen=True)
class Fact:
    """写入前的领域事实，原业务键和日期供冲突判断。"""

    key: str
    business: str
    symbol: str
    body: dict[str, Any]


class Fetcher:
    """保留固定适配器和现有 SDK 进程隔离。无法识别的来源不得外发。"""

    def __init__(self, normalize: Callable):
        self.normalize = normalize

    @staticmethod
    def transform_query(
        provider: str,
        dataset: str,
        market: str,
        symbols: list[str],
        start: date,
        end: date,
    ) -> Window:
        """只接受计划命中的市场与证券，避免跨柜台查询。"""
        if dataset not in PRIMARY_PLAN or market not in markets(provider, dataset):
            raise ValueError("unsupported_source")
        if start > end:
            raise ValueError("invalid_period")
        if any(not symbol.startswith(market + ".") for symbol in symbols):
            raise ValueError("identity")
        return Window(provider, dataset, market, tuple(symbols), start, end)

    @staticmethod
    def extract_data(
        q: Window, call: Callable, inbox: str, cache: dict
    ) -> Iterable[dict]:
        """所有请求经过调用方提供的出站守卫，本地文件只读固定目录。"""
        if cache.get("closing_batch"):
            from .closing import extract

            return extract(q, call)
        if q.provider == "csv":
            return feeds.files(inbox, q.dataset, q.market)
        return feeds.ADAPTERS[q.provider](
            call, q.dataset, q.market, list(q.symbols), q.start, q.end, cache
        )

    def transform_data(self, q: Window, row: dict) -> Fact | None:
        """归一化后再次按实际业务日和证券过滤超范围行。"""
        key, business, sid, body = self.normalize(q.dataset, q.market, row)
        if (q.symbols and sid not in q.symbols) or not str(q.start) <= business <= str(
            q.end
        ):
            return None
        return Fact(key, business, sid, body)
