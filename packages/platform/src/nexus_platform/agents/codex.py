"""Codex 智能体模式：Codex 默认（``original``）或客户定制（``custom``）。

两种模式均由 Codex 管理推理循环、会话和压缩，并按授权接入平台 MCP。默认模式沿用 CLI 指令，
客户定制由 Worker 组装系统提示词。运行限制默认继承部署，智能体只能收紧安全策略。
"""
from __future__ import annotations

from dataclasses import replace

from nexus_platform.configuration import CodexSettings

LIMIT_KEYS = frozenset({"startup_timeout_seconds", "strict_isolation", "network_access"})
CODEX_MODES = ("original", "custom")


def codex_mode(value: object) -> str:
    """校验智能体 ``budgets.codex``，返回模式；未知键或旧键抛出 ``ValueError``。"""
    if value is None:
        return "original"
    if not isinstance(value, dict):
        raise ValueError("Codex settings must be an object")
    if value.keys() - LIMIT_KEYS - {"mode"}:
        raise ValueError("Unknown Codex setting")
    timeout = value.get("startup_timeout_seconds", 15)
    if type(timeout) not in (int, float) or not 1 <= timeout <= 120:
        raise ValueError("Invalid Codex startup timeout")
    if value.get("strict_isolation", True) is not True or value.get("network_access", False) is not False:
        raise ValueError("Codex overrides may only tighten deployment policy")
    mode = value.get("mode", "original")
    if mode not in CODEX_MODES:
        raise ValueError("Invalid Codex mode")
    return mode


def resolve_codex_settings(deployment: CodexSettings, value: object) -> tuple[str, CodexSettings]:
    """重验 Run 快照，返回模式和本轮限制；非法设置抛出 ValueError，部署授权保持不变。"""
    mode = codex_mode(value)
    limits = {key: value[key] for key in LIMIT_KEYS if key in value} if isinstance(value, dict) else {}
    return mode, replace(deployment, **limits)


def normalize_codex_configuration(
    *, runtime_type: str, instructions: str, budgets: dict, bindings: list[dict]
) -> tuple[str, dict, list[dict]]:
    """在保存前把 Codex 配置收敛到当前契约。

    默认模式仅清空角色提示词，定制模式要求非空提示词。两者统一校验绑定。
    非 Codex 运行时原样返回，避免影响 Native 配置。
    """
    if runtime_type != "codex":
        return instructions, budgets, bindings
    mode = codex_mode(budgets.get("codex"))
    normalized = {**budgets, "codex": {**(budgets.get("codex") or {}), "mode": mode}}
    if mode == "original":
        return "", normalized, bindings
    if not instructions.strip():
        raise ValueError("Codex custom mode requires a non-empty system prompt")
    return instructions, normalized, bindings

def preserve_codex_limits(budgets: dict, previous: dict | None = None) -> dict:
    """仅继承已保存的限制。拒绝客户端新增、篡改或通过省略删除旧策略。"""
    stored = (previous or {}).get("codex") or {}
    incoming = budgets.get("codex") or {}
    codex_mode(stored)
    codex_mode(incoming)
    limits = {key: stored[key] for key in LIMIT_KEYS if key in stored}
    if any(incoming[key] != limits.get(key) for key in LIMIT_KEYS if key in incoming):
        raise ValueError("Codex runtime limits are managed by the deployment")
    if not limits:
        return budgets
    return {**budgets, "codex": {**incoming, **limits}}
