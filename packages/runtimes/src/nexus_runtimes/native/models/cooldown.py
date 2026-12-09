"""Process-local, dependency-injected rate-limit cooldown and concurrency gate for model routes.

No platform imports and no module-level mutable globals: workers create one instance per
process/loop and inject it into model routing so concurrent Runs, sub-agents and compaction
summaries share provider rate-limit backoff state, static pacing limits and AIMD adaptive
concurrency without hammering cooled-down routes.
"""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import threading
import time


@dataclass
class _Entry:
    """Cooldown deadline and consecutive rate-limit streak for one route key."""
    until: float
    streak: int
    last_at: float
    vendor_minimum: bool = False


@dataclass
class _Gate:
    """Per-route in-flight concurrency, adaptive AIMD limit and pacing timestamps."""
    in_flight: int = 0
    adaptive_limit: int = 0
    last_dispatch: float | None = None
    last_used: float = 0.0
    waiters: deque[asyncio.Future] = field(default_factory=deque)


class CooldownRegistry:
    """Thread-safe bounded map of route key -> cooldown window & adaptive concurrency gate."""

    MAX_ENTRIES = 1024
    #: Release AIMD throttling once the adaptive limit recovers past this concurrency level.
    ADAPTIVE_RELEASE_THRESHOLD = 4

    def __init__(self, *, clock=time.monotonic, default_max_concurrency: int = 0,
                 default_min_interval_seconds: float = 0.0):
        self._clock = clock
        self._default_max_concurrency = max(0, int(default_max_concurrency))
        self._default_min_interval = max(0.0, float(default_min_interval_seconds))
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._gates: dict[str, _Gate] = {}

    def _prune_locked(self, now: float) -> None:
        if len(self._entries) > self.MAX_ENTRIES:
            expired = [key for key, entry in self._entries.items() if entry.until <= now and now - entry.last_at > 600]
            for key in expired:
                self._entries.pop(key, None)
            if len(self._entries) > self.MAX_ENTRIES:
                ordered = sorted(self._entries.items(), key=lambda item: item[1].until)
                for key, _ in ordered[:len(self._entries) - self.MAX_ENTRIES]:
                    self._entries.pop(key, None)
        if len(self._gates) > self.MAX_ENTRIES:
            idle = [key for key, gate in self._gates.items()
                    if gate.in_flight == 0 and not gate.waiters and now - gate.last_used > 600]
            for key in idle:
                self._gates.pop(key, None)

    def _gate_locked(self, key: str, now: float) -> _Gate:
        gate = self._gates.get(key)
        if gate is None:
            gate = _Gate(last_used=now)
            self._gates[key] = gate
        else:
            gate.last_used = now
        return gate

    def _effective_limit_locked(self, key: str, max_concurrency: int = 0) -> int:
        limits = []
        static_limit = max(0, int(max_concurrency)) or self._default_max_concurrency
        if static_limit > 0:
            limits.append(static_limit)
        gate = self._gates.get(key)
        if gate is not None and gate.adaptive_limit > 0:
            limits.append(gate.adaptive_limit)
        return min(limits) if limits else 0

    @staticmethod
    def _wake_waiters_locked(gate: _Gate, count: int = 1) -> None:
        woken = 0
        while gate.waiters and woken < count:
            waiter = gate.waiters.popleft()
            if waiter.done():
                continue
            try:
                waiter.get_loop().call_soon_threadsafe(waiter.set_result, None)
                woken += 1
            except RuntimeError:
                continue

    def remaining(self, key: str) -> float:
        """Seconds remaining in the active cooldown for ``key`` (0.0 when ready)."""
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return 0.0
            left = entry.until - now
            return left if left > 0 else 0.0

    def is_vendor_minimum(self, key: str) -> bool:
        """Return True when the active cooldown comes from an explicit upstream Retry-After."""
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            return entry is not None and entry.until > now and entry.vendor_minimum

    def is_saturated(self, key: str, *, max_concurrency: int = 0) -> bool:
        """Return True when ``key`` is currently at or above its active concurrency limit."""
        with self._lock:
            limit = self._effective_limit_locked(key, max_concurrency)
            if limit <= 0:
                return False
            gate = self._gates.get(key)
            return gate is not None and gate.in_flight >= limit

    def adaptive_limit(self, key: str) -> int:
        """Inspect current AIMD adaptive concurrency cap for ``key`` (0 means unrestricted)."""
        with self._lock:
            gate = self._gates.get(key)
            return gate.adaptive_limit if gate is not None else 0

    def mark(self, key: str, delay: float, *, vendor_minimum: bool = False) -> float:
        """Monotonically extend cooldown for ``key`` by at least ``delay`` seconds."""
        if delay <= 0:
            return self.remaining(key)
        now = self._clock()
        with self._lock:
            existing = self._entries.get(key)
            target = now + delay
            if existing is None:
                self._entries[key] = _Entry(until=target, streak=1, last_at=now, vendor_minimum=vendor_minimum)
            else:
                if target > existing.until:
                    existing.until = target
                    existing.vendor_minimum = vendor_minimum
                elif vendor_minimum:
                    existing.vendor_minimum = True
                existing.last_at = now
            self._prune_locked(now)
            return max(0.0, self._entries[key].until - now)

    def record_rate_limit(self, key: str, *, retry_after: float | None = None,
                          base_delay: float = 2.0, max_delay: float = 120.0) -> float:
        """Record a ``model_rate_limited`` event, engage AIMD cap=1, and return active cooldown.

        When the provider supplies ``retry_after``, that exact minimum is honored without
        shortening. Otherwise an exponential backoff based on the consecutive streak is used.
        """
        now = self._clock()
        reset_window = max(60.0, max_delay * 2)
        with self._lock:
            existing = self._entries.get(key)
            if existing is None or now - existing.last_at > reset_window:
                streak = 1
            else:
                streak = min(existing.streak + 1, 16)
            vendor_minimum = retry_after is not None and retry_after > 0
            if vendor_minimum:
                delay = retry_after
            elif base_delay > 0 and max_delay > 0:
                delay = min(max_delay, base_delay * (2 ** (streak - 1)))
            else:
                delay = 0.0
            target = now + delay if delay > 0 else (existing.until if existing else now)
            if existing is None:
                if delay > 0:
                    self._entries[key] = _Entry(until=target, streak=streak, last_at=now, vendor_minimum=vendor_minimum)
            else:
                existing.streak = streak
                existing.last_at = now
                if target > existing.until:
                    existing.until = target
                    existing.vendor_minimum = vendor_minimum
                elif vendor_minimum:
                    existing.vendor_minimum = True
            # Clamp concurrency to serial probe (1) on rate-limit to prevent post-cooldown herds.
            gate = self._gate_locked(key, now)
            gate.adaptive_limit = 1
            self._prune_locked(now)
            current = self._entries.get(key)
            return max(0.0, current.until - now) if current is not None else 0.0

    def clear(self, key: str) -> None:
        """Clear cooldown/streak and gradually relax AIMD concurrency after a successful call."""
        now = self._clock()
        with self._lock:
            self._entries.pop(key, None)
            gate = self._gates.get(key)
            if gate is not None and gate.adaptive_limit > 0:
                next_limit = gate.adaptive_limit * 2
                gate.adaptive_limit = 0 if next_limit > self.ADAPTIVE_RELEASE_THRESHOLD else next_limit
                gate.last_used = now
                wake = len(gate.waiters) if gate.adaptive_limit == 0 else max(1, gate.adaptive_limit - gate.in_flight)
                self._wake_waiters_locked(gate, wake)

    @asynccontextmanager
    async def acquire(self, key: str, *, max_concurrency: int = 0, min_interval_seconds: float = 0.0):
        """Acquire a concurrency and pacing slot for ``key``; cancellable without leaking slots."""
        interval = max(float(min_interval_seconds), self._default_min_interval)
        while True:
            waiter: asyncio.Future | None = None
            sleep_for = 0.0
            now = self._clock()
            with self._lock:
                gate = self._gate_locked(key, now)
                limit = self._effective_limit_locked(key, max_concurrency)
                if limit > 0 and gate.in_flight >= limit:
                    waiter = asyncio.get_running_loop().create_future()
                    gate.waiters.append(waiter)
                elif interval > 0 and gate.last_dispatch is not None and gate.last_dispatch + interval > now:
                    sleep_for = (gate.last_dispatch + interval) - now
                else:
                    gate.in_flight += 1
                    gate.last_dispatch = now
                    gate.last_used = now
                    break
            if waiter is not None:
                try:
                    await waiter
                except BaseException:
                    with self._lock:
                        try:
                            gate.waiters.remove(waiter)
                        except ValueError:
                            pass
                    raise
            else:
                await asyncio.sleep(sleep_for)
        try:
            yield
        finally:
            with self._lock:
                gate = self._gates.get(key)
                if gate is not None:
                    gate.in_flight = max(0, gate.in_flight - 1)
                    gate.last_used = self._clock()
                    self._wake_waiters_locked(gate, 1)
