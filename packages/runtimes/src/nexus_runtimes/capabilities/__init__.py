"""Runtime capability matrices and resource-binding compatibility checks."""
from __future__ import annotations

from nexus_core.runtime.port import RuntimeCapabilityMatrix, codex_capability_matrix

#: Read-only stateless platform tools exposed through the Run-scoped ``/mcp/{run_id}`` bridge.
#: Mirrors ``nexus_platform.mcp.common.READ_ONLY_TOOL_NAMES`` without importing ``nexus_platform``.
CODEX_SUPPORTED_PLATFORM_TOOLS: frozenset[str] = frozenset({
    "document_outline",
    "find_chunks",
    "list_documents",
    "load_skill",
    "query_knowledge_graph",
    "read_conversation",
    "read_document",
    "read_memory",
    "read_skill_file",
    "search_conversations",
    "search_knowledge",
    "search_memory",
    "search_skills",
    "web_fetch",
    "web_search",
})

#: Native sandbox tools superseded by Codex's built-in ``exec_command`` / ``apply_patch`` inside ``workspace-write``.
CODEX_SUPERSEDED_SANDBOX_TOOLS: frozenset[str] = frozenset({
    "bash",
    "read_file",
    "write_file",
    "edit_file",
    "glob",
    "grep",
    "job_start",
    "job_wait",
    "job_cancel",
    "run_skill",
})

NATIVE_CAPABILITY_MATRIX = RuntimeCapabilityMatrix(
    text_stream="supported",
    tool_bridge="supported",
    mcp="supported",
    skills="supported",
    approvals="supported",
    cancel="supported",
    conversation_resume="supported",
    execution_resume="supported",
    steer="supported",
    native_shell="supported",
    native_file_write="supported",
    network_control="supported",
)


def incompatible_codex_tools(tool_names: set[str] | tuple[str, ...] | list[str]) -> list[str]:
    """Return bound platform tool names that cannot run on the Codex runtime.

    Codex provides its own workspace shell/file tools and consumes stateless read-only platform
    tools over MCP; stateful Native-loop tools (``todo``, ``delegate_task``, ``schedule_manage``,
    ``ask_user``, ``save_skill``, ``save_checkpoint``, Native ``sandbox`` tools, etc.) are rejected
    explicitly rather than silently dropped.
    """
    return sorted(name for name in set(tool_names) if name not in CODEX_SUPPORTED_PLATFORM_TOOLS)


__all__ = [
    "CODEX_SUPPORTED_PLATFORM_TOOLS",
    "CODEX_SUPERSEDED_SANDBOX_TOOLS",
    "NATIVE_CAPABILITY_MATRIX",
    "codex_capability_matrix",
    "incompatible_codex_tools",
]
