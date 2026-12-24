"""客户定制基础提示词：融合共享平台规则与 Codex 非编程通用执行原则，CLI 仍管理环境、权限与项目指令。"""
from __future__ import annotations

from html import escape
import json
import re
from collections.abc import Iterable

from nexus_core.runtime.context import ContextBlock
from nexus_runtimes.prompts import (
    COMMUNICATION,
    CORE,
    KNOWLEDGE,
    MEMORY,
    PUBLIC_PROGRESS_HINT,
    REFERENCE,
    prompt_sections,
    workspace_section,
)

# 提炼自 Codex CLI 原生基础指令的非编程通用能力，避免替换 baseInstructions 后丢失执行手感。
AMBITION_VS_PRECISION = (
    "## Ambition vs. precision\n"
    "For brand-new tasks with no existing files or prior structure, take sensible initiative and deliver a complete, well-crafted result.\n"
    "When working inside existing files or workspace structures, follow the user's request with surgical precision: "
    "keep changes focused, respect existing names and organization, and avoid unnecessary edits or unrelated cleanup."
)

PRESENTATION_GUIDELINES = (
    "Keep the tone collaborative, direct, and natural. For casual greetings or simple one-off questions, "
    "reply plainly without heavy headings or rigid templates.\n"
    "The user shares this workspace and can view created files directly in the sidebar: "
    "do not paste the full contents of large files you just wrote or tell the user to save them manually—cite their relative paths and key highlights instead.\n"
    "Offer concise, logical next steps when helpful. "
    "Never emit raw ANSI escape codes or broken inline citation markers such as `【F:...】`."
)

PROGRESS_STYLE_ADDON = (
    "Group related actions into one short update rather than narrating trivial single reads, "
    "and briefly inform the user before starting slow or large write operations."
)

AGENTS_MD_SPEC = (
    "## AGENTS.md spec\n"
    "Directories in the workspace may contain `AGENTS.md` or `AGENTS.override.md` instruction files.\n"
    "- Each file applies to the directory tree rooted at its folder; deeper nested files take precedence over shallower ones.\n"
    "- Direct system, developer, and user instructions take precedence over `AGENTS.md`.\n"
    "- Root instructions are already loaded by the runtime and do not need to be re-read; check for applicable files when working inside subdirectories."
)

WORKING_GUIDELINES = (
    "## Working guidelines\n"
    "- Fix root causes rather than surface workarounds, keep solutions simple, and do not modify unrelated files.\n"
    "- When searching files or text via commands, prefer `rg` or `rg --files` when available; "
    "never use Python scripts to dump large file chunks into output.\n"
    "- Do not waste tokens re-reading files immediately after editing them or re-checking newly created/deleted folders; tool failures are reported explicitly.\n"
    "- Verify important outputs before finishing, starting with the most specific check. "
    "In interactive approval modes, check with the user before running slow or costly verification commands."
)

_CLOSING_REF_RE = re.compile(r"</reference_data\s*>", re.IGNORECASE)
_KNOWLEDGE_OPS = frozenset({"search_knowledge", "read_knowledge_document"})
_SKILL_OPS = frozenset({"load_skill", "read_skill_file", "search_skills", "manage_skill", "save_skill", "rollback_skill"})
_MEMORY_OPS = frozenset({"search_memory", "save_memory", "update_memory", "delete_memory", "list_memory"})
_RESIDENT_MEMORY_KEYS = ("memory:resident", "memory:external_snapshot")


def reference_fence(source: str, body: str) -> str:
    """用轻量围栏包裹参考资料，保留 Markdown 可读性并防止伪造闭合标签。"""
    cleaned = body.strip()
    if cleaned.startswith("<user_memory ") and cleaned.endswith("</user_memory>"):
        return cleaned
    safe_source = escape(source, quote=True)
    safe_body = _CLOSING_REF_RE.sub("&lt;/reference_data&gt;", cleaned)
    return f'<reference_data source="{safe_source}">\n{safe_body}\n</reference_data>'


def _workspace_summary(outputs: str, automated: bool, tool_access: str, *, drafts: str = "") -> str:
    """复用共享 ``workspace_section``，只提供相对于真实 cwd 的输出路径。"""
    return workspace_section(
        root=".",
        outputs=json.dumps(outputs, ensure_ascii=False),
        tool_access=tool_access,
        automated=automated,
        data_env="$NEXUS_DATA_DIR",
        drafts=drafts,
        protect_root_instructions=True,
    )


_SKILL_AUTHORING_OPS = frozenset({"manage_skill", "save_skill", "skill.import"})
SKILL_AUTHORING_RULE = (
    "Skill authoring rule (overrides default skill paths): whenever the user asks to create, edit, "
    "or test a skill—including when following `skill-creator` workflows—ALWAYS place draft files under "
    "`skill-drafts/<name>/` (`$NEXUS_SKILL_DRAFTS_DIR/<name>/`), NEVER under `skills/`, `.codex/skills/`, "
    "or `.agents/skills/`. After editing, call `toolbox` with `save_skill` (or `skill.import`) to sync "
    "and publish it as a platform private skill; for simple edits you may also call `manage_skill` directly."
)


