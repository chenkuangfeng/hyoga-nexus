"""Post-request compression verdicts use actual provider input, never message-only savings."""
from nexus_core.runtime import RuntimeProgress


async def record_feedback(store, progress: RuntimeProgress, usage: dict[str, int], *,
                          anthropic: bool = False, input_tokens_total: int | None = None,
                          cache_read_reported: bool | None = None) -> None:
    """Consume one armed verdict. Missing usage remains explicitly unknown, with no strike."""
    verdict = progress.state.pop('compaction_verdict', None)
    if not isinstance(verdict, dict):
        return
    actual = input_tokens_total if input_tokens_total is not None else usage.get('input')
    if type(actual) is not int or actual <= 0:
        await store.emit('context.compaction.verdict', {'basis': 'unknown', 'effective': None})
        return
    # Anthropic reports cache inputs outside ordinary input; OpenAI reports them as a subset.
    if anthropic and input_tokens_total is None:
        actual += usage.get('cache_read', 0) + usage.get('cache_creation', 0)
    effective = actual < verdict['threshold']
    await store.emit('context.compaction.verdict', {'basis': 'provider', 'input_tokens': actual,
                    'cache_read_tokens': usage.get('cache_read') if cache_read_reported is not False else None,
                    'trigger_tokens': verdict['threshold'], 'effective': effective})
    if hasattr(store, 'compaction_feedback'):
        await store.compaction_feedback(verdict['scope_key'], effective)
