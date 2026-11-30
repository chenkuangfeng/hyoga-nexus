"""企业管理员与员工双入口绑定、十平台配置和路由生命周期。"""
from uuid import UUID

import pytest
from sqlalchemy import select

from nexus_platform.channels import service
from nexus_platform.channels.configuration import normalize, PERSONAL_CHANNEL_KINDS, ENTERPRISE_CHANNEL_KINDS
from nexus_platform.errors import Conflict, Forbidden, InvalidConfiguration
from nexus_platform.persistence.models import AgentChannelRecord, RunRecord, ChannelSessionBindingRecord, ChannelDeliveryRecord
from test_channels import env, OWNER, MEMBER, OTHER, _grant_use, _finish, _wecom_app, _wecom_identity
from test_platform import database
from test_personal_im import bind, send
from test_tenant_roles import _uid

CONFIGS = {
    'wecom_bot': {'bot_id': 'bot', 'secret': 'secret-value'},
    'wecom_app': {'corp_id': 'corp', 'corp_agent_id': '123', 'agent_secret': 'secret-value', 'token': 'verify', 'encoding_aes_key': 'a' * 43},
    'wechat': {}, 'qq': {'app_id': 'qq', 'app_secret': 'secret-value'},
    'dingtalk': {'app_id': 'ding', 'app_secret': 'secret-value'},
    'feishu': {'app_id': 'cli-fs', 'app_secret': 'secret-value'},
    'lark': {'app_id': 'cli-lark', 'app_secret': 'secret-value'},
    'slack': {'app_token': 'xapp-secret-value', 'bot_token': 'xoxb-secret-value'},
    'telegram': {'bot_token': '123:secret-value'},
    'mattermost': {'site_url': 'https://chat.example.com', 'bot_token': 'secret-value', 'outgoing_token': 'verify'},
    'yunzhijia': {'send_msg_url': 'https://www.yunzhijia.com/send?token=secret-value', 'secret': 'verify'},
}


@pytest.mark.parametrize('kind', sorted(ENTERPRISE_CHANNEL_KINDS))
def test_admin_creates_each_platform_without_secret_readback(env, kind):
    factory, tid, agent, _ = env
    mode = 'webhook' if kind in ('wecom_app', 'mattermost', 'yunzhijia') else 'longpoll' if kind == 'wechat' else 'websocket'
    with factory() as db:
        value = service.create_channel(db, OWNER, tid, agent, kind=kind, config=CONFIGS[kind], mode=mode)
    assert value['mode'] == mode
    assert not value['personal_binding']
    assert 'secret-value' not in str(value)
    with factory() as db:
        stored = db.get(AgentChannelRecord, UUID(value['id']))
        if kind != 'wechat':
            assert stored.connection_key


def test_admin_maps_members_and_employee_can_also_bind(env):
    factory, tid, agent, _ = env
    for actor in (MEMBER, OTHER):
        _grant_use(factory, tid, agent, actor)
    with factory() as db:
        channel = service.create_channel(db, OWNER, tid, agent, kind='slack', mode='websocket', config=CONFIGS['slack'])
    cid = UUID(channel['id'])
    with factory() as db:
        service.bind_account(db, OWNER, tid, cid, _uid(factory, MEMBER), 'alice')
    first = send(factory, channel, 'alice')
    assert first.run_id
    with factory() as db:
        with pytest.raises(Forbidden):
            service.bind_account(db, MEMBER, tid, cid, _uid(factory, OTHER), 'bob')
    bind(factory, tid, channel, actor=OTHER, sender='bob')
    second = send(factory, channel, 'bob', 'm2')
    with factory() as db:
        a, b = db.get(RunRecord, first.run_id), db.get(RunRecord, second.run_id)
        assert a.session_id != b.session_id and a.principal_id != b.principal_id
    _finish(factory, first.run_id, 'private answer')
    with factory() as db:
        service.bind_account(db, OWNER, tid, cid, _uid(factory, MEMBER), None)
    with factory() as db, db.begin():
        assert not service.pending_replies(db)
    assert send(factory, channel, 'alice', 'm3').run_id is None


