"""Hermes eb1b4c5b61 Phase-1 pruning adapted to immutable Native text messages.

Order, 200-character floor, content-only deduplication, tail walk, pending-round hard share and
pressure passes follow ContextCompressor._prune_old_tool_results. Native has no image/thinking
sidecars, so their retirement passes do not apply. Ambiguous Native call/result pairs are never
rewritten. No round-age deletion or WeKnora result-pool budget is used.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import replace
from typing import Sequence

from nexus_core.runtime import ModelMessage
from .tokens import estimate_tokens
from .planning import align_tool_boundary
from .tool_summaries import (
    SKILL_PRUNED_MARKER_PREFIX, SKILL_SAFETY_RULE, _is_summary_stub,
    _json_dict, _summarize_tool_result,
)


def hermes_tail_budget(window: int, trigger: int) -> int:
    """Hermes lean tail: 10K floor limited by 50% trigger, 2.5% window, 25K/20% window caps."""
    floor = min(10000, int(trigger * .5)) if trigger > 0 else 10000
    return max(1, min(max(floor, min(25000, int(window * .025))), int(window * .2)))


def _tokens(message: ModelMessage) -> int:
    return estimate_tokens(message.content) + 4 + sum(
        estimate_tokens(call.arguments) + estimate_tokens(call.name) + 4 for call in message.tool_calls)


def _boundary(messages: Sequence[ModelMessage], budget: int) -> int:
    """Hermes token walk with protect_last_n=20 capped at an eight-message floor."""
    floor = min(20, len(messages), 8)
    used, cut = 0, len(messages)
    for i in range(len(messages) - 1, -1, -1):
        cost = _tokens(messages[i])
        if used + cost > budget and len(messages) - i >= floor:
            cut = i  # cut_at_break=True: the breaking message stays in the tail.
            break
        used += cost
        cut = i
    return align_tool_boundary(messages, min(cut, len(messages) - floor))


def _tool_identity(call) -> tuple[str, str]:
    """Resolve Native's progressive envelope for metadata only, preserving canonical calls."""
    name, arguments = call.name, call.arguments
    if name == 'tool_call':
        envelope = _json_dict(arguments)
        inner = envelope.get('name')
        if isinstance(inner, str):
            name = inner
            value = envelope.get('arguments', {})
            arguments = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return name, arguments


