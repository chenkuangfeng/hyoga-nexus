"""Bounded recovery for idempotent embedding requests.

Embeddings have no partial output, so a transient provider failure can be retried without replaying user-visible
content. The wrapper mirrors ``RetryModel``'s retry budgets and shared route cooldown so a rate-limited embedding
route does not keep receiving requests from concurrent knowledge and GraphRAG work.
"""
from __future__ import annotations

import asyncio
import random

from nexus_core.native import NativePolicy
from nexus_core.runtime import RuntimeFault
from .cooldown import CooldownRegistry
from .errors import ModelFault, RETRYABLE
from .retry import compute_retry_delay


def _rate_limit_ceiling(policy: NativePolicy) -> float:
    """Use the wider rate-limit ceiling unless the regular ceiling was explicitly lowered."""
    regular = float(policy.max_retry_delay_seconds)
    if regular != NativePolicy.max_retry_delay_seconds:
        return regular
    return float(max(regular, getattr(policy, 'rate_limit_max_retry_delay_seconds', regular)))


class RetryEmbedder:
    """Retry pre-response transient embedding failures with shared route cooldown."""

    def __init__(self, embedder, policy: NativePolicy, *, cooldowns: CooldownRegistry | None = None,
                 key: str = '', max_concurrency: int = 0, min_interval_seconds: float = 0.0,
                 rng=random.uniform):
        self.embedder, self.policy = embedder, policy
        self.cooldowns, self.key = cooldowns, key
        self.max_concurrency, self.min_interval_seconds = max_concurrency, min_interval_seconds
        self._rng = rng

    def _cooldown_fault(self) -> ModelFault | None:
        if self.cooldowns is None or not self.key:
            return None
        remaining = self.cooldowns.remaining(self.key)
        if remaining <= 0:
            return None
        return ModelFault('model_rate_limited', retry_after=remaining)

    def _record_rate_limit(self, exc: RuntimeFault) -> None:
        if self.cooldowns is None or not self.key:
            return
        self.cooldowns.record_rate_limit(
            self.key,
            retry_after=getattr(exc, 'retry_after', None),
            base_delay=1.0 if self.policy.retry_delay_seconds > 0 else 0.0,
            max_delay=_rate_limit_ceiling(self.policy),
        )

    async def embed(self, texts):
        max_regular = int(self.policy.model_retries)
        max_rate_limit = 0 if max_regular == 0 else max(
            max_regular, int(getattr(self.policy, 'rate_limit_retries', max_regular)),
        )
        regular_retries = 0
        rate_limit_retries = 0

        while True:
            cooldown_fault = self._cooldown_fault()
            if cooldown_fault is not None:
                if rate_limit_retries >= max_rate_limit:
                    raise cooldown_fault
                delay = compute_retry_delay(
                    cooldown_fault,
                    float(self.policy.rate_limit_retry_delay_seconds) * (2 ** rate_limit_retries),
                    _rate_limit_ceiling(self.policy),
                    jitter_ratio=float(getattr(self.policy, 'rate_limit_jitter_ratio', 0.0)),
                    rng=self._rng,
                )
                rate_limit_retries += 1
                await asyncio.sleep(delay)
                continue

            try:
                if self.cooldowns is not None and self.key:
                    async with self.cooldowns.acquire(
                            self.key, max_concurrency=self.max_concurrency,
                            min_interval_seconds=self.min_interval_seconds):
                        result = await self.embedder.embed(texts)
                else:
                    result = await self.embedder.embed(texts)
            except RuntimeFault as exc:
                if exc.recovery_blocked or exc.code not in RETRYABLE:
                    raise
                if exc.code == 'model_rate_limited':
                    self._record_rate_limit(exc)
                    if rate_limit_retries >= max_rate_limit:
                        raise
                    delay = compute_retry_delay(
                        exc,
                        float(self.policy.rate_limit_retry_delay_seconds) * (2 ** rate_limit_retries),
                        _rate_limit_ceiling(self.policy),
                        jitter_ratio=float(getattr(self.policy, 'rate_limit_jitter_ratio', 0.0)),
                        rng=self._rng,
                    )
                    rate_limit_retries += 1
                else:
                    if regular_retries >= max_regular:
                        raise
                    delay = compute_retry_delay(
                        exc,
                        float(self.policy.retry_delay_seconds) * (2 ** regular_retries),
                        float(self.policy.max_retry_delay_seconds),
                        rng=self._rng,
                    )
                    regular_retries += 1
                await asyncio.sleep(delay)
            else:
                if self.cooldowns is not None and self.key:
                    self.cooldowns.clear(self.key)
                return result

    async def close(self) -> None:
        await self.embedder.close()
