"""Codex 智能体模式经运行快照进入执行，限制只能收紧安全策略。"""
import pytest

from nexus_platform.agents.codex import codex_mode, normalize_codex_configuration, resolve_codex_settings
from nexus_platform.configuration import CodexSettings
from nexus_platform.agents.generation import validate_runtime_overrides
from nexus_platform.runs.runtime_policy import baseline, resolve


def test_codex_mode_defaults_and_snapshot():
    assert codex_mode(None) == "original"
    assert codex_mode({}) == "original"
    assert codex_mode({"mode": "custom"}) == "custom"
    frozen = resolve({"codex": {"mode": "custom"}}, {"defaults": baseline()})
    assert frozen["codex"] == {"mode": "custom"}


@pytest.mark.parametrize("value", [
    {"network_access": True}, {"strict_isolation": False},
    {"instruction_mode": "empty"}, {"startup_timeout_seconds": 121}, {"startup_timeout_seconds": True},
    {"mode": "default"}, {"mode": "custom", "network_access": 0},
    {"auth_mode": "auto"},
])
def test_invalid_codex_override(value):
    with pytest.raises(ValueError):
        validate_runtime_overrides({"codex": value})


def test_original_mode_strips_prompt_and_keeps_platform_bindings():
    bindings = [
        {"kind": "tool", "resource_id": "search_knowledge", "resource_version_id": "v1"},
        {"kind": "skill", "resource_id": "sample", "resource_version_id": "v1"},
        {"kind": "knowledge_base", "resource_id": "kb", "resource_version_id": ""},
        {"kind": "provider", "resource_id": "keep", "resource_version_id": "v1"},
    ]
    instructions, budgets, kept = normalize_codex_configuration(
        runtime_type="codex", instructions="Role", budgets={"max_tokens": 10},
        bindings=bindings,
    )
    assert instructions == ""
    assert budgets["codex"] == {"mode": "original"}
    assert kept == bindings


def test_custom_mode_requires_a_role_prompt():
    with pytest.raises(ValueError, match="non-empty system prompt"):
        normalize_codex_configuration(
            runtime_type="codex", instructions="  ", budgets={"codex": {"mode": "custom"}}, bindings=[],
        )
    instructions, budgets, _ = normalize_codex_configuration(
        runtime_type="codex", instructions="Role", budgets={"codex": {"mode": "custom"}}, bindings=[],
    )
    assert instructions == "Role" and budgets["codex"] == {"mode": "custom"}


@pytest.mark.parametrize("mode", ["original", "custom"])
def test_codex_limits_survive_publication_and_run_snapshot(mode):
    options = {"mode": mode, "startup_timeout_seconds": 30, "strict_isolation": True, "network_access": False}
    _, budgets, _ = normalize_codex_configuration(
        runtime_type="codex", instructions="Role", budgets={"codex": options}, bindings=[],
    )
    frozen = resolve(budgets, {"defaults": baseline()})
    deployment = CodexSettings(network_access=True)
    selected, settings = resolve_codex_settings(deployment, frozen["codex"])
    assert selected == mode
    assert settings.startup_timeout_seconds == 30
    assert settings.strict_isolation and not settings.network_access
    assert resolve_codex_settings(deployment, {"mode": mode}) == (mode, deployment)
    assert deployment.network_access and not deployment.strict_isolation
    with pytest.raises(ValueError):
        resolve_codex_settings(deployment, {"mode": mode, "strict_isolation": False})


def test_editor_cannot_write_or_erase_legacy_codex_limits():
    from nexus_platform.agents.codex import preserve_codex_limits
    old = {"codex": {"mode": "custom", "network_access": False, "startup_timeout_seconds": 40}}
    with pytest.raises(ValueError):
        preserve_codex_limits(old)
    with pytest.raises(ValueError):
        preserve_codex_limits({"codex": {"startup_timeout_seconds": 60}}, old)
    changed = preserve_codex_limits({"codex": {"mode": "original"}}, old)
    assert changed["codex"] == {**old["codex"], "mode": "original"}
    assert preserve_codex_limits(old, old) == old
