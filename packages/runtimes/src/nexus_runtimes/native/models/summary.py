"""Attach authorized model limits without leaking provider context into the Native engine."""
from nexus_core.runtime.compaction import SummaryModelLimits


class SummaryModel:
    """Delegate an existing model port while carrying immutable summary planning capabilities."""
    def __init__(self, model, limits: SummaryModelLimits):
        self.model, self.summary_limits = model, limits
        self.supports_attempt_accounting = callable(getattr(model, 'bind_attempts', None))

    def stream(self, request):
        """Forward the planned summary, including provider-default policy, without overriding it."""
        return self.model.stream(request)

    def bind_attempts(self, attempts):
        """Let transport retries charge each actual request to the owning Run."""
        if hasattr(self.model, 'bind_attempts'):
            self.model.bind_attempts(attempts)

    async def close(self):
        """Release the application-owned auxiliary model after summary generation."""
        if hasattr(self.model, 'close'):
            await self.model.close()
