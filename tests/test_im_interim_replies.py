"""IM 中间助手回复转发、等待思考占位与原生 typing 指示器专项测试。"""
from __future__ import annotations

import asyncio
import json
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select

from nexus_core.platform import new_id, utc_now
from nexus_connectors.common.extended import Bot
from nexus_connectors.wechat.ilink import ILinkClient, ILinkError
from nexus_platform.channels import service
from nexus_platform.channels.configuration import KINDS
from nexus_platform.persistence.models import (
    AgentChannelRecord,
    ChannelDeliveryRecord,
    ChannelMemberBindingRecord,
    MessageRecord,
    RunEventRecord,
    RunRecord,
)
from nexus_worker import channels as worker_channels
from test_channels import MEMBER, OWNER, _finish, _grant_use, _wecom_app, _wecom_identity, env  # noqa: F401
from test_im_management import CONFIGS
from test_personal_im import bind, create, send
from test_platform import database  # noqa: F401


def _append_event(factory, run_id: UUID, event_type: str, payload: dict) -> int:
    with factory() as db, db.begin():
        seq = (db.scalar(select(func.max(RunEventRecord.sequence)).where(RunEventRecord.run_id == run_id)) or 0) + 1
        db.add(RunEventRecord(
            id=new_id(),
            run_id=run_id,
            sequence=seq,
            event_type=event_type,
            payload=payload,
            schema_version=1,
            occurred_at=utc_now(),
        ))
        return seq


def _set_running(factory, run_id: UUID) -> None:
    with factory() as db, db.begin():
        db.get(RunRecord, run_id).status = 'running'


def _activate_wechat(factory, channel_id: UUID, external_user: str = 'wx-user') -> None:
    with factory() as db, db.begin():
        row = db.get(AgentChannelRecord, channel_id)
        row.status = 'active'
        row.bound_external_id = external_user
        service.store_config(row, {'bot_token': 'tok', 'base_url': 'https://ilinkai.weixin.qq.com'})


class FakeILink:
    def __init__(self):
        self.sent: list[tuple[str, str, str]] = []
        self.typing_calls: list[tuple[str, str, bool, str]] = []
        self.send_error: Exception | None = None

    async def send_text(self, to_user_id: str, text: str, context_token: str = '') -> None:
        if self.send_error:
            raise self.send_error
        self.sent.append((to_user_id, text, context_token))

    async def send_typing(self, user_id: str, context_token: str = '', *, typing: bool = True,
                          typing_ticket: str = '') -> str | None:
        self.typing_calls.append((user_id, context_token, typing, typing_ticket))
        return typing_ticket or 'cached-ticket-1'


def test_wechat_forwards_interim_replies_in_order_and_manages_typing(env):
    worker_channels._TYPING_SENT.clear()
    worker_channels._WECHAT_TICKETS.clear()
    factory, tid, _, personal = env
    channel = create(factory, tid, personal, kind='wechat')
    cid = UUID(channel['id'])
    _activate_wechat(factory, cid, 'wx-me')

    with factory() as db:
        submitted = service.process_inbound(
            db, cid, sender='wx-me', conversation='wx-me', text='查一下报错日志',
            message_id='wx-m1', reply_context='ctx-1',
        )
    assert submitted.run_id
    _set_running(factory, submitted.run_id)

    transport = FakeILink()
    # 等待阶段无正文：不发文字消息，但触发原生 typing=True 并缓存 ticket
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is False
    assert transport.sent == []
    assert transport.typing_calls == [('wx-me', 'ctx-1', True, '')]

    # 第一条中间助手回复到达并投递；随后重新点亮 typing（复用缓存 ticket）
    _append_event(factory, submitted.run_id, 'message.completed', {'turn': 1, 'text': '我先查一下日志。', 'interim': True})
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is True
    assert transport.sent == [('wx-me', '我先查一下日志。', 'ctx-1')]
    assert transport.typing_calls[-1] == ('wx-me', 'ctx-1', True, 'cached-ticket-1')

    # 同一条中间回复不会重复发送
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is False
    assert len(transport.sent) == 1

    # 第二条中间助手回复按顺序投递
    _append_event(factory, submitted.run_id, 'message.completed', {'turn': 2, 'text': '已定位到错误，正在汇总。', 'interim': True})
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is True
    assert [text for _, text, _ in transport.sent] == ['我先查一下日志。', '已定位到错误，正在汇总。']

    # Run 完成：发送最终回复并取消微信 typing
    _finish(factory, submitted.run_id, '根因是连接超时，已给出修复建议。')
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is True
    assert [text for _, text, _ in transport.sent] == [
        '我先查一下日志。',
        '已定位到错误，正在汇总。',
        '根因是连接超时，已给出修复建议。',
    ]
    assert transport.typing_calls[-1] == ('wx-me', 'ctx-1', False, 'cached-ticket-1')
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is False


