"""Cooperative cancellation shared by model, backoff and tool boundaries."""
import asyncio
from nexus_core.runtime import RuntimeFault
from nexus_core.runtime.cancellation import cancellable as cancellable

class CancellationToken:
    def __init__(self):
        self._event = asyncio.Event()

    def cancel(self):
        self._event.set()

    def check(self):
        if self._event.is_set():
            raise RuntimeFault('cancelled')

    async def wait(self):
        await self._event.wait()
