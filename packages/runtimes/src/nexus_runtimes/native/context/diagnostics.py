"""Run-local logical prefix comparisons. Never persist content, hashes or provider keys."""
from time import perf_counter

from nexus_context.tokens import estimate_message_tokens, estimate_tokens


def elapsed(start):
    return round((perf_counter() - start) * 1000, 3)


def layer(source):
    """Classify host labels only. User text cannot opt into a different layer."""
    if source.startswith(('skills:', 'knowledge:')):
        return source.split(':')[0]
    if source.startswith('memory:'):
        return 'resident' if source in ('memory:resident', 'memory:external_snapshot') else 'recall'
    if source == 'runtime:working_memory':
        return 'working'
    if source in ('runtime:compaction_summary', 'session:checkpoint'):
        return 'summary'
    return 'dynamic'


class RequestDiagnostics:
    """Compare adjacent logical requests inside this invocation, including retries."""

    def __init__(self, store):
        self.blocks = getattr(getattr(store, 'context', None), 'context_blocks', ())
        self.previous = None

    def measure(self, messages, definitions, projection_ms, assembly_ms, extras):
        """Partition the sending estimate and identify the first differing logical component."""
        started = perf_counter()
        schema = str(definitions)
        layers = {'tools': estimate_tokens(schema)}
        current = next((i for i in reversed(range(len(messages))) if messages[i].role == 'user'
                        and not messages[i].context_source and messages[i] not in extras), -1)
        parts = [('tools', schema)]
        for index, message in enumerate(messages):
            if message.role == 'system':
                key = 'system'
            elif message.context_source:
                key = layer(message.context_source)
            elif message.role == 'tool':
                key = 'result'
            elif index == current:
                key = 'input'
            else:
                key = 'dynamic' if message in extras else 'history'
            # A previous question becomes history without any change to its wire content.
            parts.append((key, (message.role, message.content, message.tool_calls, message.tool_call_id)))
            layers[key] = layers.get(key, 0) + estimate_message_tokens((message,))
        # Catalogs share a single system message. Leave framing and rounding in system.
        for block in self.blocks:
            if block.placement != 'system_catalog' or not block.text:
                continue
            if not any(m.role == 'system' and block.text in m.content for m in messages):
                continue
            key = layer(block.key)
            count = min(layers['system'], estimate_tokens(block.text))
            layers['system'] -= count
            layers[key] = layers.get(key, 0) + count
        change = 'initial'
        common = 0
        if self.previous is not None:
            change = 'same'
            for old, new in zip(self.previous, parts):
                if old[1] != new[1]:
                    change = new[0]
                    break
                common += 1
            else:
                if len(parts) != len(self.previous):
                    change = 'append' if len(parts) > common else 'truncate'
        self.previous = parts
        return dict(layers=layers, change=change, common_messages=max(0, common - 1),
                    projection_ms=projection_ms, assembly_ms=assembly_ms, estimate_ms=elapsed(started))