def test_wechat_interim_failure_does_not_swallow_final_reply_or_exhaust_retries(env):
    worker_channels._TYPING_SENT.clear()
    worker_channels._WECHAT_TICKETS.clear()
    factory, tid, _, personal = env
    channel = create(factory, tid, personal, kind='wechat')
    cid = UUID(channel['id'])
    _activate_wechat(factory, cid, 'wx-me')

    with factory() as db:
        submitted = service.process_inbound(
            db, cid, sender='wx-me', conversation='wx-me', text='帮我分析',
            message_id='wx-m2', reply_context='ctx-2',
        )
    _set_running(factory, submitted.run_id)
    transport = FakeILink()

    # 模拟中间回复发送异常：不得重复盲发，也不得阻塞最终回复
    _append_event(factory, submitted.run_id, 'message.completed', {'turn': 1, 'text': '正在读取文件。', 'interim': True})
    transport.send_error = ILinkError('transient', retry=False)
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is True
    assert transport.sent == []
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is False  # 不盲目重发失败的中间消息

    # 恢复网络后，终稿正常投递
    transport.send_error = None
    _finish(factory, submitted.run_id, '分析完毕。')
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is True
    assert transport.sent == [('wx-me', '分析完毕。', 'ctx-2')]


@pytest.mark.parametrize('kind', ['qq', 'feishu', 'slack', 'telegram', 'yunzhijia'])
def test_non_stream_channels_send_interim_as_independent_text_messages(env, kind, monkeypatch):
    factory, tid, company, _ = env
    _grant_use(factory, tid, company, MEMBER)
    personal = kind in ('qq', 'telegram')
    with factory() as db:
        channel = service.create_channel(
            db, MEMBER if personal else OWNER, tid, company, kind=kind,
            personal_binding=personal, output_mode='full',
            mode='webhook' if kind in ('feishu', 'yunzhijia') else 'websocket',
            config=CONFIGS[kind] | ({'verification_token': 'v', 'encrypt_key': 'k'} if kind == 'feishu' else {}),
        )
    bind(factory, tid, channel, actor=MEMBER, sender='alice')
    submitted = send(factory, channel, sender='alice', message_id=f'msg-{kind}')
    _set_running(factory, submitted.run_id)

    sent_texts: list[tuple[str, int]] = []

    async def fake_send_text(self, recipient, text, context='', *, delivery_id='', finish=True, message_sequence=1):
        sent_texts.append((text, message_sequence))

    async def fail_update(self, *args, **kwargs):
        raise AssertionError('full-mode or non-editable IM must use send_text for interim replies')

    async def noop_typing(self, *args, **kwargs):
        return None

    monkeypatch.setattr(Bot, 'send_text', fake_send_text)
    monkeypatch.setattr(Bot, 'send_update', fail_update)
    monkeypatch.setattr(Bot, 'send_typing', noop_typing)

    _append_event(factory, submitted.run_id, 'message.completed', {'turn': 1, 'text': '先检索资料。', 'interim': True})
    assert worker_channels.delivery_tick(factory) is True
    assert sent_texts == [('先检索资料。', 1)]

    _finish(factory, submitted.run_id, '检索结果如下。')
    assert worker_channels.delivery_tick(factory) is True
    assert sent_texts == [('先检索资料。', 1), ('检索结果如下。', 2)]


def test_stream_channel_shows_thinking_seals_interim_and_starts_new_message(env, monkeypatch):
    factory, tid, company, _ = env
    _grant_use(factory, tid, company, MEMBER)
    with factory() as db:
        channel = service.create_channel(
            db, OWNER, tid, company, kind='feishu', mode='websocket', output_mode='stream',
            config=CONFIGS['feishu'],
        )
    bind(factory, tid, channel, actor=MEMBER, sender='alice')
    submitted = send(factory, channel, sender='alice', message_id='fs-stream-1')
    _set_running(factory, submitted.run_id)

    updates: list[tuple[str | None, str, bool]] = []
    counter = 0

    async def fake_update(self, recipient, text, context='', *, remote_id=None, delivery_id='', finish=False):
        nonlocal counter
        if remote_id is None:
            counter += 1
            remote_id = f'feishu-msg-{counter}'
        updates.append((remote_id, text, finish))
        return remote_id

    monkeypatch.setattr(Bot, 'send_update', fake_update)

    # 1. 进入 running：先发“正在思考…”占位，原地等待
    assert worker_channels.delivery_tick(factory) is True
    assert updates[-1] == ('feishu-msg-1', service.THINKING_TEXT, False)
    assert worker_channels.delivery_tick(factory) is False  # 不重复发占位

    # 2. 流式 delta 原地更新同一条消息
    _append_event(factory, submitted.run_id, 'message.delta', {'turn': 1, 'text': '我先查'})
    assert worker_channels.delivery_tick(factory) is True
    assert updates[-1] == ('feishu-msg-1', '我先查', False)

    # 3. 中间助手回复定稿：原地覆盖并封口，清空 remote_message_id 保留该消息
    _append_event(factory, submitted.run_id, 'message.completed', {'turn': 1, 'text': '我先查一下知识库。', 'interim': True})
    assert worker_channels.delivery_tick(factory) is True
    assert updates[-1] == ('feishu-msg-1', '我先查一下知识库。', True)
    with factory() as db:
        assert db.get(ChannelDeliveryRecord, submitted.run_id).remote_message_id is None

    # 4. 下一轮开始调用工具：新开第二条消息展示“正在思考…”
    _append_event(factory, submitted.run_id, 'tool.started', {'invocation_id': 't1', 'name': 'search_knowledge'})
    assert worker_channels.delivery_tick(factory) is True
    assert updates[-1] == ('feishu-msg-2', service.THINKING_TEXT, False)

    # 5. 最终回答原地更新第二条消息并封口，不会覆盖第一条中间助手回复
    _finish(factory, submitted.run_id, '这是最终答案。')
    assert worker_channels.delivery_tick(factory) is True
    assert updates[-1] == ('feishu-msg-2', '这是最终答案。', True)