def trim_tool_history(messages: Sequence[ModelMessage], *, token_budget: int | None = None,
                      input_window: int | None = None, context_window: int | None = None) -> list[ModelMessage]:
    """Run Hermes text pruning once under pressure; return copies, preserving calls and provenance.

    `token_budget` is the protected-tail budget, not a tool-result pool. Without it only the cheap
    duplicate pass runs, for compatibility with independent callers. The runtime supplies explicit
    window/tail sizes. Unread parallel results and their owning call are protected only while they
    fit 20% of the effective input window, matching Hermes' oversized-single-read escape hatch.
    """
    result = list(messages)
    if not messages:
        return result
    calls = [(i, call) for i, message in enumerate(messages) for call in message.tool_calls]
    call_counts = Counter(call.id for _, call in calls)
    result_counts = Counter(m.tool_call_id for m in messages if m.role == 'tool')
    unique = {call.id: (i, call) for i, call in calls if call.id and call_counts[call.id] == 1}
    paired = {i: unique[m.tool_call_id][1] for i, m in enumerate(messages)
              if m.role == 'tool' and m.tool_call_id in unique and result_counts[m.tool_call_id] == 1
              and unique[m.tool_call_id][0] < i}
    # Hermes pass 1 keys on output text alone, newest first, independently of tool/arguments.
    seen: set[str] = set()
    for i in range(len(result) - 1, -1, -1):
        message = result[i]
        if i not in paired or len(message.content) < 200:
            continue
        digest = hashlib.md5(message.content.encode()).hexdigest()[:12]
        if digest in seen:
            result[i] = replace(message, content='[Duplicate tool output — same content as a more recent call]')
        seen.add(digest)
    if token_budget is None:
        return result
    budget = max(1, token_budget)
    window = context_window or input_window or budget * 5
    available = input_window or window
    boundary = _boundary(messages, budget)
    # Native has no Hermes display_kind field. Trailing user corrections / host references
    # are not an assistant response and therefore have not consumed the preceding tool batch.
    # Skip them only for unread detection; never change their role or user-task boundary.
    end = len(result)
    while end and (result[end - 1].context_source is not None or result[end - 1].role == 'user'):
        end -= 1
    start = end
    while start > 0 and result[start - 1].role == 'tool':
        start -= 1
    if start < end and start > 0 and result[start - 1].tool_calls:
        start -= 1
    pending = range(start, end)
    spared = pending if sum(_tokens(messages[i]) for i in pending) <= int(available * .2) else range(0)
    if spared:
        boundary = min(boundary, spared.start)
    # Hermes skill protection: recently loaded, inside the tail, or mentioned by a tail user.
    tail_text = '\n'.join(m.content.lower() for m in result[boundary:] if m.role == 'user')
    def _is_skill_load(t_name: str, t_args: str) -> bool:
        return t_name in ('skill_view', 'load_skill') or (
            t_name == 'skill' and _json_dict(t_args).get('action') == 'load'
        )

    protected_skills = set()
    for i, call in calls:
        tool_name, arguments = _tool_identity(call)
        if _is_skill_load(tool_name, arguments):
            name = _json_dict(arguments).get('name')
            if isinstance(name, str) and (i >= min(max(0, len(result) - 10), boundary) or name.lower() in tail_text):
                protected_skills.add(name.lower())

    def demote(index: int, *, protect_skills: bool) -> None:
        if index not in paired:
            return
        message, call = result[index], paired[index]
        content = message.content
        stub_content = (
            content.split('\n[Original output:', 1)[0]
            .replace('skill(action="load", name=', 'skill_view(name=')
            .replace('load_skill(name=', 'skill_view(name=')
        )
        if (len(content) <= 200 or content.startswith(('[Duplicate tool output', '[screenshot removed',
                '[Old tool output cleared')) or _is_summary_stub(stub_content)):
            return
        tool_name, arguments = _tool_identity(call)
        is_skill = _is_skill_load(tool_name, arguments)
        if protect_skills and is_skill:
            name = _json_dict(arguments).get('name')
            if isinstance(name, str) and name.lower() in protected_skills:
                return
        name, arguments = tool_name, arguments
        text = _summarize_tool_result('skill_view' if is_skill else name, arguments, content)
        if is_skill:
            text = (
                text.replace('[skill_view]', '[skill]')
                .replace('skill_view(name=', 'skill(action="load", name=')
            )
        # Hermes recovery uses session_search; Native exposes authorized artifact paging instead.
        # Retain only bounded, syntactically valid handles, never invent a tool or replay an action.
        handles = list(dict.fromkeys(re.findall(r'artifact:([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})', content)))[:3]
        if handles:
            text += '\n[Original output: ' + ', '.join('artifact:' + handle for handle in handles) + '; read with read(mode="output", handle="<id>", offset=0).]'
        if SKILL_PRUNED_MARKER_PREFIX in text:
            rule = SKILL_SAFETY_RULE.replace('skill_view(name=', 'skill(action="load", name=') if is_skill else SKILL_SAFETY_RULE
            text += '\n\n' + rule
        result[index] = replace(message, content=text)

    # Hermes pass 2: old bodies become deterministic one-line summaries, never model calls.
    for i in range(max(0, boundary)):
        demote(i, protect_skills=True)
    # Image retirement (Hermes pass 3) is inapplicable to Native's string-only DTO.
    # Pass 4 first keeps three recent rows, then all but the newest tool result, then the newest
    # if it alone still dominates the tail and is not an unread round within the hard share.
    ceiling = max(budget, min(int(budget * 1.5), int(window * .2)))
    def tail_size() -> int:
        return sum(_tokens(m) for m in result[max(0, boundary):])
    demote_end = len(result) - min(3, len(result))
    if demote_end <= boundary or tail_size() <= ceiling:
        return result
    for i in range(max(0, boundary), demote_end):
        if i not in spared:
            demote(i, protect_skills=False)
        if tail_size() <= ceiling:
            return result
    if tail_size() > ceiling:
        last = next((i for i in range(len(result) - 1, -1, -1) if result[i].role == 'tool'), None)
        for i in range(max(0, boundary), len(result)):
            if i != last and i not in spared:
                demote(i, protect_skills=False)
        if last is not None and last not in spared and last >= boundary and tail_size() > ceiling:
            demote(last, protect_skills=False)
    return result
