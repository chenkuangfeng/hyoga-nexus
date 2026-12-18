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


AUTHORING_TOOLS = frozenset({"manage_skill", "save_skill", "rollback_skill", "run_skill"})


def authoring_tools(tenant_id, settings=None) -> frozenset[str]:
    """只向明确加入灰度且启用严格隔离的租户开放动态工具，运行时还须验明 CLI。"""
    from nexus_platform.configuration import codex_settings
    settings = settings or codex_settings()
    if settings.enabled and settings.strict_isolation and str(tenant_id) in settings.skill_write_tenants:
        return AUTHORING_TOOLS
    return frozenset()