def test_wecom_bot_seals_interim_and_rotates_stream_key(env):
    factory, tid, company, _ = env
    _grant_use(factory, tid, company, MEMBER)
    with factory() as db:
        channel = service.create_channel(
            db, OWNER, tid, company, kind='wecom_bot', mode='websocket', output_mode='stream',
            config=CONFIGS['wecom_bot'],
        )
    bind(factory, tid, channel, actor=MEMBER, sender='alice')
    submitted = send(factory, channel, sender='alice', message_id='wecom-1')
    _set_running(factory, submitted.run_id)

    # 入站已立即发“正在思考…”，无新事件时不重复发占位
    with factory() as db, db.begin():
        assert service.pending_replies(db, kinds=('wecom_bot',)) == []

    # 第一条 interim 沿用 str(run_id) 并封口 finish=True
    _append_event(factory, submitted.run_id, 'message.completed', {'turn': 1, 'text': '先核对数据。', 'interim': True})
    with factory() as db, db.begin():
        first = service.pending_replies(db, kinds=('wecom_bot',))[0]
        assert first.text == '先核对数据。' and first.interim is True and first.finish is True
        assert first.stream_key == str(submitted.run_id)
        service.mark_delivery(db, submitted.run_id, sent=True, interim=True, clear_remote=True)

    # 最终回答自动切换新的 stream_key，不往已封口的流里写
    _finish(factory, submitted.run_id, '核对完成。')
    with factory() as db, db.begin():
        final = service.pending_replies(db, kinds=('wecom_bot',))[0]
        assert final.text == '核对完成。' and final.interim is False and final.finish is True
        assert final.stream_key != first.stream_key


