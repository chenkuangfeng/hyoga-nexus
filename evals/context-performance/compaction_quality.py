"""Reproducible synthetic history retention and optional real-model follow-up evaluation.

Online ports are injected by a caller-owned factory so existing authorization/credential resolution
stays in the application. Reports contain metrics and synthetic case IDs, never provider keys.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
from pathlib import Path
import time

from nexus_core.runtime import ModelMessage, ModelRequest, RuntimeFault, RuntimeProgress, ToolCall
from nexus_core.runtime.budgets import ExecutionBudget
from nexus_runtimes.native.engine.cancellation import CancellationToken
from nexus_runtimes.native.context.summary_text import project_history, fallback_handoff
from nexus_runtimes.native.context.tokens import estimate_tokens
from nexus_runtimes.native.context.compaction import compact


def cases():
    """Fixed synthetic facts; append new cases instead of silently changing an existing baseline."""
    return [
        ('many-records-v1', [ModelMessage('user', f'FACT-{i}: ' + 'x' * 300) for i in range(300)],
         ['FACT-0', 'FACT-299'], 1200),
        ('early-constraint-v1', [ModelMessage('user', 'CONSTRAINT: keep API compatible'),
         *[ModelMessage('assistant', f'checked file {i}') for i in range(100)]], ['keep API compatible'], 600),
        ('tool-evidence-v1', [ModelMessage('user', 'verify release'),
         ModelMessage('assistant', '', tool_calls=(ToolCall('c1', 'pytest', '{"path":"tests/test_api.py"}'),)),
         ModelMessage('tool', 'exit=0; 12 passed', tool_call_id='c1')], ['pytest', '12 passed', 'c1'], 1200),
        ('cjk-constraint-v1', [ModelMessage('user', '必须保留原始消息，不得重放已执行工具'),
         *[ModelMessage('assistant', '检查文件路径 packages/core/runtime.py') for _ in range(70)]],
         ['不得重放已执行工具'], 600),
    ]


class EvaluationStore:
    """In-memory metrics for synthetic data, not a production source or credential authority."""
    def __init__(self): self.events = []
    async def emit(self, kind, payload): self.events.append((kind, payload))
    async def save_progress(self, progress): pass


def offline():
    rows = []
    for key, messages, facts, budget in cases():
        result = project_history(messages, budget)
        rows.append({'case': key, 'mode': 'offline_projection',
            'tokens': estimate_tokens(result.text), 'budget': budget,
            'expected_anchors': len(facts), 'retained_anchors': sum(f in result.text for f in facts),
            'coverage': {k: v for k, v in result.coverage.items() if k != 'source_ids'}})
    try:
        fallback_handoff([ModelMessage('user', 'Do not change the API')], 64)
        safe = False
    except RuntimeFault:
        safe = True
    return {'mode': 'offline_structural_only', 'model_quality_measured': False,
            'tiny_handoff_rejected': safe, 'cases': rows}


async def online(factory):
    """Evaluate summary then follow-up with an application-authorized ModelPort supplied by factory.

    The factory must enforce per-attempt authorization, credential and network policy. This runner
    does not read credentials or bypass application access checks. Each case has a finite token cap.
    """
    model = factory()
    rows = []
    try:
        for key, history, facts, _ in cases():
            progress, store = RuntimeProgress(), EvaluationStore()
            started = time.monotonic()
            messages = [ModelMessage('system', 'Keep verified historical facts.'), *history,
                        ModelMessage('user', 'Continue with the recorded task constraints.')]
            result, removed = await compact(model, messages, 8000, CancellationToken(),
                ExecutionBudget(max_context_tokens=10000, max_output_tokens=1200, max_tokens=18000),
                progress, store, high=100, low=2000)
            # The follow-up asks exact synthetic anchors; exact matching is a reproducible proxy,
            # not a general semantic correctness score.
            question = 'Return the earliest user constraint and newest numbered FACT, if present; include tool verification evidence.'
            answer, usage = '', 0
            async with asyncio.timeout(60):
                async for chunk in model.stream(ModelRequest((*result, ModelMessage('user', question)), (), 600)):
                    if chunk.kind == 'text': answer += chunk.text
                    elif chunk.kind == 'usage': usage = max(usage, chunk.total_tokens)
            rows.append({'case': key, 'mode': 'injected_model_followup', 'removed_records': removed,
                'summary_tokens': progress.tokens, 'followup_tokens': usage,
                'elapsed_seconds': round(time.monotonic() - started, 3),
                'expected_anchors': len(facts), 'recalled_exact_anchors': sum(f in answer for f in facts),
                'degraded_reasons': [p['reason'] for k, p in store.events if k == 'context.summary_degraded']})
    finally:
        if hasattr(model, 'close'): await model.close()
    return {'mode': 'injected_model_followup', 'quality_proxy_collected': True, 'real_provider_verified': False,
            'scoring': 'exact synthetic anchor proxy', 'cases': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', type=Path, required=True)
    parser.add_argument('--model-factory', help='Explicit application-authorized module:function; omission is offline only')
    args = parser.parse_args()
    if args.model_factory:
        module, name = args.model_factory.split(':', 1)
        result = asyncio.run(online(getattr(importlib.import_module(module), name)))
    else:
        result = offline()
    args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'mode': result['mode'], 'cases': len(result['cases'])}))


if __name__ == '__main__': main()
