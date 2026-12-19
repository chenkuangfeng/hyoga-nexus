"""Codex 智能体模式经运行快照进入执行，不接受旧部署覆盖键。"""
import pytest

from nexus_platform.agents.codex import codex_mode, normalize_codex_configuration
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
    {"instruction_mode": "empty"}, {"startup_timeout_seconds": 25},
    {"mode": "default"}, {"mode": "custom", "network_access": False},
    {"auth_mode": "auto"},
])
def test_invalid_codex_override(value):
    with pytest.raises(ValueError):
        validate_runtime_overrides({"codex": value})


def test_original_mode_strips_prompt_and_platform_bindings():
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
    assert [binding["kind"] for binding in kept] == ["provider"]


def test_custom_mode_requires_a_role_prompt():
    with pytest.raises(ValueError, match="non-empty system prompt"):
        normalize_codex_configuration(
            runtime_type="codex", instructions="  ", budgets={"codex": {"mode": "custom"}}, bindings=[],
        )
    instructions, budgets, _ = normalize_codex_configuration(
        runtime_type="codex", instructions="Role", budgets={"codex": {"mode": "custom"}}, bindings=[],
    )
    assert instructions == "Role" and budgets["codex"] == {"mode": "custom"}
