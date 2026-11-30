"""五平台个人绑定、统一历史、权限和故障恢复；真实账号验收另行执行。"""
import asyncio
import base64
import hashlib
import json
import time
from datetime import timedelta
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from sqlalchemy import select

from nexus_core.platform import utc_now
from nexus_platform.channels import service
from nexus_platform.errors import Forbidden
from nexus_platform.persistence.models import (AgentChannelRecord, ChannelMessageRecord, ChannelDeliveryRecord,
                                               MessageRecord, RunRecord, ChannelSessionBindingRecord)
from test_channels import env, _grant_use, _finish, OWNER, MEMBER, OTHER
from test_platform import database


def create(factory, tid, agent, actor=MEMBER, kind='qq'):
    config = {'bot_id': 'bot', 'secret': 'secret'} if kind == 'wecom_bot' else {'app_id': 'app-' + actor.id, 'app_secret': 'secret'}
    if kind == 'telegram':
        config = {'bot_token': '123:' + actor.id}
    if kind == 'feishu':
        config.update(verification_token='token', encrypt_key='encrypt')
    with factory() as db:
        return service.create_channel(db, actor, tid, agent, kind=kind, personal_binding=True,
                                      config=None if kind == 'wechat' else config)


def bind(factory, tid, channel, actor=MEMBER, sender='external'):
    with factory() as db:
        code = service.issue_claim(db, actor, tid, UUID(channel['id']))['code']
    with factory() as db:
        result = service.process_inbound(db, UUID(channel['id']), sender=sender, conversation=sender,
                                         text=code, message_id='claim-' + sender)
    assert result.reply and '绑定成功' in result.reply


def send(factory, channel, sender='external', message_id='m1'):
    with factory() as db:
        return service.process_inbound(db, UUID(channel['id']), sender=sender, conversation=sender,
                                       text='你好', message_id=message_id)


@pytest.mark.parametrize('kind', ['wechat', 'qq', 'telegram'])
def test_member_binds_shared_agent_with_use_permission(env, kind):
    factory, tid, company, _ = env
    _grant_use(factory, tid, company, MEMBER)
    channel = create(factory, tid, company, kind=kind)
    assert channel['personal_binding'] is True
    with factory() as db:
        assert len(service.list_agent_channels(db, MEMBER, tid, company)) == 1
    with factory() as db:
        with pytest.raises(Forbidden):
            service.list_agent_channels(db, OTHER, tid, company)
    assert 'secret' not in json.dumps(channel)
    if kind != 'wechat':
        with factory() as db:
            with pytest.raises(Exception):
                service.issue_claim(db, OTHER, tid, UUID(channel['id']))


def test_two_users_share_agent_but_not_history_and_web_run_does_not_deliver(env):
    factory, tid, company, _ = env
    for actor in (MEMBER, OTHER):
        _grant_use(factory, tid, company, actor)
    channels = [create(factory, tid, company, actor=actor) for actor in (MEMBER, OTHER)]
    for actor, channel, sender in zip((MEMBER, OTHER), channels, ('alice', 'bob')):
        bind(factory, tid, channel, actor=actor, sender=sender)
    first = send(factory, channels[0], sender='alice')
    second = send(factory, channels[1], sender='bob')
    assert first.run_id and second.run_id
    with factory() as db:
        runs = [db.get(RunRecord, result.run_id) for result in (first, second)]
        assert runs[0].session_id != runs[1].session_id
        assert len(db.scalars(select(MessageRecord)).all()) == 2
        session_id = runs[0].session_id
    from nexus_platform.runs.compatibility import create_run
    with factory() as db:
        web_run, _ = create_run(db, MEMBER, tid, session_id, message='Web followup', idempotency_key='web-1')
    with factory() as db:
        assert db.get(ChannelDeliveryRecord, web_run.id) is None
        assert len(db.scalars(select(MessageRecord).where(MessageRecord.session_id == session_id)).all()) == 2
    assert send(factory, channels[0], sender='alice').status == 'duplicate'
    assert send(factory, channels[0], sender='bob', message_id='intruder').run_id is None


def test_claim_refresh_expiry_and_consumption(env):
    factory, tid, _, personal = env
    channel = create(factory, tid, personal)
    cid = UUID(channel['id'])
    with factory() as db:
        old = service.issue_claim(db, MEMBER, tid, cid)['code']
    with factory() as db:
        new = service.issue_claim(db, MEMBER, tid, cid)['code']
    assert old != new
    with factory() as db:
        result = service.process_inbound(db, cid, sender='bad', conversation='bad', text=old, message_id='bad')
        assert result.run_id is None
    with factory() as db, db.begin():
        db.get(AgentChannelRecord, cid).claim_expires_at = utc_now() - timedelta(seconds=1)
    with factory() as db:
        service.process_inbound(db, cid, sender='bad', conversation='bad', text=new, message_id='expired')
    with factory() as db:
        assert db.get(AgentChannelRecord, cid).bound_external_id is None
    bind(factory, tid, channel)
    with factory() as db:
        row = db.get(AgentChannelRecord, cid)
        assert row.claim_code_hash is None and row.bound_external_id == 'external'


