"""Native 与外部执行器共用的规则常量、进度要求和授权上下文选择。"""
from __future__ import annotations

from collections.abc import Iterable

from nexus_core.runtime.context import ContextBlock
from nexus_core.runtime.prompts import (
    COMMUNICATION,
    CORE,
    KNOWLEDGE,
    MEMORY,
    PUBLIC_PROGRESS_HINT,
    REFERENCE,
    workspace_section,
)

__all__ = (
    "CORE",
    "COMMUNICATION",
    "REFERENCE",
    "MEMORY",
    "KNOWLEDGE",
    "PUBLIC_PROGRESS_HINT",
    "workspace_section",
    "prompt_sections",
)


def prompt_sections(blocks: Iterable[ContextBlock]) -> dict[str, str]:
    """按平台的唯一上下文键选取非空指令及资料，保留来源边界。"""
    return {block.key: block.text.strip() for block in blocks if block.text.strip()}
