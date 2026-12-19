"""智能体可覆盖的 Codex 参数。部署凭据、租户授权与 CLI 地址始终由管理员控制。"""
from dataclasses import replace

from nexus_platform.configuration import CodexSettings


def validate_codex(value: object) -> None:
    """校验版本配置，未知键或可能放宽安全策略的值均抛出 ValueError。"""
    if not isinstance(value, dict) or value.keys() - {
        'instruction_mode', 'startup_timeout_seconds', 'strict_isolation', 'network_access',
    }:
        raise ValueError('Unknown Codex setting')
    if value.get('instruction_mode', 'default') not in ('default', 'minimal', 'empty'):
        raise ValueError('Invalid Codex instruction mode')
    timeout = value.get('startup_timeout_seconds', 15)
    if type(timeout) not in (int, float) or not 1 <= timeout <= 120:
        raise ValueError('Invalid Codex startup timeout')
    if value.get('strict_isolation', True) is not True or value.get('network_access', False) is not False:
        raise ValueError('Codex overrides may only tighten deployment policy')


def effective_codex(settings: CodexSettings, overrides: object) -> CodexSettings:
    """对 Run 快照重新执行白名单校验，返回仅供本次执行使用的配置。"""
    validate_codex(overrides)
    assert isinstance(overrides, dict)
    return replace(settings, **overrides)