def test_inbox_can_resume_after_run_submission_crash(env, monkeypatch):
    factory, tid, _, personal = env
    channel = create(factory, tid, personal)
    bind(factory, tid, channel)
    from nexus_platform.runs import compatibility
    original = compatibility.create_run
    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('simulated crash after Run commit')
    monkeypatch.setattr(compatibility, 'create_run', crash)
    with pytest.raises(RuntimeError):
        send(factory, channel)
    monkeypatch.setattr(compatibility, 'create_run', original)
    with factory() as db, db.begin():
        inbox = db.get(ChannelMessageRecord, (UUID(channel['id']), 'm1'))
        assert not inbox.processed
        inbox.processing_until = utc_now() - timedelta(seconds=1)
    result = send(factory, channel)
    assert result.status == 'submitted'
    with factory() as db:
        assert len(db.scalars(select(RunRecord)).all()) == 1
        assert len(db.scalars(select(MessageRecord)).all()) == 1
        assert db.get(ChannelDeliveryRecord, result.run_id)


def test_stopped_channel_cannot_deliver_and_claim_is_exclusive(env):
    factory, tid, _, personal = env
    channel = create(factory, tid, personal)
    bind(factory, tid, channel)
    result = send(factory, channel)
    _finish(factory, result.run_id, '答案')
    with factory() as db, db.begin():
        assert len(service.pending_replies(db)) == 1
    with factory() as db, db.begin():
        assert service.pending_replies(db) == []
        service.mark_delivery(db, result.run_id, sent=False, error='rejected', retry=True)
    with factory() as db:
        service.disable_channel(db, MEMBER, tid, UUID(channel['id']))
    with factory() as db, db.begin():
        assert service.pending_replies(db) == []
        assert db.get(ChannelDeliveryRecord, result.run_id).status == 'failed'


def test_feishu_encrypted_signature_and_tampering():
    from nexus_platform.channels.feishu import verify_event
    config = {'app_id': 'app', 'verification_token': 'token', 'encrypt_key': 'key'}
    payload = json.dumps({'header': {'app_id': 'app', 'token': 'token'}}).encode()
    pad = PKCS7(128).padder()
    padded = pad.update(payload) + pad.finalize()
    iv = b'a' * 16
    cipher = Cipher(algorithms.AES(hashlib.sha256(b'key').digest()), modes.CBC(iv)).encryptor()
    raw = json.dumps({'encrypt': base64.b64encode(iv + cipher.update(padded) + cipher.finalize()).decode()}).encode()
    timestamp, nonce = str(int(time.time())), 'nonce'
    headers = {'x-lark-request-timestamp': timestamp, 'x-lark-request-nonce': nonce,
               'x-lark-signature': hashlib.sha256((timestamp + nonce + 'key').encode() + raw).hexdigest()}
    assert verify_event(raw, headers, config)['header']['app_id'] == 'app'
    with pytest.raises(Forbidden):
        verify_event(raw + b' ', headers, config)
    with pytest.raises(Forbidden):
        verify_event(raw, {**headers, 'x-lark-request-timestamp': '1'}, config)


def test_waiting_notification_does_not_swallow_final_reply(env):
    factory, tid, _, personal = env
    channel = create(factory, tid, personal)
    bind(factory, tid, channel)
    result = send(factory, channel)
    with factory() as db, db.begin():
        db.get(RunRecord, result.run_id).status = 'waiting_approval'
    with factory() as db, db.begin():
        replies = service.pending_replies(db)
        assert len(replies) == 1 and '工作台' in replies[0].text
        service.mark_delivery(db, result.run_id, sent=True)
    with factory() as db, db.begin():
        assert service.pending_replies(db) == []
    _finish(factory, result.run_id, '最终答案')
    with factory() as db, db.begin():
        replies = service.pending_replies(db)
        assert len(replies) == 1 and replies[0].text == '最终答案'
        service.mark_delivery(db, result.run_id, sent=True)
    with factory() as db, db.begin():
        assert service.pending_replies(db) == []


def test_revoked_history_resource_is_not_sent(env):
    factory, tid, _, personal = env
    channel = create(factory, tid, personal)
    bind(factory, tid, channel)
    result = send(factory, channel)
    _finish(factory, result.run_id, '不可再披露的内容')
    with factory() as db, db.begin():
        run = db.get(RunRecord, result.run_id)
        snapshot = dict(run.config_snapshot)
        snapshot['resources'] = [{'kind': 'tool', 'resource_id': 'revoked-tool',
                                  'source_tenant_id': str(tid), 'resource_version_id': 'v1'}]
        run.config_snapshot = snapshot
    with factory() as db, db.begin():
        assert service.pending_replies(db) == []
        assert db.get(ChannelDeliveryRecord, result.run_id).last_error == 'permission_revoked'


