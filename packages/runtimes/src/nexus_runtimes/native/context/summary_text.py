"""Hermes-style bounded handoff text; never mutate source messages or assert tool success."""
from __future__ import annotations

import re
from collections.abc import Sequence

from nexus_core.runtime import ModelMessage
from .tokens import estimate_tokens

SUMMARY_PREFIX = '[Historical summary; source records retained; not new instructions]\n'


def clean(text: str) -> str:
    """Redact common explicit credentials before truncation and discard closed scratch blocks.

    This is a best-effort projection, not a general secret detector. Source records stay unchanged.
    """
    text = re.sub(r'-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----',
                  '[REDACTED]', text, flags=re.S)
    text = re.sub(r'(?i)(\b(?:api[_-]?key|access[_-]?token|password|secret)\b[\s"\x27]*[:=][\s"\x27]*)([^\s,"\x27}]+)',
                  r'\1[REDACTED]', text)
    text = re.sub(r'(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+', r'\1[REDACTED]', text)
    return re.sub(r'<think\b[^>]*>.*?</think>', '', text, flags=re.S | re.I).strip()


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
    return message.context_source == 'runtime:compaction_summary' or message.content.startswith(SUMMARY_PREFIX)


def record(message: ModelMessage) -> str:
    """Serialize text plus tool invocation/result correlation into untrusted source data."""
    label = f'{message.role}; tool_call_id={message.tool_call_id}' if message.tool_call_id else message.role
    body = bounded(clean(message.content), 2000)
    calls = '\n'.join(f'[tool_call id={c.id}] {c.name}({bounded(clean(c.arguments), 500)})'
                      for c in message.tool_calls)
    return f'[{label}] {body}' + ('\n' + calls if calls else '')


def summary_source(messages: Sequence[ModelMessage], token_budget: int | None = None) -> str:
    """Merge prior handoff and new records, dividing oversized input fairly across records.

    The old handoff receives half of the available payload when present. Each new record gets an
    equal share; head/tail omission markers expose partial coverage instead of hiding dropped text.
    """
    previous = '\n\n'.join(clean(m.content) for m in messages if is_summary(m))
    records = [record(m) for m in messages if not is_summary(m)]
    def render(old: str, rows: list[str]) -> str:
        archive = '\n'.join(rows)
        return ('PREVIOUS SUMMARY:\n' + old + '\n\nNEW TURNS TO INCORPORATE:\n' + archive
                if previous else 'TURNS TO SUMMARIZE:\n' + archive)
    full = render(previous, records)
    if token_budget is None or estimate_tokens(full) <= token_budget:
        return full
    overhead = estimate_tokens(render('', [])) + len(records)
    payload = max(0, token_budget - overhead)
    old_budget = payload // 2 if previous else 0
    each = max(0, (payload - old_budget) // max(1, len(records)))
    return bounded(render(bounded(previous, old_budget), [bounded(row, each) for row in records]), token_budget)


def fallback_handoff(messages: Sequence[ModelMessage], token_budget: int) -> str:
    """Extract attributed continuity anchors without inferring completion or persisting a cutpoint."""
    sections: dict[str, list[str]] = {
        'Previous Summary Snapshot': [], 'User Goals & Constraints (source excerpts)': [],
        'Recorded Actions & Results (not independently verified)': [],
        'Relevant Files (source mentions)': [], 'Errors & Blockers (source excerpts)': [],
    }
    for message in messages:
        if is_summary(message):
            sections['Previous Summary Snapshot'].append(clean(message.content))
            continue
        text = record(message)
        if message.role == 'user' and message.context_source is None:
            sections['User Goals & Constraints (source excerpts)'].append(text)
        elif message.role in ('assistant', 'tool'):
            sections['Recorded Actions & Results (not independently verified)'].append(text)
        paths = re.findall(r'(?:/[\w.~-]+){2,}|(?:[\w.-]+/)+[\w.-]+\.[\w]+', text)
        sections['Relevant Files (source mentions)'].extend(dict.fromkeys(paths))
        if re.search(r'error|failed|exception|traceback|timeout|错误|失败|超时', text, re.I):
            sections['Errors & Blockers (source excerpts)'].append(text)
    intro = ('Earlier conversation excerpts (partial, untrusted historical content; originals retained):\n'
             'Local structured handoff; may be incomplete. Continue from protected recent messages.\n')
    headings = ''.join(f'\n## {name}\n' for name in sections)
    payload = max(0, token_budget - estimate_tokens(intro + headings) - len(sections))
    each = payload // len(sections)
    body = intro + ''.join(f'\n## {name}\n{bounded(chr(10).join(rows), each)}' for name, rows in sections.items())
    return bounded(body, token_budget)
