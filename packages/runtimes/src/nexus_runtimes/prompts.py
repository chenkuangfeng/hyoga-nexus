"""Native 与外部执行器共用的进度要求和授权上下文选择。"""
from __future__ import annotations

from collections.abc import Iterable

from nexus_core.runtime.context import ContextBlock

PUBLIC_PROGRESS_HINT = (
    'For a multi-step task, briefly tell the user in visible assistant text what you will do '
    'before substantial work, or what you have confirmed when a result changes the next action. '
    'Use one short sentence in the user’s language. When tools are still needed, include the tool '
    'calls in the same response and keep working. Answer simple requests directly. '
    'Do not repeat previous updates, narrate routine calls, or claim results you have not verified.'
)


def prompt_sections(blocks: Iterable[ContextBlock]) -> dict[str, str]:
    """按平台的唯一上下文键选取非空指令及资料，保留来源边界。"""
    return {block.key: block.text.strip() for block in blocks if block.text.strip()}