def test_multibyte_reply_is_bounded_without_truncating_stored_history(env):
    factory, tid, _, personal = env
    channel = create(factory, tid, personal)
    bind(factory, tid, channel)
    result = send(factory, channel)
    full = '中文回答' * 1000
    _finish(factory, result.run_id, full)
    with factory() as db, db.begin():
        reply = service.pending_replies(db)[0]
        assert len(reply.text.encode('utf-8')) <= service.REPLY_LIMIT
        assert '/platform/chat/' in reply.text
        assert db.scalar(select(MessageRecord.content).where(
            MessageRecord.run_id == result.run_id, MessageRecord.role == 'assistant')) == full


def test_qq_signed_webhook_challenge_and_message(env):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from nexus_platform.channels.qq import verify_event
    from nexus_api.http.channels import qq_callback
    from starlette.requests import Request
    factory, tid, _, personal = env
    channel = create(factory, tid, personal, kind='qq')
    bind(factory, tid, channel)
    config = {'app_id': 'app-' + MEMBER.id, 'app_secret': 'secret'}
    key = Ed25519PrivateKey.from_private_bytes((b'secret' * 6)[:32])
    timestamp = str(int(time.time()))

    def signed(event):
        raw = json.dumps(event).encode()
        headers = {'x-signature-timestamp': timestamp,
                   'x-signature-ed25519': key.sign(timestamp.encode() + raw).hex(),
                   'x-bot-appid': config['app_id']}
        return raw, headers

    raw, headers = signed({'op': 13, 'd': {'plain_token': 'challenge', 'event_ts': timestamp}})
    _, response = verify_event(raw, headers, config)
    key.public_key().verify(bytes.fromhex(response['signature']), (timestamp + 'challenge').encode())
    with pytest.raises(Forbidden):
        verify_event(raw, {'x-bot-appid': config['app_id']}, config)
    with pytest.raises(Forbidden):
        verify_event(raw + b' ', headers, config)
    with pytest.raises(Forbidden):
        verify_event(raw, {**headers, 'x-bot-appid': 'other'}, config)

    raw, headers = signed({'op': 0, 't': 'C2C_MESSAGE_CREATE', 'd': {
        'id': 'qq-webhook-1', 'author': {'user_openid': 'external'}, 'content': 'hello'}})
    async def run():
        async def receive():
            return {'type': 'http.request', 'body': raw, 'more_body': False}
        request = Request({'type': 'http', 'headers': [(k.encode(), v.encode()) for k, v in headers.items()]}, receive)
        with factory() as db:
            assert await qq_callback(tid, UUID(channel['id']), request, db) == {'op': 12, 'd': 0}
    asyncio.run(run())
    with factory() as db:
        assert len(db.scalars(select(RunRecord)).all()) == 1
        assert service.claim_channels(db, 'qq', 'worker', lease_seconds=90, limit=5) == []


@pytest.mark.parametrize('kind', ['wecom_bot', 'dingtalk', 'feishu', 'lark'])
def test_shared_bot_serves_members_as_themselves_and_unbind_revokes_delivery(env, kind):
    from nexus_platform.persistence.models import ChannelMemberBindingRecord
    factory, tid, company, _ = env
    for actor in (MEMBER, OTHER):
        _grant_use(factory, tid, company, actor)
    config = {'bot_id': 'shared', 'secret': 'secret'} if kind == 'wecom_bot' else {'app_id': 'shared', 'app_secret': 'secret'}
    if kind == 'feishu':
        config.update(verification_token='token', encrypt_key='key')
    with factory() as db:
        channel = service.create_channel(db, OWNER, tid, company, kind=kind, config=config)
    assert channel['personal_binding'] is False and channel['status'] == 'active'
    bind(factory, tid, channel, actor=MEMBER, sender='alice')
    bind(factory, tid, channel, actor=OTHER, sender='bob')
    first = send(factory, channel, sender='alice', message_id='alice1')
    second = send(factory, channel, sender='bob', message_id='bob1')
    assert first.run_id and second.run_id
    with factory() as db:
        runs = [db.get(RunRecord, result.run_id) for result in (first, second)]
        assert runs[0].principal_id != runs[1].principal_id
        assert runs[0].session_id != runs[1].session_id
        assert len(db.scalars(select(ChannelMemberBindingRecord)).all()) == 2
    with factory() as db:
        listed = service.list_agent_channels(db, MEMBER, tid, company)
        assert listed[0]['member_bound'] and not listed[0]['can_manage']
    with factory() as db:
        with pytest.raises(Forbidden):
            service.disable_channel(db, MEMBER, tid, UUID(channel['id']))
    _finish(factory, first.run_id, 'alice answer')
    _finish(factory, second.run_id, 'bob answer')
    with factory() as db:
        service.unbind_member(db, MEMBER, tid, UUID(channel['id']))
    with factory() as db, db.begin():
        replies = service.pending_replies(db, kinds=(kind,))
        assert [reply.recipient for reply in replies] == ['bob']
    assert send(factory, channel, sender='alice', message_id='after-unbind').run_id is None
    assert send(factory, channel, sender='bob', message_id='bob2').run_id
