"""Backend-neutral workspace defaults retain existing deployment data and registry."""
from dataclasses import replace

import pytest

from nexus_sandbox.registry import write
from nexus_sandbox.settings import SandboxConfig, SandboxSettings, configuration_revision, load_config


@pytest.mark.parametrize('legacy,new,expected', [
    (False, False, 'data/workspaces'),
    (False, True, 'data/workspaces'),
    (True, False, 'data/workspaces'),
    (True, True, 'data/workspaces'),
])
def test_implicit_root_is_consistent_and_ignores_legacy_registry(tmp_path, monkeypatch, legacy, new, expected):
    monkeypatch.chdir(tmp_path)
    for enabled, name in [(legacy, 'sandbox'), (new, 'workspaces')]:
        if enabled:
            (tmp_path / 'data' / name).mkdir(parents=True)
    path = tmp_path / 'nexus.toml'
    path.write_text('', encoding='utf-8')
    monkeypatch.setattr('nexus_core.deployment.config_path', lambda: path)
    before = {p.relative_to(tmp_path) for p in tmp_path.rglob('*')}
    config = load_config()
    assert config.workspace_root == SandboxConfig().workspace_root == SandboxSettings().workspace_root == expected
    assert all(p.workspace_root == expected for p in config.profiles.values())
    assert configuration_revision()[2] == str(tmp_path / expected / 'runtime/profiles.json')
    assert {p.relative_to(tmp_path) for p in tmp_path.rglob('*')} == before  # selection does not create/move data
    # A console change must be read from the same root and invalidate Worker caches.
    previous = configuration_revision()
    local = replace(config.profiles['local'], display_name='Existing local')
    write(config, 'local', {'type': 'local', 'display_name': local.display_name}, 0)
    assert configuration_revision() != previous
    assert load_config().profiles['local'].display_name == 'Existing local'


def test_explicit_workspace_overrides_both_default_directories(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'data/sandbox').mkdir(parents=True)
    (tmp_path / 'data/workspaces').mkdir(parents=True)
    path = tmp_path / 'nexus.toml'
    path.write_text('[sandbox]\nworkspace_root = "custom-workspace"\n', encoding='utf-8')
    monkeypatch.setattr('nexus_core.deployment.config_path', lambda: path)
    config = load_config()
    assert config.workspace_root == 'custom-workspace'
    assert all(p.workspace_root == 'custom-workspace' for p in config.profiles.values())
    assert configuration_revision()[2] == str(tmp_path / 'custom-workspace/runtime/profiles.json')
