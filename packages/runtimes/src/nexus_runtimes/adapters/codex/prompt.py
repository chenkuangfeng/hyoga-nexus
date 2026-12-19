"""Assembly of the custom-mode system prompt for the external Codex runtime.

Native mode leaves CLI defaults untouched. Custom mode writes one ``baseInstructions`` string:
the role prompt, the tool guidance for the native tools actually available this Run, general
behaviour (progress, channel language, readable knowledge-base names) and a short permission
summary. No coding conventions, resident memory, full skill catalog or CLI default permission
and environment prose are included.
"""
from __future__ import annotations

import json
from pathlib import Path

from nexus_core.runtime import RuntimeFault

RESOURCE_DIR = Path(__file__).with_name("resources")
#: CLI releases whose default tool guidance was compared and whose instruction suppression is verified.
VERIFIED_PROMPT_VERSIONS = frozenset({"codex-cli 0.167.2", "codex-cli 0.178.0"})

NATIVE_TOOL_KEYS = ("shell", "apply_patch", "update_plan")


def supports_custom_mode(version_text: str | None) -> bool:
    """Only verified CLI releases may run custom mode with suppressed project/project-doc context."""
    return bool(version_text) and version_text in VERIFIED_PROMPT_VERSIONS


def tool_guidelines(version_text: str) -> dict[str, str]:
    """Load the versioned tool guidance extracted from the supported CLI defaults."""
    if not supports_custom_mode(version_text):
        raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_prompt_version"})
    slug = version_text.removeprefix("codex-cli ")
    path = RESOURCE_DIR / f"tool_guidelines-{slug}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_prompt_resource"}) from None
    sections = data.get("sections") if isinstance(data, dict) else None
    if not isinstance(sections, dict) or any(not isinstance(sections.get(key), str) for key in NATIVE_TOOL_KEYS):
        raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_prompt_resource"})
    return {key: sections[key] for key in NATIVE_TOOL_KEYS}


def _permission_summary(tool_access: str, network_access: bool) -> str:
    network = "network access is allowed" if network_access else "network access is disabled"
    if tool_access == "read_only":
        return ("Permissions: this Run is read-only. You may inspect the session workspace, but file writes, "
                f"command execution that changes files, and approvals requiring escalation are refused; {network}.")
    if tool_access == "strict":
        return ("Permissions: this Run is read-only with strict isolation. You may inspect the session workspace; "
                f"file writes and escalation are refused, and {network}.")
    return ("Permissions: write only inside the session workspace and outputs directory. Actions outside the "
            "sandbox require an explicit user approval; if approval is declined, stop that action and continue "
            f"with what is allowed. {network}.")


def custom_base_instructions(
    *,
    role: str,
    version_text: str,
    tool_access: str,
    network_access: bool,
    native_tools: set[str] | frozenset[str],
    progress_hint: bool,
    channel_locale: str | None = None,
    knowledge_catalog: str | None = None,
) -> str:
    """Assemble the ordered custom prompt; empty sections are omitted."""
    guidelines = tool_guidelines(version_text)
    selected = [key for key in NATIVE_TOOL_KEYS if key in native_tools]
    parts: list[str] = []
    if role.strip():
        parts.append(role.strip())

    if selected:
        parts.append("## Tools\n\n" + "\n\n".join(guidelines[key] for key in selected))

    behaviour: list[str] = []
    if progress_hint:
        from nexus_runtimes.native.context.assembler import PUBLIC_PROGRESS_HINT
        behaviour.append(PUBLIC_PROGRESS_HINT)
    if channel_locale:
        behaviour.append(f"Reply in {channel_locale} unless the user explicitly requests another language.")
    if knowledge_catalog:
        behaviour.append(knowledge_catalog.strip())
    if behaviour:
        parts.append("## General behaviour\n\n" + "\n\n".join(behaviour))

    parts.append("## Permissions\n\n" + _permission_summary(tool_access, network_access))
    return "\n\n".join(parts)
