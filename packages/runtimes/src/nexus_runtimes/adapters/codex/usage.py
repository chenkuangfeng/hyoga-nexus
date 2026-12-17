"""Codex Thread 累计值到单个 Turn 用量的投影。"""
from __future__ import annotations

from typing import Any

from .projector import normalize_token_usage


def _total(params: dict[str, Any]) -> dict[str, int] | None:
    """使用与 last 相同的缓存和推理口径归一化 total。"""
    raw = params.get("tokenUsage")
    total = raw.get("total") if isinstance(raw, dict) else None
    if not isinstance(total, dict) or type(total.get("totalTokens")) is not int or total["totalTokens"] < 0:
        return None
    return normalize_token_usage({"tokenUsage": {"last": total}})


class CodexUsageTracker:
    """只在当前 Turn 内计数。恢复通知提供旧线程基线，缺失时只报告可确认的下界。"""

    def __init__(self, *, resumed: bool) -> None:
        self._previous: dict[str, int] | None = None if resumed else {}
        self._seen: set[int] = set()
        self.usage: dict[str, int] = {}
        self.incomplete = False
        self.calls = 0
        self.last_input_tokens: int | None = None

    def seed(self, params: dict[str, Any]) -> None:
        """仅接收同一线程、当前 Turn 开始前回放的累计值。"""
        total = _total(params)
        if not self.calls and total is not None:
            self._previous = total
            self._seen.add(total["total_tokens"])

    def update(self, params: dict[str, Any]) -> dict[str, int] | None:
        """返回截至当前的 Turn 用量。重复通知不产生事件，回退值不冲减已知消耗。"""
        total = _total(params)
        last = normalize_token_usage(params)
        if total is None:
            # 旧协议仅给出 last，没有调用标识，无法区分重复通知和相同开销的两次调用。
            if last is None or last == self.usage:
                return None
            if self.calls:
                self.incomplete = True
                return None
            self.incomplete = "total" in params.get("tokenUsage", {})
            self.usage = last
            self._previous = None
        else:
            current = total["total_tokens"]
            if current in self._seen:
                return None
            self._seen.add(current)
            if self._previous is None:
                self.incomplete = True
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
        raw = params.get("tokenUsage")
        detail = raw.get("last") if isinstance(raw, dict) else None
        value = detail.get("inputTokens") if isinstance(detail, dict) else None
        self.last_input_tokens = value if type(value) is int and value >= 0 else None
        self.calls += 1
        return self.usage
