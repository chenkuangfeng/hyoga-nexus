"""Responses/Anthropic wire adapters translated from GA llmcore.py (a9a36b4, MIT).

The adapters share HTTP bounds, but preserve each protocol's message blocks, event ordering,
usage, tool argument deltas and terminal status. Only normalized core chunks leave this file.
"""
import json
import httpx
from nexus_core.runtime import ModelChunk, RuntimeFault
from ..errors import ERROR_BODY_LIMIT, ModelFault, failure, log_provider_failure, mark_output
from ..text import visible_text
from ..usage import usage_chunk
from ..prompt_cache import canonical_schema, mark_anthropic_cache, ordered_tools
from .state import ProtocolState


def anthropic_messages(messages):
    """Convert complete tool exchanges into Anthropic content blocks and merge adjacent roles."""
    system, wire = [], []
    for message in messages:
        text = visible_text(message.content)
        if message.role == 'system':
            system.append(text); continue
        role = 'assistant' if message.role == 'assistant' else 'user'
        if message.role == 'tool':
            content = [{'type': 'tool_result', 'tool_use_id': message.tool_call_id, 'content': text}]
        else:
            content = [{'type': 'text', 'text': text}] if text.strip() else []
            content.extend({'type': 'tool_use', 'id': call.id, 'name': call.name,
                            'input': json.loads(visible_text(call.arguments))} for call in message.tool_calls)
        if not content:
            content = [{'type': 'text', 'text': '.'}]
        if wire and wire[-1]['role'] == role:
            wire[-1]['content'].extend(content)
        else:
            wire.append({'role': role, 'content': content})
    return '\n'.join(system), wire


def responses_messages(messages):
    """Preserve Responses function-call IDs and output items instead of flattening history."""
    result = []
    for message in messages:
        if message.role == 'tool':
            result.append({'type': 'function_call_output', 'call_id': message.tool_call_id,
                           'output': visible_text(message.content)})
        else:
            text = visible_text(message.content)
            if text.strip():
                result.append({'role': message.role, 'content': text})
            result.extend({'type': 'function_call', 'call_id': call.id, 'name': call.name,
                           'arguments': visible_text(call.arguments)} for call in message.tool_calls)
    return result


