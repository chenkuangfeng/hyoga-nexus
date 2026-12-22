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

NATIVE_TOOL_KEYS = ("shell", "apply_patch", "update_plan")


def tool_guidelines() -> dict[str, str]:
    """读取随适配器验证的内置工具说明，资源缺失或损坏时拒绝定制模式。"""
    path = RESOURCE_DIR / "tool_guidelines-0.178.0.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_prompt_resource"}) from None
    sections = data.get("sections") if isinstance(data, dict) else None
    if not isinstance(sections, dict) or any(not isinstance(sections.get(key), str) for key in NATIVE_TOOL_KEYS):
        raise RuntimeFault("runtime_capability_unavailable", details={"reason": "codex_prompt_resource"})
    return {key: sections[key] for key in NATIVE_TOOL_KEYS}


def _workspace_summary(outputs: str, automated: bool) -> str:
    """只提供相对于真实 cwd 的输出路径，避免把宿主路径写入模型请求。"""
    destination = json.dumps(outputs, ensure_ascii=False)
    if automated:
        return ("Automated run. Shared workspace files are unavailable. "
                f"Only this session's output directory is in scope, relative to cwd: {destination}.")
    return ("Current working directory (.) is the user workspace shared across sessions and agents "
            "for this user in this space, including Native. Create the files the user asks for here "
            "by default, using relative paths such as project/ or custom folders for persistent work. "
            f"This session's output directory for files the user explicitly wants to export or download "
            f"is {destination}; do not treat it as the default destination for created files. "
            "Other sessions and the managed home/, data/, skills/ and tmp/ directories are off limits. "
            "Use authorized platform tools for platform skill drafts. Root project instruction files are read-only.")


def _permission_summary(tool_access: str, network_access: bool) -> str:
    """与命名权限配置保持一致，只读和严格模式均关闭命令联网。"""
    if tool_access in ("read_only", "strict"):
        isolation = " with strict isolation" if tool_access == "strict" else ""
        return (f"Permissions: this Run is read-only{isolation}. File writes, escalation and "
                "command network access are disabled.")
    network = "allowed" if network_access else "disabled"
    return ("Permissions: read and write only within the authorized scope above. "
            f"Respect approval decisions. Command network access is {network}.")


def custom_base_instructions(
    *,
    role: str,
    tool_access: str,
    network_access: bool,
    native_tools: set[str] | frozenset[str],
    progress_hint: bool,
    outputs_relative: str,
    automated: bool,
    channel_locale: str | None = None,
    knowledge_catalog: str | None = None,
) -> str:
    """Assemble the ordered custom prompt; empty sections are omitted."""
    guidelines = tool_guidelines()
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

    parts.append("## Workspace\n\n" + _workspace_summary(outputs_relative, automated))
    parts.append("## Permissions\n\n" + _permission_summary(tool_access, network_access))
    return "\n\n".join(parts)
