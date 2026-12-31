"""清单日线按能力顺序尝试。每次网络操作前重新核验授权。"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import InvalidOperation
from email.utils import parsedate_to_datetime
from time import sleep

import httpx

from .contracts import Page, Source, SourceError
from .quality import normalize
from .registry import daily_sources

RECOVERABLE = frozenset(
    {
        "network_error",
        "source_rejected",
        "no_data",
        "invalid_response",
        "invalid_bar",
        "invalid_price",
        "rate_limited",
    }
)


def retry_seconds(value: str | None) -> float:
    """429 至少冷却五分钟，兼容 Retry-After 秒数及 HTTP 日期。"""
    if value:
        try:
            if value.isascii() and value.isdecimal():
                return max(300, int(value))
            return max(
                300, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
            )
        except (TypeError, ValueError, OverflowError):
            pass
    return 300


def read_page(
    source: Source, client: httpx.Client, symbol: str, start: date, end: date
) -> Page:
    """统一归类网络、格式、质量错误，不返回原始异常文本。"""
    try:
        raw = source.fetch(client, symbol, start, end)
        return normalize(raw, source.key, symbol, start, end)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 429:
            raise SourceError("rate_limited") from exc
        if status in (401, 403):
            raise SourceError("access_denied") from exc
        raise SourceError("network_error") from exc
    except httpx.HTTPError as exc:
        raise SourceError("network_error") from exc
    except (InvalidOperation, ValueError, TypeError, IndexError, KeyError) as exc:
        raise SourceError("invalid_response") from exc


class DailyRouter:
    """任务级入口快照和限流状态。相同供应商的多个域名共享限流。"""

    def __init__(
        self,
        sources: tuple[Source, ...] | None = None,
        *,
        requests_per_minute: int = 60,
        externally_paced: bool = False,
        blocked: set[str] | None = None,
        on_limit: Callable[[str, float], None] | None = None,
    ):
        self.interval = 0 if externally_paced else 60 / requests_per_minute
        self.on_limit = on_limit
        self.sources = daily_sources() if sources is None else sources
        self.blocked = set(blocked or ())

    def fetch(
        self,
        client: httpx.Client,
        symbol: str,
        start: date,
        end: date,
        authorize: Callable[[], None],
        attempts: list[dict],
    ) -> Page:
        """按页采用首个合格响应。复核异常直接向外传播，不切换来源。"""
        market = symbol.split(".")[0]
        error = "unsupported_market"
        for source in self.sources:
            if market not in source.markets:
                continue
            if source.vendor in self.blocked:
                if error == "unsupported_market":
                    error = "rate_limited"
                continue
            if self.interval:
                sleep(self.interval)
            authorize()
            record = {
                "provider": source.key,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "error": None,
            }
            attempts.append(record)
            try:
                return read_page(source, client, symbol, start, end)
            except SourceError as exc:
                error = record["error"] = str(exc)
                if error not in RECOVERABLE:
                    raise
                if error == "rate_limited":
                    self.blocked.add(source.vendor)
                    cause = exc.__cause__
                    hint = (
                        cause.response.headers.get("Retry-After")
                        if isinstance(cause, httpx.HTTPStatusError)
                        else None
                    )
                    if self.on_limit:
                        self.on_limit(source.vendor, retry_seconds(hint))
        raise SourceError(error)