def test_ilink_client_get_config_and_send_typing_protocol():
    calls: list[tuple[str, dict]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        calls.append((request.url.path, body))
        if request.url.path == '/ilink/bot/getconfig':
            return httpx.Response(200, json={'ret': 0, 'typing_ticket': 'tk-123'})
        return httpx.Response(200, json={'ret': 0})

    client = ILinkClient('bot-tok', transport=httpx.MockTransport(handler))
    ticket = asyncio.run(client.send_typing('wx-u1', 'ctx-u1', typing=True))
    assert ticket == 'tk-123'
    assert calls[0][0] == '/ilink/bot/getconfig'
    assert calls[0][1]['ilink_user_id'] == 'wx-u1' and calls[0][1]['context_token'] == 'ctx-u1'
    assert calls[1][0] == '/ilink/bot/sendtyping'
    assert calls[1][1]['ilink_user_id'] == 'wx-u1'
    assert calls[1][1]['typing_ticket'] == 'tk-123'
    assert calls[1][1]['status'] == 1

    # 复用已获取 ticket 取消 typing 时不再重复请求 getconfig
    calls.clear()
    asyncio.run(client.send_typing('wx-u1', 'ctx-u1', typing=False, typing_ticket=ticket))
    assert len(calls) == 1 and calls[0][0] == '/ilink/bot/sendtyping' and calls[0][1]['status'] == 2


def test_telegram_and_mattermost_send_typing_protocol(monkeypatch):
    requests_sent: list[tuple[str, str, dict]] = []

    async def fake_safe_request(client, method, url, **kwargs):
        requests_sent.append((method, url, kwargs.get('json') or {}))
        return {'ok': True}

    monkeypatch.setattr('nexus_connectors.common.extended.safe_request', fake_safe_request)

    tg = Bot('telegram', {'bot_token': '123:abc'})
    asyncio.run(tg.send_typing('u1', json.dumps({'chat': 'c1', 'thread': '99'})))
    assert requests_sent[-1] == (
        'POST',
        'https://api.telegram.org/bot123:abc/sendChatAction',
        {'chat_id': 'c1', 'action': 'typing', 'message_thread_id': '99'},
    )

    mm = Bot('mattermost', {'site_url': 'https://chat.example.com', 'bot_token': 'mm-tok'})
    asyncio.run(mm.send_typing('u1', json.dumps({'chat': 'ch1', 'thread': 'root1'})))
    assert requests_sent[-1] == (
        'POST',
        'https://chat.example.com/api/v4/users/me/typing',
        {'channel_id': 'ch1', 'parent_id': 'root1'},
    )


def test_revoked_channel_stops_interim_delivery_and_typing(env):
    worker_channels._TYPING_SENT.clear()
    worker_channels._WECHAT_TICKETS.clear()
    factory, tid, _, personal = env
    channel = create(factory, tid, personal, kind='wechat')
    cid = UUID(channel['id'])
    _activate_wechat(factory, cid, 'wx-me')
    with factory() as db:
        submitted = service.process_inbound(
            db, cid, sender='wx-me', conversation='wx-me', text='测试撤权',
            message_id='wx-revoke', reply_context='ctx-r',
        )
    _set_running(factory, submitted.run_id)
    _append_event(factory, submitted.run_id, 'message.completed', {'turn': 1, 'text': '准备执行。', 'interim': True})

    with factory() as db:
        service.disable_channel(db, MEMBER, tid, cid)

    transport = FakeILink()
    assert worker_channels.delivery_tick(factory, ilink=lambda _: transport) is False
    assert transport.sent == []
    assert transport.typing_calls == []
    with factory() as db:
        assert service.active_typing_targets(db) == []
        assert db.get(ChannelDeliveryRecord, submitted.run_id).last_error == 'permission_revoked'


def test_wechat_receives_interim_and_final_from_real_native_orchestrator_events(database, deployment_config):
    from cryptography.fernet import Fernet
    from nexus_core.runtime import ModelChunk, ToolDefinition, ToolResult
    from nexus_platform.persistence.models import AgentVersionRecord, ChannelSessionBindingRecord
    from nexus_tools.registry import RegisteredTool, ToolRegistry
    from nexus_worker.__main__ import run_once
    from test_native_runtime import FakeModel, call, stack

    worker_channels._TYPING_SENT.clear()
    worker_channels._WECHAT_TICKETS.clear()
    deployment_config(f'[security]\ncredential_encryption_key = "{Fernet.generate_key().decode()}"\n')
    principal, tenant, session, run, _ = stack(database, ['echo'])

    with database() as db:
        agent_id = db.get(AgentVersionRecord, session.agent_version_id).agent_id
    with database() as db:
        cid = UUID(service.create_channel(db, principal, tenant.id, agent_id, kind='wechat')['id'])
    _activate_wechat(database, cid, 'wx-owner')
    with database() as db, db.begin():
        db.add(ChannelSessionBindingRecord(
            id=new_id(), channel_id=cid, conversation='wx-owner',
            user_id=run.principal_id, session_id=session.id, created_at=utc_now(),
        ))
        db.add(ChannelDeliveryRecord(
            run_id=run.id, channel_id=cid, conversation='wx-owner', recipient='wx-owner',
            reply_context='ctx-real', status='pending', attempts=0, created_at=utc_now(), updated_at=utc_now(),
        ))

    transport = FakeILink()
    registry = ToolRegistry()

    async def echo(args, ctx):
        # 模拟独立 worker 线程在工具执行期间运行 delivery_tick，验证中间助手回复可实时投递给微信
        assert await asyncio.to_thread(worker_channels.delivery_tick, database, ilink=lambda _: transport) is True
        return ToolResult(args.get('v', ''))

    registry.register(RegisteredTool(
        ToolDefinition('echo', 'echo input', {'type': 'object', 'properties': {'v': {'type': 'string'}}}),
        echo,
        lambda result: str(result.data),
    ))
    model = FakeModel([
        [ModelChunk('text', text='我先帮你调用工具检查一下。'), call('echo', '{"v":"ok"}')],
        [ModelChunk('text', text='检查完成，一切正常。')],
    ])
    run_once(database, 'worker', model_factory=lambda _: model, registry_factory=lambda _: registry)
    # Run 完成后再 tick 一次投递终稿
    assert worker_channels.delivery_tick(database, ilink=lambda _: transport) is True
    assert transport.sent == [
        ('wx-owner', '我先帮你调用工具检查一下。', 'ctx-real'),
        ('wx-owner', '检查完成，一切正常。', 'ctx-real'),
    ]

