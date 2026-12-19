"""Codex 智能体模式：原生（``original``）或自定义（``custom``）。

两种模式都由 Codex 管理推理循环、会话与压缩。原生模式不向 CLI 注入平台提示词或扩展，
自定义模式由 Worker 组装系统提示词并开放 ``toolbox``。超时、隔离和联网策略只由部署配置决定，
不再保存在智能体版本中。
"""
from __future__ import annotations

CODEX_MODES = ("original", "custom")
CODEX_BINDING_KINDS = frozenset({"tool", "skill", "knowledge_base", "mcp_service"})


def codex_mode(value: object) -> str:
    """校验智能体 ``budgets.codex``，返回模式；未知键或旧键抛出 ``ValueError``。"""
    if value is None:
        return "original"
    if not isinstance(value, dict):
        raise ValueError("Codex settings must be an object")
    if value.keys() - {"mode"}:
        # 旧键（instruction_mode、startup_timeout_seconds、strict_isolation、network_access）
        # 不再接受，避免部署策略被智能体版本固化。
        raise ValueError("Unknown Codex setting")
    mode = value.get("mode", "original")
    if mode not in CODEX_MODES:
        raise ValueError("Invalid Codex mode")
    return mode


def normalize_codex_configuration(
    *, runtime_type: str, instructions: str, budgets: dict, bindings: list[dict]
) -> tuple[str, dict, list[dict]]:
    """在保存前把 Codex 配置收敛到当前契约。

    原生模式发布时剔除系统提示词、工具、技能和知识库绑定；自定义模式要求非空提示词并保留绑定。
    非 Codex 运行时原样返回，避免影响 Native 配置。
    """
    if runtime_type != "codex":
        return instructions, budgets, bindings
    mode = codex_mode(budgets.get("codex"))
    normalized = {**budgets, "codex": {"mode": mode}}
    if mode == "original":
        return "", normalized, [b for b in bindings if str(b.get("kind")) not in CODEX_BINDING_KINDS]
    if not instructions.strip():
        raise ValueError("Codex custom mode requires a non-empty system prompt")
    return instructions, normalized, bindings
