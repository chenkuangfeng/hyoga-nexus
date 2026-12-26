"""适配器仅映射供应商字段。页面元数据和质量由路由层统一确定。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

import httpx


class SourceError(Exception):
    """仅传递稳定错误码，不把外部响应、地址或凭据写入任务。"""


@dataclass(frozen=True)
class RawDaily:
    """适配器返回未复权的日期、开收高低序列，以及源端识别的证券和币种。"""

    symbol: str
    name: str
    currency: str
    rows: Sequence[Sequence]


class DailyFetcher(Protocol):
    """读取一个闭区间，不访问数据库。供应商拒绝时抛出 SourceError。"""

    def __call__(
        self, client: httpx.Client, symbol: str, start: date, end: date
    ) -> RawDaily: ...


@dataclass(frozen=True)
class Source:
    """入口标识用于溯源，供应商标识用于跨入口限流。"""

    key: str
    vendor: str
    markets: frozenset[str]
    fetch: DailyFetcher


@dataclass(frozen=True)
class Page:
    """通过公共校验的单源不复权日线页。"""

    name: str
    rows: list[dict]
    fetched_at: datetime
    provider: str
    currency: str