def test_wecom_directory_members_do_not_need_personal_claim(env):
    factory, tid, agent, _ = env
    _wecom_app(factory, tid, agent)
    _wecom_identity(factory, MEMBER, 'alice')
    _grant_use(factory, tid, agent, MEMBER)
    with factory() as db:
        channel = service.create_channel(db, OWNER, tid, agent, kind='wecom_bot', config=CONFIGS['wecom_bot'])
    assert send(factory, channel, 'alice').run_id
    with factory() as db:
        service.unbind_member(db, MEMBER, tid, UUID(channel['id']))
    assert send(factory, channel, 'alice', 'after-unbind').run_id is None


def test_edit_and_reenable_preserve_secrets_and_remove_old_route(env):
    factory, tid, agent, _ = env
    _grant_use(factory, tid, agent, MEMBER)
    with factory() as db:
        channel = service.create_channel(db, MEMBER, tid, agent, kind='telegram', personal_binding=True,
            mode='websocket', config=CONFIGS['telegram'])
    bind(factory, tid, channel, sender='alice')
    first = send(factory, channel, 'alice')
    with factory() as db:
        value = service.update_channel(db, MEMBER, tid, UUID(channel['id']), {'name': 'Renamed', 'config': {'bot_token': ''}, 'enabled': False})
    assert value['status'] == 'disabled'
    with factory() as db:
        value = service.update_channel(db, MEMBER, tid, UUID(channel['id']), {'enabled': True, 'session_mode': 'thread'})
    assert value['status'] == 'active'
    with factory() as db:
        assert service.channel_config(db.get(AgentChannelRecord, UUID(channel['id'])))['bot_token'] == '123:secret-value'
        assert not db.scalar(select(ChannelSessionBindingRecord).where(ChannelSessionBindingRecord.session_id == db.get(RunRecord, first.run_id).session_id))
    with factory() as db:
        with pytest.raises(Exception):
            service.update_channel(db, OTHER, tid, UUID(channel['id']), {'name': 'stolen'})


def test_modes_and_missing_callback_secrets_fail_closed():
    assert normalize('feishu', 'websocket', CONFIGS['feishu'])[0] == 'websocket'
    for kind in ('feishu', 'lark', 'slack', 'telegram'):
        with pytest.raises(Exception):
            normalize(kind, 'webhook', CONFIGS[kind])


@pytest.mark.parametrize('kind', list(CONFIGS))
def test_channel_kinds_have_one_creation_ownership(env, kind):
    factory, tid, agent, _ = env
    _grant_use(factory, tid, agent, MEMBER)
    personal = kind in PERSONAL_CHANNEL_KINDS
    assert personal != (kind in ENTERPRISE_CHANNEL_KINDS)
    with factory() as db:
        with pytest.raises(InvalidConfiguration, match='ownership'):
            service.create_channel(db, OWNER, tid, agent, kind=kind,
                                   personal_binding=not personal, config=CONFIGS[kind])


def test_existing_cross_category_connection_remains_editable(env):
    factory, tid, agent, _ = env
    _grant_use(factory, tid, agent, MEMBER)
    with factory() as db:
        channel = service.create_channel(db, OWNER, tid, agent, kind='slack', config=CONFIGS['slack'])
    # Simulate a personal Slack connection saved before the product taxonomy changed.
    with factory() as db, db.begin():
        row = db.get(AgentChannelRecord, UUID(channel['id']))
        row.personal_binding, row.owner_user_id = True, _uid(factory, MEMBER)
    with factory() as db:
        updated = service.update_channel(db, MEMBER, tid, UUID(channel['id']),
                                         {'name': 'Legacy Slack', 'config': {'bot_token': ''}})
    assert updated['name'] == 'Legacy Slack'
    assert 'secret-value' not in str(updated)
    with factory() as db:
        assert service.channel_config(db.get(AgentChannelRecord, UUID(channel['id'])))['bot_token'] == 'xoxb-secret-value'
