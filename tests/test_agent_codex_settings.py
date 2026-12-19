"""智能体配置经运行快照进入 Codex，不能修改部署权限。"""
import pytest

from nexus_platform.agents.codex import effective_codex
from nexus_platform.agents.generation import validate_runtime_overrides
from nexus_platform.configuration import CodexSettings
from nexus_platform.runs.runtime_policy import baseline, resolve


def test_codex_snapshot():
    deployment = CodexSettings(network_access=True, instruction_mode='minimal')
    assert effective_codex(deployment, {}) == deployment
    overrides = dict(instruction_mode='empty', startup_timeout_seconds=25, strict_isolation=True, network_access=False)
    frozen = resolve({'codex': overrides}, {'defaults': baseline()})
    overrides.clear()
    result = effective_codex(deployment, frozen['codex'])
    assert result.strict_isolation and not result.network_access
    assert result.instruction_mode == 'empty' and result.startup_timeout_seconds == 25
    assert deployment.network_access and not deployment.strict_isolation


@pytest.mark.parametrize('value', [None, {'network_access': True}, {'strict_isolation': False},
                                   {'instruction_mode': 'bad'}, {'auth_mode': 'auto'},
                                   {'startup_timeout_seconds': True}, {'startup_timeout_seconds': 121}])
def test_invalid_codex_override(value):
    with pytest.raises(ValueError):
        validate_runtime_overrides({'codex': value})
    with pytest.raises(ValueError):
        effective_codex(CodexSettings(), value)
