"""Runtime port: the contract every Agent execution backend implements (OpenSpec native-engine-split, 3.3).

The contract is vendor-neutral. Native and future external backends share these types; vendor SDK
types never appear here. Platform code depends on this module, not on a concrete engine.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal, Protocol

from .budgets import ExecutionBudget, RuntimeProgress
from .cancellation import CancellationTokenPort
from .context import RunContextSnapshot
from .models import ModelMessage
from .outcomes import RuntimeOutcome

CapabilityStatus = Literal["supported", "unsupported", "unverified"]
CAPABILITY_STATUSES: tuple[CapabilityStatus, ...] = ("supported", "unsupported", "unverified")


@dataclass(frozen=True)
class RuntimeCapabilityMatrix:
    """Tri-state runtime capability declaration (architecture.md 2.1).

    Only ``"supported"`` satisfies a required capability; both ``"unsupported"`` and
    ``"unverified"`` block resource/skill bindings that depend on that capability.
    """

    text_stream: CapabilityStatus = "unverified"
    tool_bridge: CapabilityStatus = "unverified"
    mcp: CapabilityStatus = "unverified"
    skills: CapabilityStatus = "unverified"
    approvals: CapabilityStatus = "unverified"
    cancel: CapabilityStatus = "unverified"
    conversation_resume: CapabilityStatus = "unverified"
    execution_resume: CapabilityStatus = "unverified"
    steer: CapabilityStatus = "unverified"
    native_shell: CapabilityStatus = "unverified"
    native_file_write: CapabilityStatus = "unverified"
    network_control: CapabilityStatus = "unverified"

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if value not in CAPABILITY_STATUSES:
                raise ValueError(f"Invalid capability status for {name}: {value!r}")

    def status_of(self, capability: str) -> CapabilityStatus:
        """Return the status of a named capability; unknown capability names report ``unsupported``."""
        value = getattr(self, capability, "unsupported")
        return value if value in CAPABILITY_STATUSES else "unsupported"

    def supports(self, capability: str) -> bool:
        """True only when ``capability`` is verified and ``supported``."""
        return self.status_of(capability) == "supported"

    def to_dict(self) -> dict[str, CapabilityStatus]:
        return asdict(self)


def codex_capability_matrix(
    *,
    cli_supported: bool = True,
    mcp_bridge_configured: bool = True,
) -> RuntimeCapabilityMatrix:
    """Standard tri-state capability matrix for the Codex ``app-server`` runtime (architecture.md 2.1 & 2.3)."""
    if not cli_supported:
        return RuntimeCapabilityMatrix(
            text_stream="unsupported",
            tool_bridge="unsupported",
            mcp="unsupported",
            skills="unsupported",
            approvals="unsupported",
            cancel="unsupported",
            conversation_resume="unsupported",
            execution_resume="unsupported",
            steer="unsupported",
            native_shell="unsupported",
            native_file_write="unsupported",
            network_control="unverified",
        )
    return RuntimeCapabilityMatrix(
        text_stream="supported",
        tool_bridge="supported" if mcp_bridge_configured else "unsupported",
        mcp="supported",
        skills="supported",
        approvals="supported",
        cancel="supported",
        conversation_resume="supported",
        execution_resume="unsupported",
        steer="unsupported",
        native_shell="supported",
        native_file_write="supported",
        network_control="unverified",
    )


@dataclass(frozen=True)
class RuntimeCapabilities:
    """Features a backend supports. The platform checks these before binding an Agent to a backend.

    A backend that reports a capability as False must reject requests that need it explicitly,
    never silently degrade (for example, a backend without `tools` must not expose tool definitions).
    """
    streaming: bool = True
    tools: bool = True
    waiting_input: bool = True
    cancellation: bool = True
    resume: bool = True


@dataclass(frozen=True)
class RunRequest:
    """Input for one Run: the string Run identifier and the messages already projected for this Run.

    `budget` bounds rounds, tokens, seconds and errors. Budgets are validated on construction.
    """
    run_id: str
    messages: tuple[ModelMessage, ...]
    budget: ExecutionBudget
    snapshot: RunContextSnapshot | None = None

    def __post_init__(self) -> None:
        """旧调用允许只传消息。存在来源快照时，拒绝与其不一致的输入。"""
        if self.snapshot is not None and self.messages != self.snapshot.messages:
            raise ValueError("RunRequest messages differ from context snapshot")


@dataclass
class RunContext:
    """Per-Run handles that are not part of the request: cooperative cancellation and durable progress.

    `progress` is None for a fresh Run and carries state across waiting_input or approval resumes.
    """
    token: CancellationTokenPort
    progress: RuntimeProgress | None = None


class AgentRuntime(Protocol):
    """Execution backend. `run` returns exactly one terminal outcome for the Run."""

    def capabilities(self) -> RuntimeCapabilities: ...

    async def run(self, request: RunRequest, context: RunContext) -> RuntimeOutcome:
        """Execute until a terminal outcome. Must not raise for model or tool failures; report them as outcomes."""
        ...
