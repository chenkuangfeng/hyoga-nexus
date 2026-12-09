"""GA MixinSession sticky fallback/spring-back with per-route cooldown isolation."""
from __future__ import annotations

import asyncio
from contextlib import aclosing
import time

from nexus_core.runtime import RuntimeFault
from .cooldown import CooldownRegistry
from .errors import ModelFault, RETRYABLE, mark_output


class RoutedModel:
    """Route complete request histories; never mix pieces of a response from two suppliers.

    Every model factory is responsible for current authorization and credential resolution.
    Failed partial streams only choose another node for the *next* request. Successfully
    completed tools are outside this module and cannot be replayed by route selection.

    Rate limits and vendor ``Retry-After`` delays cool down only the affected route key so
    healthy fallback models can be tried immediately without waiting on the cooled route.
    """

    supports_attempt_timeout = True

    def __init__(self, factories, *, spring_back_seconds=300, max_retry_delay_seconds=60,
                 clock=time.monotonic, keys=None, cooldowns: CooldownRegistry | None = None,
                 default_rate_limit_cooldown: float = 0.0, route_limits=None):
        if not factories:
            raise ValueError('At least one model is required')
        self.factories = tuple(factories)
        if keys is None:
            self.keys = tuple(f'route:{i}' for i in range(len(self.factories)))
        else:
            keys = tuple(keys)
            if len(keys) != len(self.factories):
                raise ValueError('Route keys must match model factories')
            self.keys = keys
        if route_limits is None:
            self.route_limits = tuple((0, 0.0) for _ in self.factories)
        else:
            limits = tuple(route_limits)
            if len(limits) != len(self.factories):
                raise ValueError('Route limits must match model factories')
            self.route_limits = limits
        self.spring = spring_back_seconds
        self.max_retry_delay = max_retry_delay_seconds
        self.clock = clock
        self.cooldowns = cooldowns if cooldowns is not None else CooldownRegistry(clock=clock)
        self.default_rate_limit_cooldown = default_rate_limit_cooldown
        self.current, self.switched_at = 0, 0.0
        self._clients = []
        self.attempts = None
        self.observer = None

    def bind_attempts(self, counter) -> None:
        """Attach the Run-scoped attempt counter; called before each real upstream request."""
        self.attempts = counter

    def bind_observer(self, observer) -> None:
        """Attach an async observer ``(kind, payload) -> None`` for sanitized routing events."""
        self.observer = observer

    async def _observe(self, kind: str, payload: dict) -> None:
        if self.observer is not None:
            await self.observer(kind, payload)

    async def stream(self, request):
        async for chunk in self.stream_with_timeout(request, None):
            yield chunk

    async def stream_with_timeout(self, request, attempt_timeout: float | None):
        n = len(self.factories)
        if self.current and self.clock() - self.switched_at >= self.spring:
            if self.cooldowns.remaining(self.keys[0]) <= 0:
                previous = self.current
                self.current = 0
                await self._observe('model.routed', {
                    'from_index': previous, 'to_index': 0, 'reason': 'spring_back',
                })
        base = self.current
        order = [(base + offset) % n for offset in range(n)]
        # Prefer unsaturated, non-cooling routes first; fall back to saturated non-cooling routes.
        ready = [idx for idx in order if self.cooldowns.remaining(self.keys[idx]) <= 0]
        unsaturated = [idx for idx in ready if not self.cooldowns.is_saturated(self.keys[idx], max_concurrency=self.route_limits[idx][0])]
        saturated = [idx for idx in ready if idx not in unsaturated]
        candidates = unsaturated + saturated
        attempted = 0
        last_fault: ModelFault | None = None
        failover_reason: str | None = None
        if candidates and candidates[0] != base:
            if self.cooldowns.remaining(self.keys[base]) > 0:
                failover_reason = 'cooldown_skip'
            else:
                failover_reason = 'concurrency_saturated'

        for index in candidates:
            key = self.keys[index]
            max_conc, min_interval = self.route_limits[index]
            if self.cooldowns.remaining(key) > 0:
                if failover_reason is None:
                    failover_reason = 'cooldown_skip'
                continue
            if index != base:
                await self._observe('model.routed', {
                    'from_index': base, 'to_index': index,
                    'reason': failover_reason or 'failover',
                })
            if self.attempts is not None:
                await self.attempts.begin_attempt()
            attempted += 1
            model = self.factories[index]()
            self._clients.append(model)
            emitted = False
            try:
                async with self.cooldowns.acquire(key, max_concurrency=max_conc, min_interval_seconds=min_interval):
                    if attempt_timeout is not None:
                        attempt_deadline = asyncio.timeout(attempt_timeout)
                        try:
                            async with attempt_deadline:
                                async with aclosing(model.stream(request)) as stream:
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
                        async with aclosing(model.stream(request)) as stream:
                            async for chunk in stream:
                                emitted |= chunk.kind in ('text', 'tool_call', 'done')
                                yield chunk
                self.cooldowns.clear(key)
                self.current = index
                if index != base:
                    self.switched_at = self.clock()
                return
            except RuntimeFault as original:
                exc = mark_output(original, emitted)
                if exc.output_started:
                    self.current = (index + 1) % n
                    self.switched_at = self.clock()
                    raise exc from None
                if exc.recovery_blocked or exc.code not in RETRYABLE:
                    raise exc from None
                if exc.code == 'model_rate_limited':
                    self.cooldowns.record_rate_limit(
                        key,
                        retry_after=exc.retry_after,
                        base_delay=self.default_rate_limit_cooldown,
                        max_delay=self.max_retry_delay,
                    )
                    allow = getattr(self.attempts, 'allow_rate_limit_retry', None)
                    if callable(allow) and n > 1:
                        allow()
                elif exc.retry_after is not None:
                    self.cooldowns.mark(key, exc.retry_after, vendor_minimum=True)
                last_fault = exc
                failover_reason = exc.code
            finally:
                await model.close()
                if model in self._clients:
                    self._clients.remove(model)

        remaining = [self.cooldowns.remaining(key) for key in self.keys]
        all_cooling = all(left > 0 for left in remaining)
        min_wait = min(remaining) if all_cooling else 0.0
        if attempted == 0:
            raise ModelFault('model_rate_limited', retry_after=min_wait if min_wait > 0 else None)
        assert last_fault is not None
        if all_cooling:
            any_vendor = any(self.cooldowns.is_vendor_minimum(key) for key in self.keys)
            if any_vendor:
                last_fault.retry_after = min_wait
        raise last_fault from None

    async def close(self):
        for model in tuple(self._clients):
            await model.close()
        self._clients.clear()
