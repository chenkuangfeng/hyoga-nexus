"""Offline Native strategy matrix. Structural measurements never imply provider cache hits."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from statistics import median
from time import perf_counter

from nexus_core.runtime import ModelMessage, ToolDefinition
from nexus_core.runtime.context import ContextBlock
from nexus_core.runtime.context_assembly import RequestContextAssembler
from nexus_context.tokens import estimate_message_tokens, estimate_tokens
from nexus_runtimes.native.models.prompt_cache import ordered_tools
from nexus_tools.public import PublicGateway
from nexus_tools.registry import RegisteredTool, ToolRegistry


class Access:
    """Count live checks while dropping the first tool halfway through each run."""
    def __init__(self):
        self.calls = 0

    async def authorize_many(self, requested):
        self.calls += 1
        return set(requested if self.calls <= 11 else requested[1:])


async def tools(size, strategy):
    registry = ToolRegistry()
    for index in range(size):
        schema = {'type': 'object', 'properties': {'query': {'type': 'string'}}}
        definition = ToolDefinition(f'lookup_{index:03}', 'lookup', schema, group='mcp')
        registry.register(RegisteredTool(definition, lambda *_: None))
    access = Access()
    gateway = PublicGateway(registry, access, {d.name: d.version for d in registry.definitions()},
                            run_id='offline', session_id='offline', tenant_id='offline')
    gateway.selection_strategy = strategy
    frozen = await gateway.definitions()
    previous, changes, times, estimates = None, 0, [], []
    for turn in range(20):
        query = ModelMessage('user', f'{turn % 5:03}')
        start = perf_counter()
        selected = await gateway.select_turn(frozen, {}, [query])
        times.append((perf_counter() - start) * 1000)
        names = [d.name for d in ordered_tools(selected)]
        assert turn < 10 or 'lookup_000' not in names
        changes += previous is not None and previous != names
        previous = names
        estimates.append(estimate_tokens(str(selected)))
    assert access.calls == 21
    return dict(strategy=strategy, tools=size, changes=changes, mean_tokens=sum(estimates) / 20,
                selection_p50_ms=round(median(times), 3))


def layout(size, version):
    """Measure stable message count when the next user turn brings new reference data."""
    assembler = RequestContextAssembler()
    messages = [ModelMessage('user' if i % 2 == 0 else 'assistant', 'history ' * 16) for i in range(size)]
    fixed = ContextBlock('agent:instructions', 'agent', 'system', 'system_static', 0, 'rules')
    previous, shared, times = (), [], []
    for turn in range(20):
        messages.append(ModelMessage('user', f'question {turn}'))
        reference = ContextBlock('memory:recall', 'memory', 'user', 'history_prefix', 10, f'note {turn}')
        start = perf_counter()
        blocks = (fixed, reference) if turn % 2 else (reference, fixed)
        view = assembler.assemble(blocks, tuple(messages), layout=version).messages
        times.append((perf_counter() - start) * 1000)
        assert view[0].content == 'rules'
        if previous:
            shared.append(next((i for i, pair in enumerate(zip(previous, view)) if pair[0] != pair[1]),
                               len(previous)))
        previous = view
        messages.append(ModelMessage('assistant', 'answer'))
    return dict(history=size, layout=version, shared_messages=median(shared),
                estimate=estimate_message_tokens(previous), assembly_p50_ms=round(median(times), 3))


if __name__ == '__main__':
    matrix = [asyncio.run(tools(n, strategy)) for n in (10, 50, 100, 500)
              for strategy in ('dynamic', 'sticky', 'stable')]
    histories = [layout(n, version) for n in (100, 1000, 10000) for version in ('v1', 'v2')]
    with ThreadPoolExecutor(max_workers=4) as pool:
        parallel = list(pool.map(layout, [1000] * 4, ['v2'] * 4))
        assert len({r['shared_messages'] for r in parallel}) == 1
    print(json.dumps(dict(turns=20, tools=matrix, histories=histories, parallel=parallel), indent=2))
