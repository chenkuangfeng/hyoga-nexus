"""Single automatic compaction rule and deterministic request input/output planning.

Model capacity is resolved by the host; provider error prose never changes configured limits.
"""
from __future__ import annotations

from nexus_core.runtime import ExecutionBudget, RuntimeFault


def effective_input_window(window: int, max_output: int) -> int:
    """Reserve at most a fifth for planning; actual main output uses the remainder."""
    return max(1, window - min(max_output, max(1, window // 5)))


def compression_threshold(window: int, max_output: int,
                          percent: int = ExecutionBudget.compaction_threshold_percent) -> int:
    """Return the configured percentage of usable input, in whole tokens."""
    return max(1, effective_input_window(window, max_output) * percent // 100)


def context_margin(window: int) -> int:
    """Keep 64 estimated tokens free, scaling down for tiny test/local windows."""
    return min(64, max(0, window // 20))


def request_input_allowance(budget: ExecutionBudget, used: int) -> tuple[int, int | None]:
    """Bound input by both the model window and the optional remaining cumulative Run allowance.

    Planning reserves at most a fifth of the window, with framing slack and at least
    one output token. The exact output cap is computed only once the actual input view is known.
    """
    window = budget.max_context_tokens
    allowance = min(effective_input_window(window, budget.max_output_tokens), window - context_margin(window) - 1)
    remaining = budget.max_tokens - used if budget.max_tokens > 0 else None
    if remaining is not None:
        reserved = min(budget.max_output_tokens, max(256, remaining // 8))
        if remaining <= reserved:
            raise RuntimeFault('budget_exhausted', details={
                'reason': 'request_tokens', 'used': reserved, 'limit': max(0, remaining)})
        allowance = min(allowance, remaining - reserved)
    if allowance <= 0:
        raise RuntimeFault('model_context_exceeded', details={
            'reason': 'input_tokens', 'used': 1, 'limit': max(0, allowance)})
    return allowance, remaining


def output_token_cap(budget: ExecutionBudget, input_tokens: int, remaining: int) -> int:
    """Fit configured generation into both the actual context remainder and caller's output quota."""
    available = budget.max_context_tokens - input_tokens - context_margin(budget.max_context_tokens)
    if available <= 0:
        raise RuntimeFault('model_context_exceeded', details={
            'reason': 'input_tokens', 'used': input_tokens + context_margin(budget.max_context_tokens) + 1,
            'limit': budget.max_context_tokens})
    if remaining <= 0:
        raise RuntimeFault('budget_exhausted', details={
            'reason': 'request_tokens', 'used': 1, 'limit': max(0, remaining)})
    return min(budget.max_output_tokens, remaining, available)
