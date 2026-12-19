"""Vendor-neutral models contracts; no SDK, database or platform imports."""
from __future__ import annotations
from functools import cached_property
from dataclasses import dataclass, field
from typing import AsyncIterator, Literal, Protocol
from .tools import ToolCall, ToolDefinition


@dataclass(frozen=True)
class ModelMessage:
    """One stable history entry; tool results refer to the originating tool_call_id.

    source_id identifies persisted provenance; vendor-private replay state stays in adapters."""
    role: Literal['system', 'user', 'assistant', 'tool']
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    source_id: str | None = None
    #: Host-assigned contribution key (for example a trusted hook); never vendor instructions.
    context_source: str | None = None
    #: Host-validated external output reference; never trusted from model text or sent as wire metadata.
    tool_output_id: str | None = None
    #: False when the public output exceeded its durable storage/capacity limit.
    output_complete: bool = True

    @cached_property
    def estimated_tokens(self) -> int:
        """Immutable conservative payload estimate, excluded from serialization and equality."""
        return (len(self.content.encode()) + 2) // 3 + 4 + sum(
            (len(call.arguments.encode()) + 2) // 3 + (len(call.name.encode()) + 2) // 3 + 4
            for call in self.tool_calls)


@dataclass(frozen=True)
class ModelRequest:
    """Immutable sending view and authorized tool definitions for one model attempt.

    max_output_tokens bounds normal attempts. With use_provider_output_default it is
    only a fallback for protocols requiring a limit; optional wire limits are omitted.
    Conversation ownership and result acceptance budgets remain with the caller."""
    messages: tuple[ModelMessage, ...]
    tools: tuple[ToolDefinition, ...]
    max_output_tokens: int
    #: Allow multiple calls in one response; execution ordering remains the dispatcher's responsibility.
    parallel_tool_calls: bool = True
    #: Auxiliary summaries may use provider defaults; normal requests keep their explicit cap.
    use_provider_output_default: bool = False


@dataclass(frozen=True)
class ModelChunk:
    """One normalized stream item; kind selects text, displayable reasoning, tool_call, usage or done fields.

    A done item describes protocol completion, not the final Run status."""
    kind: Literal['text', 'reasoning', 'tool_call', 'usage', 'done']
    text: str = ''
    tool_call: ToolCall | None = None
    total_tokens: int = 0
    finish_reason: str = ''
    usage: dict[str, int] = field(default_factory=dict)
    #: Actual provider input including cache, normalized before routing hides the wire protocol.
    input_tokens_total: int | None = None
    cache_read_reported: bool | None = None


class ChatModelPort(Protocol):
    """Stream normalized items and release active provider resources on close.

    Implementations translate provider errors into RuntimeFault and preserve cancellation."""
    def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]: ...
    async def close(self) -> None: ...
