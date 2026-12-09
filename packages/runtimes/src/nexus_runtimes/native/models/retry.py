"""Cancellable bounded recovery; tools and partial responses are never replayed."""
from __future__ import annotations

import asyncio
from contextlib import aclosing
import random

from nexus_core.native import NativePolicy
from nexus_core.runtime import RuntimeFault
from .errors import ModelFault, RETRYABLE, mark_output


def compute_retry_delay(exc, default_delay: float, maximum: float, *,
                        jitter_ratio: float = 0.0, rng=random.uniform) -> float:
    """Honor the vendor's minimum; never shorten Retry-After to fit a local cap.

    Mark oversized waits so outer recovery layers cannot bypass them. Local exponential
    backoff applies optional symmetric jitter to avoid synchronized retry storms.
    """
    delay = getattr(exc, 'retry_after', None)
    if delay is not None:
        if delay > maximum:
            exc.recovery_blocked = True
            raise exc
        return float(delay)
    base = min(float(maximum), max(0.0, float(default_delay)))
    if base <= 0 or jitter_ratio <= 0:
        return base
    factor = rng(max(0.0, 1.0 - jitter_ratio), 1.0 + jitter_ratio)
    return min(float(maximum), max(0.0, base * factor))


async def wait_for_retry(exc, default_delay: float, maximum: float, *,
                         jitter_ratio: float = 0.0, rng=random.uniform) -> float:
    """Sleep for the computed bounded delay; cancellable by Run budget or token."""
    delay = compute_retry_delay(exc, default_delay, maximum, jitter_ratio=jitter_ratio, rng=rng)
    await asyncio.sleep(delay)
    return delay


def _rate_limit_max_delay(policy) -> float:
    """Use the wider rate-limit ceiling unless max_retry_delay_seconds was explicitly overridden."""
    explicit = policy.max_retry_delay_seconds
    if explicit != NativePolicy.max_retry_delay_seconds:
        return float(explicit)
    return float(max(explicit, getattr(policy, 'rate_limit_max_retry_delay_seconds', explicit)))


class RetryModel:
    """Retry only pre-output typed transient failures with per-attempt timeout isolation.

    Every real request is announced to the Run's attempt counter first (3.15). Rate-limit
    failures receive a dedicated retry budget, wider backoff ceiling and local jitter when
    transport retries are enabled (``model_retries > 0``). Backoff waits run outside the
    per-attempt model timeout so waiting out a 429 window does not starve the next inference
    request, while remaining cancellable by the Run's active budget and cancellation token.
    """

    supports_attempt_timeout = True

    def __init__(self, model, policy, *, rng=random.uniform):
        self.model, self.policy = model, policy
        self._rng = rng
        self.attempts = None
        self._delegate_attempts = False
        self.observer = None

    def bind_attempts(self, counter) -> None:
        """Attach the Run-scoped counter; delegate to RoutedModel when supported."""
        self.attempts = counter
        bind = getattr(self.model, 'bind_attempts', None)
        if callable(bind):
            bind(counter)
            self._delegate_attempts = True
        else:
            self._delegate_attempts = False

    def bind_observer(self, observer) -> None:
        """Attach an async observer ``(kind, payload) -> None`` for sanitized retry/route events."""
        self.observer = observer
        bind = getattr(self.model, 'bind_observer', None)
        if callable(bind):
            bind(observer)

    async def _observe(self, kind: str, payload: dict) -> None:
        if self.observer is not None:
            await self.observer(kind, payload)

    async def stream(self, request):
        async for chunk in self.stream_with_timeout(request, None):
            yield chunk

    async def stream_with_timeout(self, request, attempt_timeout: float | None):
        max_regular = self.policy.model_retries
        max_rate_limit = 0 if max_regular == 0 else max(
            max_regular, getattr(self.policy, 'rate_limit_retries', max_regular),
        )
        regular_retries = 0
        rate_limit_retries = 0
        delegate_timeout = bool(getattr(self.model, 'supports_attempt_timeout', False))

        while True:
            emitted = False
            if self.attempts is not None and not self._delegate_attempts:
                await self.attempts.begin_attempt()
            try:
                if attempt_timeout is not None and delegate_timeout:
                    async with aclosing(self.model.stream_with_timeout(request, attempt_timeout)) as stream:
                        async for chunk in stream:
                            emitted |= chunk.kind in ('text', 'tool_call', 'done')
                            yield chunk
                elif attempt_timeout is not None:
                    attempt_deadline = asyncio.timeout(attempt_timeout)
                    try:
                        async with attempt_deadline:
                            async with aclosing(self.model.stream(request)) as stream:
                                async for chunk in stream:
                                    emitted |= chunk.kind in ('text', 'tool_call', 'done')
                                    yield chunk
                    except TimeoutError:
                        if not attempt_deadline.expired():
                            raise
                        raise ModelFault(
                            'model_timeout',
                            output_started=emitted,
                            details={'reason': 'model_timeout', 'limit': attempt_timeout},
                        ) from None
                else:
                    async with aclosing(self.model.stream(request)) as stream:
                        async for chunk in stream:
                            emitted |= chunk.kind in ('text', 'tool_call', 'done')
                            yield chunk
                return
            except RuntimeFault as original:
                exc = mark_output(original, emitted)
                if exc.output_started or exc.recovery_blocked or exc.code not in RETRYABLE:
                    raise exc from None
                if exc.code == 'model_rate_limited':
                    if rate_limit_retries >= max_rate_limit:
                        raise exc from None
                    base_delay = 0.0 if self.policy.retry_delay_seconds == 0 else max(
                        float(self.policy.retry_delay_seconds),
                        float(getattr(self.policy, 'rate_limit_retry_delay_seconds', self.policy.retry_delay_seconds)),
                    )
                    max_delay = _rate_limit_max_delay(self.policy)
                    jitter = float(getattr(self.policy, 'rate_limit_jitter_ratio', 0.25))
                    delay = compute_retry_delay(
                        exc,
                        base_delay * (2 ** rate_limit_retries),
                        max_delay,
                        jitter_ratio=jitter,
                        rng=self._rng,
                    )
                    rate_limit_retries += 1
                    allow = getattr(self.attempts, 'allow_rate_limit_retry', None)
                    if callable(allow):
                        allow()
                    await self._observe('model.retrying', {
                        'reason': exc.code,
                        'attempt': rate_limit_retries,
                        'max_retries': max_rate_limit,
                        'delay_seconds': round(delay, 2),
                    })
                    await asyncio.sleep(delay)
                else:
                    if regular_retries >= max_regular:
                        raise exc from None
                    delay = compute_retry_delay(
                        exc,
                        self.policy.retry_delay_seconds * (2 ** regular_retries),
                        self.policy.max_retry_delay_seconds,
                        jitter_ratio=0.0,
                        rng=self._rng,
                    )
                    regular_retries += 1
                    await self._observe('model.retrying', {
                        'reason': exc.code,
                        'attempt': regular_retries,
                        'max_retries': max_regular,
                        'delay_seconds': round(delay, 2),
                    })
                    await asyncio.sleep(delay)

    async def close(self):
        await self.model.close()
