"""Codex Thread 累计值到单个 Turn 用量的投影。"""
from __future__ import annotations

from typing import Any

from .projector import normalize_token_usage


def _valid(raw: object) -> bool:
    """拒绝负数、浮点、布尔值和相互矛盾的分类，允许旧协议只给总量。"""
    if not isinstance(raw, dict):
        return False
    keys = ("totalTokens", "inputTokens", "outputTokens", "cachedInputTokens", "reasoningOutputTokens")
    if any(type(raw[k]) is not int or raw[k] < 0 for k in keys if k in raw):
        return False
    if "totalTokens" not in raw and not {"inputTokens", "outputTokens"} <= raw.keys():
        return False
    parts = raw.get("inputTokens", 0) + raw.get("outputTokens", 0)
    return (raw.get("totalTokens", parts) >= parts
            and raw.get("cachedInputTokens", 0) <= raw.get("inputTokens", 0)
            and raw.get("reasoningOutputTokens", 0) <= raw.get("outputTokens", 0))


def _total(params: dict[str, Any]) -> dict[str, int] | None:
    """使用与 last 相同的缓存和推理口径归一化 total。"""
    raw = params.get("tokenUsage")
    total = raw.get("total") if isinstance(raw, dict) else None
    if not _valid(total) or "totalTokens" not in total:
        return None
    return normalize_token_usage({"tokenUsage": {"last": total}})


class CodexUsageTracker:
    """只在当前 Turn 内计数。恢复通知提供旧线程基线，缺失时只报告可确认的下界。"""

    def __init__(self, *, resumed: bool) -> None:
        self._previous: dict[str, int] | None = None if resumed else {}
        self._seen: dict[int, dict[str, int]] = {}
        self.usage: dict[str, int] = {}
        self.incomplete = False
        self.calls = 0
        self.last_input_tokens: int | None = None

    def seed(self, params: dict[str, Any]) -> None:
        """仅接收同一线程、当前 Turn 开始前回放的累计值。"""
        total = _total(params)
        if not self.calls and total is not None:
            if self._previous and total["total_tokens"] < self._previous["total_tokens"]:
                return
            self._previous = total
            self._seen[total["total_tokens"]] = total

    def checkpoint(self) -> dict:
        """持久化已接收的累计位置和已知下界，不记录原始 RPC。"""
        return {"calls": self.calls, "incomplete": self.incomplete,
                "thread_total": self._previous.get("total_tokens") if self._previous else None,
                "turn_tokens": self.usage.get("total_tokens")}

    def update(self, params: dict[str, Any]) -> dict[str, int] | None:
        """返回截至当前的 Turn 用量。重复通知不产生事件，回退值不冲减已知消耗。"""
        total = _total(params)
        raw = params.get("tokenUsage")
        detail = raw.get("last") if isinstance(raw, dict) else None
        last = normalize_token_usage(params) if _valid(detail) else None
        if last is None or (isinstance(raw, dict) and "total" in raw and total is None):
            self.incomplete = True
            self.last_input_tokens = None
        if total is None:
            # 旧协议仅给出 last，没有调用标识，无法区分重复通知和相同开销的两次调用。
            if last is None or last == self.usage:
                return None
            if self.calls:
                self.incomplete = True
                return None
            if self._previous:
                self.incomplete = True
            self.usage = last
            self._previous = None
        else:
            current = total["total_tokens"]
            if current in self._seen:
                if self._seen[current] != total:
                    self.incomplete = True
                return None
            self._seen[current] = total
            if self._previous is None:
                self.incomplete = True
                if self.calls:
                    # 从仅 last 切换到累计通知时，无法证明 last 是否已经入账。
                    # 保留已有下界，以新累计值作为后续调用的差分起点。
                    self._previous = total
                    return None
                if last is None:
                    return None
                delta = last
            else:
                delta = {key: value - self._previous.get(key, 0) for key, value in total.items()}
                if any(value < 0 for value in delta.values()):
                    self.incomplete = True
                    return None
            self._previous = total
            self.usage = {key: self.usage.get(key, 0) + value for key, value in delta.items()}
        # 最近一次模型请求的输入包含缓存，与整个 Turn 的计费累计分开。
        value = detail.get("inputTokens") if last is not None else None
        self.last_input_tokens = value if type(value) is int and value >= 0 else None
        self.calls += 1
        return self.usage
