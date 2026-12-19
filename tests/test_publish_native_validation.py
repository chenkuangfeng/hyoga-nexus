"""Saving an agent validates Native behavior immediately, so invalid or unauthorized settings are refused."""
import pytest

from nexus_core.platform import Principal
from nexus_platform.agents.service import create_agent, update_agent
from nexus_platform.errors import InvalidConfiguration, NotFound
from nexus_platform.models.service import create_model_profile
from nexus_platform.tenants.service import create_tenant

from test_platform import database  # noqa: F401 (pytest fixture)


def _setup(factory):
    """Create this tenant's model and another tenant's model; return what a validation test needs."""
    principal = Principal('publish-owner', 'test')
    with factory() as db:
        tenant = create_tenant(db, principal, 'Publish')
        other = create_tenant(db, principal, 'Elsewhere')
        model = create_model_profile(db, principal, tenant.id, name='model', provider='test', model_name='fake', options={})
        foreign = create_model_profile(db, principal, other.id, name='foreign', provider='test', model_name='fake', options={})
        return principal, tenant.id, model.id, foreign.id


def _create(factory, principal, tenant_id, model_id, behavior, *, name='Native'):
    with factory() as db:
        return create_agent(db, principal, tenant_id, name=name, description='', runtime_type='native',
                            instructions='x', model_profile_id=model_id,
                            budgets={'max_tokens': 1000, 'behavior': behavior}, bindings=[])


def _update(factory, principal, tenant_id, agent_id, model_id, behavior):
    with factory() as db:
        return update_agent(db, principal, tenant_id, agent_id, name='Native', description='', runtime_type='native',
                            instructions='x', model_profile_id=model_id,
                            budgets={'max_tokens': 1000, 'behavior': behavior}, bindings=[])


def test_a_valid_behavior_saves_on_create_and_update(database):
    principal, tenant_id, model_id, _ = _setup(database)
    agent = _create(database, principal, tenant_id, model_id, {'working_memory': True})
    assert agent.status == 'active'
    updated = _update(database, principal, tenant_id, agent.id, model_id, {'working_memory': False})
    assert updated.budgets['behavior']['working_memory'] is False


@pytest.mark.parametrize('behavior', [
    {'tool_output_inline_limit': 5},                        # retired / unknown key
    {'compact_low_ratio': 0.9, 'compact_high_ratio': 0.5},  # retired / unknown key
    {'model_retries': 99},                                  # above the allowed range
    {'sandbox_exec_timeout_seconds': 0},                    # below the allowed range
    {'working_memory': 'false'},                            # must be a boolean
    {'unknown_key': 1},                                     # not a Native setting
])
def test_create_and_update_reject_invalid_native_behavior(database, behavior):
    principal, tenant_id, model_id, _ = _setup(database)
    with pytest.raises((InvalidConfiguration, ValueError)):
        _create(database, principal, tenant_id, model_id, behavior)
    agent = _create(database, principal, tenant_id, model_id, {'working_memory': True}, name='Valid')
    with pytest.raises((InvalidConfiguration, ValueError)):
        _update(database, principal, tenant_id, agent.id, model_id, behavior)


@pytest.mark.parametrize('field', ['compaction_model_profile_id', 'vision_model_profile_id'])
def test_create_and_update_accept_a_behavior_model_of_the_same_tenant(database, field):
    principal, tenant_id, model_id, _ = _setup(database)
    agent = _create(database, principal, tenant_id, model_id, {field: str(model_id)})
    assert agent.budgets['behavior'][field] == str(model_id)
    updated = _update(database, principal, tenant_id, agent.id, model_id, {field: str(model_id)})
    assert updated.budgets['behavior'][field] == str(model_id)


@pytest.mark.parametrize('field', ['compaction_model_profile_id', 'vision_model_profile_id'])
def test_create_and_update_reject_a_behavior_model_outside_the_tenant(database, field):
    principal, tenant_id, model_id, foreign_id = _setup(database)
    with pytest.raises(NotFound):  # authorize_model reports foreign profiles as unavailable
        _create(database, principal, tenant_id, model_id, {field: str(foreign_id)})
    agent = _create(database, principal, tenant_id, model_id, {}, name='Valid')
    with pytest.raises(NotFound):
        _update(database, principal, tenant_id, agent.id, model_id, {field: str(foreign_id)})
