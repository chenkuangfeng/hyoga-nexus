"""Native 主会话的固定行为和条件指令，通用规则复用 core 共享提示词内核。"""
from nexus_core.runtime.context import ContextBlock
from nexus_core.runtime.prompts import (
    COMMUNICATION,
    CORE,
    KNOWLEDGE,
    MEMORY,
    REFERENCE,
)


def _rule(key: str, order: int, text: str, *, placement: str = 'system_static', sep: str = '\n\n') -> ContextBlock:
    """显式分隔段落，适配共享装配器按原文直接拼接的行为。"""
    return ContextBlock(key, 'agent', 'system', placement, order,
                        text + sep, trust='instructions')


def base_blocks(role: str, locale_instruction: str, *, current_date: str = '') -> list[ContextBlock]:
    """生成有序基础段落，保留角色原文，语言与按天静态日期由平台校验后传入。"""
    blocks = [_rule('native:core', -1, CORE)]
    if role.strip():
        blocks.append(_rule('agent:instructions', 0, '## Agent role\n' + role.strip()))
    blocks.append(_rule('native:communication', 1, COMMUNICATION))
    if locale_instruction:
        blocks.append(_rule('channel:locale', 2, locale_instruction.strip()))
    if current_date.strip():
        blocks.append(_rule('native:environment', 3, f'## Environment\nCurrent date: {current_date.strip()}.'))
    return blocks


def add_reference_rules(blocks: list[ContextBlock]) -> None:
    """在初次装配及外部记忆返回后补齐指令，将记忆章节沉底至公共目录之后以保护前缀缓存。"""
    non_empty = {b.key for b in blocks if b.text.strip()}
    if 'native:core' not in non_empty:
        return
    has_memory = any(b.source == 'memory' and b.text.strip() for b in blocks)
    has_system_memory = any(b.source == 'memory' and b.role == 'system' and b.text.strip() for b in blocks)
    if (has_memory or 'knowledge:catalog' in non_empty) and 'native:reference' not in non_empty:
        blocks.append(_rule('native:reference', 4, REFERENCE))
    if has_memory and 'native:memory' not in non_empty:
        sep = '\n' if has_system_memory else '\n\n'
        blocks.append(_rule('native:memory', 34, MEMORY, placement='system_catalog', sep=sep))
