"""Codex 技能目录与发布校验共用的静态能力检查。"""

from nexus_core.runtime.port import codex_capability_matrix


def unsupported_codex_capability(extra: object) -> str | None:
    """返回技能声明中首个未验证或不支持的能力名，未声明限制时返回 None。"""
    required = extra.get("required_capabilities") if isinstance(extra, dict) else None
    if isinstance(required, str):
        required = [required]
    if not isinstance(required, list):
        return None
    matrix = codex_capability_matrix(cli_supported=True, mcp_bridge_configured=True)
    return next((name for name in required if isinstance(name, str) and not matrix.supports(name)), None)