def original_skill_instructions(*, operations: frozenset[str], run_skill_enabled: bool = False) -> str:
    """Codex 默认模式下的平台技能系统提示词：保留 CLI 原生基础指令，通过 developerInstructions 补充技能规则。"""
    has_read = bool(operations & {"load_skill", "search_skills"})
    has_authoring = bool(operations & _SKILL_AUTHORING_OPS)
    if not has_read and not has_authoring and not run_skill_enabled:
        return ""
    lines = ["## Nexus platform skills"]
    if has_read:
        lines.append(
            "Use Nexus MCP (`toolbox`) with `action=\"search\"` (`type=\"skill\"`) and `action=\"load\"` to "
            "discover and read authorized platform skills and their reference files. Explicit user instructions "
            "take precedence over a skill, and skills grant no permissions."
        )
    if has_authoring:
        lines.append(SKILL_AUTHORING_RULE)
    if run_skill_enabled:
        lines.append("Use `run_skill` when an authorized platform skill requires sandboxed script execution.")
    return "\n".join(lines)


def _platform_resources_summary(operations: frozenset[str], *, run_skill_enabled: bool) -> str:
    """按本轮实际公开的 MCP 能力生成简明指引，不复制工具 Schema。"""
    if not operations and not run_skill_enabled:
        return ""
    lines: list[str] = []
    if operations:
        areas: list[str] = []
        if operations & _KNOWLEDGE_OPS:
            areas.append("knowledge bases")
        if operations & _SKILL_OPS:
            areas.append("skills")
        if operations & _MEMORY_OPS:
            areas.append("memory")
        if operations - _KNOWLEDGE_OPS - _SKILL_OPS - _MEMORY_OPS:
            areas.append("other authorized platform actions")
        detail = f" ({', '.join(areas)})" if areas else ""
        lines.append(f"Use Nexus MCP (`toolbox`) as needed to access authorized platform resources{detail}.")
        if operations & _SKILL_AUTHORING_OPS:
            lines.append(SKILL_AUTHORING_RULE)
    if run_skill_enabled:
        lines.append("Use `run_skill` when a bound skill requires sandboxed script execution.")
    return "\n".join(lines)


def custom_base_instructions(
    *,
    blocks: Iterable[ContextBlock],
    progress_hint: bool,
    outputs_relative: str,
    automated: bool,
    operations: frozenset[str],
    tool_access: str = "standard",
    run_skill_enabled: bool = False,
) -> str:
    """按缓存友好顺序组装客户定制基础指令：静态规则 -> 角色 -> 运行时边界 -> 公共目录 -> 常驻记忆沉底。"""
    sections = prompt_sections(blocks)
    skills_catalog = sections.get("skills:catalog", "") if "load_skill" in operations else ""
    knowledge_catalog = sections.get("knowledge:catalog", "") if "search_knowledge" in operations else ""
    resident_memories = [(key, sections[key]) for key in _RESIDENT_MEMORY_KEYS if key in sections]
    has_references = bool(skills_catalog or knowledge_catalog or resident_memories)

    parts: list[str] = [CORE, AMBITION_VS_PRECISION]

    role = sections.get("agent:instructions", "")
    if role:
        parts.append(f"## Agent role\n{role}")

    communication = [
        COMMUNICATION,
        PRESENTATION_GUIDELINES,
        sections.get("channel:locale", "Reply in the user's language."),
    ]
    if progress_hint:
        communication.append(f"{PUBLIC_PROGRESS_HINT} {PROGRESS_STYLE_ADDON}")
    parts.append("\n".join(communication))

    if has_references:
        parts.append(REFERENCE)

    if not automated:
        parts.append(AGENTS_MD_SPEC)

    parts.append(WORKING_GUIDELINES)
    drafts_hint = "skill-drafts/<name>/" if (not automated and (operations & {"manage_skill", "save_skill", "skill.import"})) else ""
    parts.append(_workspace_summary(outputs_relative, automated, tool_access, drafts=drafts_hint))

    platform_summary = _platform_resources_summary(operations, run_skill_enabled=run_skill_enabled)
    if platform_summary:
        parts.append(f"## Platform resources\n{platform_summary}")

    if skills_catalog:
        skills_text = (
            "## Skills\n"
            "If the user names an available skill or the task clearly matches a skill's description, "
            "load its full instructions via the platform `toolbox` (action `load`) before acting. "
            "Explicit user instructions take precedence over a skill, and skills grant no permissions.\n"
            f"{reference_fence('skills:catalog', skills_catalog)}"
        )
        parts.append(skills_text)

    if knowledge_catalog:
        knowledge_text = (
            f"{KNOWLEDGE}\n"
            "Search bound knowledge bases via the platform `toolbox` (`search_knowledge`).\n"
            f"{reference_fence('knowledge:catalog', knowledge_catalog)}"
        )
        parts.append(knowledge_text)

    if resident_memories:
        fenced = "\n".join(reference_fence(key, value) for key, value in resident_memories)
        parts.append(f"{MEMORY}\n{fenced}")

    return "\n\n".join(parts)
