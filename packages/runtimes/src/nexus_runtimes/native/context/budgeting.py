"""Hermes-style compaction thresholds and shared context/output planning.

Threshold math follows local Hermes eb1b4c5b61 ContextCompressor. Output fitting remains local and
deterministic: no vendor error prose or credentials are used to infer budgets.
"""
from __future__ import annotations

from nexus_core.runtime import ExecutionBudget, RuntimeFault


def effective_input_window(window: int, max_output: int, version: int = 1) -> int:
    """Subtract a positive output reservation; Hermes falls back to the window if none remains."""
    reserve = min(max_output, max(1, window // 5)) if version >= 2 else max_output
    available = window - max(0, reserve)
    return available if available > 0 else window


def compression_threshold(window: int, max_output: int, ratio: float, absolute: int = 0, version: int = 1) -> int:
    """Return the trigger, including Hermes' 512K/75%, 64K floor and 85% floor protection.

    `absolute=0` leaves the ratio policy in control. Positive absolute caps only lower the trigger.
    A configured ratio of 100% cannot produce an unreachable trigger at the end of the window.
    """
    available = effective_input_window(window, max_output, version)
    effective_ratio = max(ratio, 0.75) if window < 512000 else ratio
    percentage = int(available * effective_ratio)
    trigger = max(percentage, 64000)
    protected = int(available * 0.85)
    if trigger > percentage and trigger > protected:
        trigger = max(percentage, protected)
    if trigger >= available:
        trigger = max(1, min(protected, available - 1))
    return max(1, min(trigger, absolute)) if absolute > 0 else max(1, trigger)


def context_margin(window: int) -> int:
    """Keep 64 estimated tokens free, scaling down for tiny test/local windows."""
    return min(64, max(0, window // 20))


def request_input_allowance(budget: ExecutionBudget, used: int, version: int = 1) -> tuple[int, int | None]:
    """Bound input by both the model window and the optional remaining cumulative Run allowance.

    Output/window equality uses the full-window fallback, then reserves framing slack and at least
    one output token. The exact output cap is computed only once the actual input view is known.
    """
    window = budget.max_context_tokens
    allowance = min(effective_input_window(window, budget.max_output_tokens, version), window - context_margin(window) - 1)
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
