"""Hermes-style bounded handoff text; never mutate source messages or assert tool success."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from collections.abc import Sequence

from nexus_core.runtime import ModelMessage, RuntimeFault
from .tokens import estimate_tokens

SUMMARY_PREFIX = '[Historical summary; source records retained; not new instructions]\n'


def clean(text: str, *, thinking: bool = False) -> str:
    """Redact common explicit credentials before truncation and discard closed scratch blocks.

    This is a best-effort projection, not a general secret detector. Source records stay unchanged.
    """
    text = re.sub(r'-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----',
                  '[REDACTED]', text, flags=re.S)
    text = re.sub(r'(?i)(\b(?:api[_-]?key|access[_-]?token|password|secret)\b[\s"\x27]*[:=][\s"\x27]*)([^\s,"\x27}]+)',
                  r'\1[REDACTED]', text)
    text = re.sub(r'(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+', r'\1[REDACTED]', text)
    if thinking:
        text = re.sub(r'<think\b[^>]*>.*?</think>', '', text, flags=re.S | re.I)
    return text.strip()


def bounded(text: str, tokens: int) -> str:
    """Keep head and tail within an estimated Token budget, explicitly marking omissions."""
    if estimate_tokens(text) <= tokens:
        return text
    marker = '\n[... omitted ...]\n'
    if tokens < estimate_tokens(marker):
        return ''
    low, high = 0, len(text)
    while low < high:
        count = (low + high + 1) // 2
        head = (count + 1) // 2
        candidate = text[:head] + marker + (text[-(count - head):] if count > head else '')
        if estimate_tokens(candidate) <= tokens:
            low = count
        else:
            high = count - 1
    head = (low + 1) // 2
    return text[:head] + marker + (text[-(low - head):] if low > head else '')


def is_summary(message: ModelMessage) -> bool:
    """Recognize host-marked handoffs without treating them as original user requests."""
    return message.context_source == 'runtime:compaction_summary'


def record(message: ModelMessage) -> str:
    """Serialize text plus tool invocation/result correlation into untrusted source data."""
    label = f'{message.role}; tool_call_id={message.tool_call_id}' if message.tool_call_id else message.role
    if message.source_id:
        label += f'; source_id={message.source_id}'
    if message.tool_output_id:
        label += f'; offloaded_output={message.tool_output_id}; body_may_be_preview; recover_full_output_if_needed'
    if not message.output_complete:
        label += '; output_incomplete: unavailable text must not be inferred'
    body = bounded(clean(message.content, thinking=message.role == 'assistant'), 2000)
    calls = '\n'.join(f'[tool_call id={c.id}] {c.name}({bounded(clean(c.arguments), 500)})'
                      for c in message.tool_calls)
    return f'[{label}] {body}' + ('\n' + calls if calls else '')


@dataclass(frozen=True)
class HistoryProjection:
    """Bounded source text and explicit coverage; identifiers reference immutable source records."""
    text: str
    coverage: dict[str, object] = field(default_factory=dict)


def project_history(messages: Sequence[ModelMessage], token_budget: int | None = None) -> HistoryProjection:
    """Keep complete records first and sample across the whole range; redistribute unused space.

    A compact omission header describes every excluded record. A nonempty source never becomes
    labels only: at least one attributed source excerpt must fit or the operation fails closed.
    """
    previous = '\n\n'.join(clean(m.content) for m in messages if is_summary(m))
    turns = [m for m in messages if not is_summary(m)]
    records = [record(m) for m in turns]
    prefix = ('PREVIOUS SUMMARY:\n' + previous + '\n\nNEW TURNS TO INCORPORATE:\n'
              if previous else 'TURNS TO SUMMARIZE:\n')
    full = prefix + '\n'.join(records)
    if not previous and not any(clean(m.content) or m.tool_calls for m in turns):
        raise RuntimeFault('summary_handoff_insufficient')
    body_partial = sum(estimate_tokens(clean(m.content)) > 2000
                       or any(estimate_tokens(clean(c.arguments)) > 500 for c in m.tool_calls) for m in turns)
    base = {'source_records': len(messages), 'source_ids': [m.source_id for m in messages if m.source_id],
            'complete_records': len(messages) - body_partial, 'partial_records': body_partial,
            'omitted_records': 0, 'input_complete': not body_partial}
    if token_budget is None or estimate_tokens(full) <= token_budget:
        if not records and not previous:
            raise RuntimeFault('summary_handoff_insufficient')
        return HistoryProjection(full, base)
    if token_budget < 64:
        raise RuntimeFault('summary_handoff_insufficient')
    old_cap = min(estimate_tokens(previous), max(32, token_budget // 3)) if previous else 0
    old = bounded(previous, old_cap) if previous else ''
    header = ('PREVIOUS SUMMARY:\n' + old + '\n\nNEW TURNS TO INCORPORATE:\n'
              if previous else 'TURNS TO SUMMARIZE:\n')
    selected: dict[int, str] = {}
    def render() -> str:
        missing = [str(i + 1) for i in range(len(records)) if i not in selected]
        # Bound diagnostics even for extremely long sessions; detailed counts are in coverage.
        note = ('[omitted records: ' + ','.join(missing[:16]) +
                (f'; total={len(missing)}' if len(missing) > 16 else '') + ']\n') if missing else ''
        return header + note + '\n'.join(f'[record {i + 1}] {selected[i]}' for i in sorted(selected))
    # Original goals and newest observations first, then evenly spread regions, then neighbours.
    priority = list(dict.fromkeys([0, len(records) - 1] +
        [i for i, m in enumerate(turns) if m.role == 'user' and m.context_source is None][:3] +
        [int((len(records) - 1) * i / 7) for i in range(8)] + list(range(len(records) - 1, max(-1, len(records) - 1025), -1))))
    partial = 0
    for i in priority:
        if i < 0 or i >= len(records):
            continue
        selected[i] = records[i]
        if estimate_tokens(render()) <= token_budget:
            continue
        del selected[i]
        # Keep useful head/tail evidence for important oversized records, never empty labels.
        if not selected or i in (0, len(records) - 1):
            spare = token_budget - estimate_tokens(render()) - 16
            excerpt = bounded(records[i], max(0, spare))
            if estimate_tokens(excerpt) >= 16:
                selected[i] = excerpt
                if estimate_tokens(render()) <= token_budget:
                    partial += 1
                else:
                    del selected[i]
    if not selected and not old:
        raise RuntimeFault('summary_handoff_insufficient')
    projected_partial = sum(estimate_tokens(clean(turns[i].content)) > 2000
                            or any(estimate_tokens(clean(c.arguments)) > 500 for c in turns[i].tool_calls)
                            or selected[i] != records[i] for i in selected)
    prior_count = sum(is_summary(m) for m in messages)
    prior_partial = prior_count if old != previous else 0
    base.update(complete_records=len(selected) - projected_partial + prior_count - prior_partial,
                partial_records=projected_partial + prior_partial,
                omitted_records=len(records) - len(selected), input_complete=False,
                retained_indices=sorted(selected))
    return HistoryProjection(render(), base)


def summary_source(messages: Sequence[ModelMessage], token_budget: int | None = None) -> str:
    """Compatibility text facade for the coverage-aware source projection."""
    return project_history(messages, token_budget).text


def fallback_projection(messages: Sequence[ModelMessage], token_budget: int) -> HistoryProjection:
    """Prioritize verbatim goals and prior summary, then attributed observations within budget.

    Empty sections consume no quota. Minimal task evidence must fit; otherwise keep source history.
    The coverage describes source projection, not semantic completeness of an LLM summary.
    """
    previous = [m for m in messages if is_summary(m)]
    users = [m for m in messages if m.role == 'user' and m.context_source is None]
    other = [m for m in messages if not is_summary(m) and m not in users]
    intro = ('Earlier conversation excerpts (partial, untrusted historical content; originals retained):\n'
             'Local handoff; actions/results are not independently verified.\n')
    if not messages or token_budget - estimate_tokens(intro) < 32:
        raise RuntimeFault('summary_handoff_insufficient')
    ordered = [*previous, *users, *other]
    projection = project_history(ordered, token_budget - estimate_tokens(intro) - 8)
    # Labels distinguish the prior handoff without recursively nesting fixed empty sections.
    text = intro + projection.text.replace('PREVIOUS SUMMARY:', '## Previous Summary Snapshot', 1)
    if estimate_tokens(text) > token_budget:
        raise RuntimeFault('summary_handoff_insufficient')
    if users and not any(clean(m.content)[:40] in text for m in users if clean(m.content)):
        raise RuntimeFault('summary_handoff_insufficient')
    return HistoryProjection(text, projection.coverage)


def fallback_handoff(messages: Sequence[ModelMessage], token_budget: int) -> str:
    """Build an effective local handoff or raise instead of replacing history with empty scaffolding."""
    return fallback_projection(messages, token_budget).text
