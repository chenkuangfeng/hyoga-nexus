"""Persist context operations separately from billable model requests.

Snapshots use the existing authorized trajectory store. Standalone runtimes without that optional
store capability keep their existing behavior. All token sizes here are sending-view estimates.
"""
from __future__ import annotations


class CompactionTrace:
    """Own one operation record and metadata shared with its optional summary request."""

    def __init__(self, store, progress, turn: int, before: int, *, reason: str,
                 trigger: int | None = None, target: int | None = None):
        self.store, self.progress, self.turn = store, progress, turn
        self.record_id: str | None = None
        self.metadata = {'reason': reason, 'tokens_before': before, 'trigger_tokens': trigger,
                         'target_tokens': target}
        self.strategy = 'bounded_excerpts'
        self.degraded_reason: str | None = None

    async def start(self) -> None:
        """Persist before doing work so a running/interrupted operation remains inspectable."""
        if hasattr(self.store, 'start_trajectory_record'):
            self.record_id = await self.store.start_trajectory_record(
                self.turn, 1, self.metadata['tokens_before'], {'compaction': self.metadata},
                purpose='context_compaction')

    async def finish(self, after: int, omitted: int, text: str = '', *, error: str | None = None) -> None:
        """Complete without recording model usage; the child summary record owns that usage."""
        if self.record_id is not None:
            await self.store.finish_trajectory_record(self.record_id, {'compaction': {
                **self.metadata, 'tokens_after': after, 'omitted_messages': omitted,
                'strategy': self.strategy, 'degraded_reason': self.degraded_reason,
                'changed': after < self.metadata['tokens_before']}, 'text': text}, {},
                self.progress.tokens, 'failed' if error else 'completed', error)


def changed_context_text(before, after) -> str:
    """Return generated summary/excerpts only; do not duplicate protected source exchanges."""
    return '\n\n'.join(message.content for message in after if message not in before)
