"""Bounded read-only tool pipelines, adapted from Hermes' programmatic tool calling.

The model supplies data, never executable code. Each nested call still goes through the
Run's authorized gateway. Only public results can be referenced; spilled payloads are
not read behind the gateway. Final projection avoids sending every intermediate result.
"""
from __future__ import annotations

import json
from typing import Any, Protocol

from nexus_core.native.policy import TOOL_OUTPUT_STORE_LIMIT
from nexus_core.runtime import CancellationTokenPort, ToolCall, ToolDefinition, ToolDisposition, ToolResult

TOOL_BATCH = 'tool_batch'
MAX_STEPS = 10
MAX_PROGRAM_CHARS = 32_000


class ReadGateway(Protocol):
    """Run-local catalog and execution boundary used by a read pipeline."""
    _catalog: dict[str, ToolDefinition] | None

    def may_suspend(self, call: ToolCall) -> bool: ...
    async def execute(self, call: ToolCall, cancellation: CancellationTokenPort) -> ToolResult: ...


def eligible(definition: ToolDefinition) -> bool:
    """Only repeatable reads without approval/continuation semantics may enter a pipeline."""
    return (definition.name not in ('tool_batch', 'tool_call', 'tool_search', 'tool_describe')
            and definition.read_only and definition.idempotent and not definition.side_effects
            and not definition.requires_approval and definition.risk in ('read', 'probe'))


def definition() -> ToolDefinition:
    """Describe the bounded JSON program and its output projection to the model."""
    return ToolDefinition(TOOL_BATCH,
        'Execute up to 10 read-only, idempotent tools from the deferred catalog without intermediate model turns. '
        'Describe tools first. Steps run in order; errors stop the batch. Reference a prior public JSON result '
        'with {"$ref":"step_id#/json/pointer"} inside arguments or return. For plain text use "step_id#". '
        'The optional return object selects only necessary fields; by default only the last result is returned. '
        'Spilled results remain previews/handles: use read_tool_output separately. No writes, approvals or code.',
        {'type': 'object', 'properties': {
            'steps': {'type': 'array', 'minItems': 1, 'maxItems': MAX_STEPS, 'items': {
                'type': 'object', 'properties': {
                    'id': {'type': 'string', 'pattern': '^[a-zA-Z][a-zA-Z0-9_]{0,31}$'},
                    'name': {'type': 'string', 'maxLength': 64},
                    'arguments': {'type': 'object'}},
                'required': ['id', 'name', 'arguments'], 'additionalProperties': False}},
            'return': {'type': 'object'}},
         'required': ['steps'], 'additionalProperties': False},
        # Exclusive: one batch's internal reads must not interleave with mutable sibling calls.
        idempotent=True, risk='read')


def resolve(value: Any, results: dict[str, Any], depth: int = 0) -> Any:
    """Resolve explicit backward JSON Pointer references; reject missing paths and deep data.

    No string interpolation or expression evaluation occurs. A reference must be the only
    member of its object. Raises ValueError for invalid references, without copying payloads
    into error messages.
    """
    if depth > 32:
        raise ValueError('Reference nesting exceeds 32 levels')
    if isinstance(value, dict):
        if '$ref' in value:
            ref = value['$ref']
            if len(value) != 1 or not isinstance(ref, str) or '#' not in ref:
                raise ValueError('Expected a single $ref: step_id#/json/pointer')
            name, pointer = ref.split('#', 1)
            if name not in results or (pointer and not pointer.startswith('/')):
                raise ValueError('Reference requires an existing step and JSON Pointer')
            current = results[name]
            for segment in pointer.split('/')[1:] if pointer else []:
                # RFC 6901 escape order matters ("~01" is the literal key "~1").
                if any(not part or part[0] not in '01' for part in segment.split('~')[1:]):
                    raise ValueError('Invalid JSON Pointer escape')
                key = segment.replace('~1', '/').replace('~0', '~')
                if isinstance(current, dict) and key in current:
                    current = current[key]
                elif isinstance(current, list) and key.isascii() and key.isdigit() and (key == '0' or not key.startswith('0')) and int(key) < len(current):
                    current = current[int(key)]
                else:
                    raise ValueError('Reference path is unavailable in the public result')
            return current
        return {key: resolve(item, results, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, results, depth + 1) for item in value]
    return value


async def execute(gateway: ReadGateway, call: ToolCall, arguments: dict[str, Any],
                  cancellation: CancellationTokenPort) -> ToolResult:
    """Run a prevalidated read pipeline; authorize/audit each step and stop on its first error.

    Internal call IDs are derived from the model call ID and step index. Approval-capable
    arguments are refused before execution so a pipeline cannot leave an unrecoverable
    partially suspended program. Unexpected wait/terminal results are rejected as well.
    """
    steps = arguments['steps']
    catalog = gateway._catalog or {}
    names = [step['id'] for step in steps]
    if len(set(names)) != len(names):
        return ToolResult('Step ids must be unique.', error_code='tool_arguments_invalid')
    # Validate the entire static allow-list before doing any work.
    if any(step['name'] not in catalog or not eligible(catalog[step['name']]) for step in steps):
        return ToolResult('Batch supports only authorized deferred read-only idempotent tools.',
                          error_code='tool_batch_not_allowed')
    results: dict[str, Any] = {}
    for index, step in enumerate(steps):
        cancellation.check()
        try:
            resolved = resolve(step['arguments'], results)
        except ValueError as exc:
            return ToolResult(str(exc), error_code='tool_arguments_invalid')
        nested = ToolCall(f'{call.id}:step:{index}', step['name'], json.dumps(resolved, ensure_ascii=False))
        if gateway.may_suspend(nested):
            return ToolResult('This step requires approval; call it separately.', error_code='tool_batch_not_allowed')
        result = await gateway.execute(nested, cancellation)
        cancellation.check()
        if result.error_code:
            return ToolResult(f'Step {step["id"]} failed: {result.error_code}. Remaining steps were not executed.',
                              error_code=result.error_code)
        if result.disposition != ToolDisposition.CONTINUE or result.continuation:
            return ToolResult('This tool requires a separate model turn.', error_code='tool_batch_not_allowed')
        try:
            results[step['id']] = json.loads(result.data)
        except ValueError:
            results[step['id']] = result.data
    try:
        output = resolve(arguments['return'], results) if 'return' in arguments else results[names[-1]]
    except ValueError as exc:
        return ToolResult(str(exc), error_code='tool_arguments_invalid')
    # Repeated references may point to the same large object. Stream encoding under
    # the storage ceiling rather than materializing an arbitrarily amplified string.
    parts, size = [], 0
    for part in json.JSONEncoder(ensure_ascii=False).iterencode({'completed_steps': names, 'output': output}):
        size += len(part)
        if size > TOOL_OUTPUT_STORE_LIMIT:
            return ToolResult('Projected output is too large. Select fewer fields.', error_code='tool_batch_output_too_large')
        parts.append(part)
    return ToolResult(''.join(parts))