class StructuredModel:
    """Authenticated Responses/Messages adapter; callers own client disposal.

    Tool state is request-local. A valid protocol terminal and complete identities
    are required before tool chunks leave the adapter. All failures have stable codes.
    """
    def __init__(self, *, model, api_key, base_url, protocol, http_client, options=None):
        self.model, self._key, self.url, self.protocol = model, api_key, base_url.rstrip('/'), protocol
        self.client, self.options = http_client, options or {}

    async def stream(self, request):
        """Yield bounded text, validated calls, cumulative usage and one normalized done."""
        anthropic = self.protocol == 'anthropic_messages'
        streaming = self.options.get('stream', True)
        state = ProtocolState(anthropic)
        started = False
        limit = (128000 if request.use_provider_output_default else request.max_output_tokens * 12) + 128000
        received = 0
        try:
            if anthropic:
                # Messages API version 2023-06-01 requires max_tokens. The planner's
                # independent fallback remains available even for provider-default summaries.
                system, messages = anthropic_messages(request.messages)
                payload = {'model': self.model, 'system': system, 'messages': messages,
                           'max_tokens': request.max_output_tokens, 'stream': streaming}
                if request.tools:
                    payload['tools'] = [{'name': t.name, 'description': t.description, 'input_schema': canonical_schema(t.parameters)} for t in ordered_tools(request.tools)]
                    payload['tool_choice'] = {'type': 'auto', 'disable_parallel_tool_use': not request.parallel_tool_calls}
                stable = None
                if self.options.get('cache_boundary') == 'stable':
                    # Never mark a merged user block containing dynamic references.
                    end = len(request.messages)
                    while end and request.messages[end - 1].context_source:
                        end -= 1
                    if end < len(request.messages):
                        _, prefix = anthropic_messages(request.messages[:end])
                        stable = len(prefix)
                        if stable and prefix[-1] != messages[stable - 1]:
                            stable -= 1
                mark_anthropic_cache(payload, stable_messages=stable)
                headers = {'x-api-key': self._key, 'anthropic-version': '2023-06-01'}
                path = '/messages'
            else:
                payload = {'model': self.model, 'input': responses_messages(request.messages), 'stream': streaming}
                if not request.use_provider_output_default:
                    payload['max_output_tokens'] = request.max_output_tokens
                if request.tools:
                    payload['tools'] = [{'type': 'function', 'name': t.name, 'description': t.description, 'parameters': canonical_schema(t.parameters)} for t in ordered_tools(request.tools)]
                    payload['parallel_tool_calls'] = request.parallel_tool_calls
                headers = {'Authorization': 'Bearer ' + self._key}
                path = '/responses'
            if self.options.get('temperature') is not None:
                payload['temperature'] = self.options['temperature']
            if not anthropic and self.options.get('reasoning_effort'):
                payload['reasoning'] = {'effort': self.options['reasoning_effort']}
            async with self.client.stream('POST', self.url + path, headers=headers, json=payload) as response:
                if not 200 <= response.status_code < 300:
                    body = bytearray()
                    async for part in response.aiter_bytes():
                        if len(body) + len(part) > ERROR_BODY_LIMIT:
                            break
                        body.extend(part)
                    try:
                        error = json.loads(body)
                    except (ValueError, RecursionError):
                        error = None
                    log_provider_failure(response.status_code, error)
                    raise failure(error, status=response.status_code, headers=response.headers)
                if not streaming:
                    body = bytearray()
                    async for part in response.aiter_bytes():
                        if len(body) + len(part) > limit:
                            raise RuntimeFault('budget_exhausted', details={'reason': 'model_response_bytes', 'used': len(body) + len(part), 'limit': limit})
                        body.extend(part)
                    visible = state.decode_json(json.loads(body))
                    reason, calls = state.complete()
                    usage = usage_chunk(state.usage, self.protocol) if state.usage else None
                    for part in state.reasoning if reason != 'content_filter' else ():
                        if part:
                            started = True
                            yield ModelChunk('reasoning', text=part)
                    for part in visible:
                        if part:
                            started = True
                            yield ModelChunk('text', text=part)
                else:
                    async for line in response.aiter_lines():
                        received += len(line)
                        if received > limit:
                            raise RuntimeFault('budget_exhausted', details={'reason': 'model_output_chars', 'used': received, 'limit': limit})
                        if not line.startswith('data:'):
                            continue
                        value = line[5:].strip()
                        if value == '[DONE]':
                            break
                        visible = state.consume(json.loads(value))
                        for part in state.reasoning:
                            if part:
                                started = True
                                yield ModelChunk('reasoning', text=part)
                        state.reasoning.clear()
                        for part in visible:
                            if part:
                                started = True
                                yield ModelChunk('text', text=part)
                        if state.terminal:
                            break
                    reason, calls = state.complete()
                    usage = usage_chunk(state.usage, self.protocol) if state.usage else None
                for call in calls:
                    started = True
                    yield ModelChunk('tool_call', tool_call=call)
                if usage:
                    yield usage
                yield ModelChunk('done', finish_reason=reason)
        except RuntimeFault as exc:
            raise mark_output(exc, started) from None
        except httpx.TimeoutException:
            raise ModelFault('model_timeout', output_started=started) from None
        except httpx.TransportError:
            raise ModelFault('model_provider_unavailable', output_started=started) from None
        except Exception:
            raise ModelFault('model_stream_invalid', output_started=started) from None

    async def close(self):
        """Release the injected HTTP client's connection pool."""
        await self.client.aclose()
