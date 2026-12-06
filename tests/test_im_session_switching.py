"""IM 手动/每日新会话：真实平台服务、统一历史和入站幂等，不调用外部平台。"""
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import func, select

from nexus_platform.channels import service
from nexus_platform.persistence.models import (
    ChannelDeliveryRecord, ChannelMessageRecord, ChannelSessionBindingRecord,
    MessageRecord, RunRecord, SessionRecord,
)
from test_channels import (
    env, OWNER, MEMBER, OTHER, _grant_use, _message, _wecom_app, _wecom_identity, _finish,
)
from test_platform import database


@pytest.fixture
def chat(env):
    """企微应用中有智能体使用权且已验证身份的成员。"""
    factory, tid, agent, _ = env
    app_id = _wecom_app(factory, tid, agent)
    with factory() as db:
        channel = service.create_channel(db, OWNER, tid, agent, kind='wecom_app', wecom_app_id=app_id)
    _wecom_identity(factory, MEMBER, 'li')
    _grant_use(factory, tid, agent, MEMBER)
    return factory, tid, agent, UUID(channel['id'])


def receive(chat, text, mid, sender='li'):
    factory, tid, _, _ = chat
    with factory() as db:
        return service.wecom_app_message(db, tid, _message(sender, text, mid))


def current(chat):
    factory, _, _, channel = chat
    with factory() as db:
        return db.scalar(select(ChannelSessionBindingRecord).where(
            ChannelSessionBindingRecord.channel_id == channel,
            ChannelSessionBindingRecord.conversation == 'li')).session_id


@pytest.mark.parametrize('command', ['/new', '/NEW', '/clear', '新建会话'])
def test_manual_switch_preserves_history_and_deduplicates_command(chat, command):
    factory, _, _, _ = chat
    first = receive(chat, '第一条问题', 'first')
    old = current(chat)
    result = receive(chat, command, 'new')
    new = current(chat)
    assert result.status == 'session_reset' and result.run_id is None
    with factory() as db:
        assert db.get(SessionRecord, new).title == '企业微信'
    assert '已新建并切换' in result.reply and old != new
    assert receive(chat, command, 'new').status == 'duplicate'
    assert current(chat) == new
    follow = receive(chat, '第二条问题', 'second')
    with factory() as db:
        assert db.get(RunRecord, follow.run_id).session_id == new
        assert db.get(SessionRecord, old).title == '企业微信 · 第一条问题'
        assert db.get(SessionRecord, new).title == '企业微信 · 第二条问题'
        assert db.scalar(select(MessageRecord.content).where(MessageRecord.run_id == first.run_id)) == '第一条问题'
        assert db.scalar(select(func.count()).select_from(RunRecord)) == 2
        # 旧任务继续留在 Web，不能把旧上下文的回复投到已切换的聊天。
        assert not service.delivery_authorized(db, db.get(RunRecord, first.run_id),
                                              db.get(service.AgentChannelRecord, chat[3]), 'li')


def test_session_title_normalizes_and_truncates_first_message(chat):
    factory, _, _, _ = chat
    first = '检查  上海\n' + '环境' * 25
    assert receive(chat, first, 'first').status == 'submitted'
    session_id = current(chat)
    assert receive(chat, '换一个标题', 'follow').status == 'submitted'
    with factory() as db:
        assert db.get(SessionRecord, session_id).title == '企业微信 · 检查 上海 ' + '环境' * 16 + '环…'


def test_new_before_first_question_and_help_do_not_call_model(chat):
    factory, _, _, _ = chat
    assert receive(chat, '/help', 'help').reply == service.SESSION_HELP
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(SessionRecord)) == 0
    assert receive(chat, '新建会话', 'new').status == 'session_reset'
    new = current(chat)
    assert receive(chat, '/help', 'help2').status == 'command'
    assert current(chat) == new
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RunRecord)) == 0
    assert receive(chat, '如何新建会话？', 'question').status == 'submitted'


def test_command_requires_membership_and_agent_use_permission(chat):
    factory, tid, agent, _ = chat
    assert receive(chat, '/new', 'stranger', 'stranger').status == 'refused'
    _wecom_identity(factory, OTHER, 'wang')
    assert receive(chat, '/new', 'forbidden', 'wang').reply == service.NO_ACCESS
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(SessionRecord)) == 0
    _grant_use(factory, tid, agent, OTHER)
    receive(chat, '/new', 'own')
    member_session = current(chat)
    assert receive(chat, '/new', 'other', 'wang').status == 'session_reset'
    assert current(chat) == member_session


def test_daily_switch_uses_beijing_midnight_and_reuses_session_within_day(chat, monkeypatch):
    factory, _, _, _ = chat
    before_midnight = datetime(2026, 11, 30, 15, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(service, 'utc_now', lambda: before_midnight)
    first = receive(chat, '旧日问题', 'first')
    old = current(chat)
    _finish(factory, first.run_id, '回答')
    with factory() as db, db.begin():
        db.get(ChannelDeliveryRecord, first.run_id).status = 'sent'
    follow = receive(chat, '当天继续', 'same-day')
    assert current(chat) == old
    _finish(factory, follow.run_id, '回答')
    with factory() as db, db.begin():
        db.get(ChannelDeliveryRecord, follow.run_id).status = 'sent'
    monkeypatch.setattr(service, 'utc_now', lambda: before_midnight + timedelta(minutes=1))
    result = receive(chat, '新日问题', 'next-day')
    new = current(chat)
    assert new != old
    receive(chat, '新日继续', 'same-new-day')
    assert current(chat) == new
    with factory() as db:
        assert db.get(RunRecord, result.run_id).session_id == new
        assert db.get(SessionRecord, old).title == '企业微信 · 旧日问题'
        assert db.get(SessionRecord, new).title == '企业微信 · 新日问题'


@pytest.mark.parametrize('state', ['queued', 'running', 'waiting_input', 'waiting_approval',
                                  'pending', 'sending', 'unknown'])
def test_daily_switch_defers_unfinished_tasks_and_undelivered_replies(chat, monkeypatch, state):
    factory, _, _, _ = chat
    yesterday = datetime(2026, 11, 29, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(service, 'utc_now', lambda: yesterday)
    first = receive(chat, '旧问题', 'first')
    old = current(chat)
    with factory() as db, db.begin():
        run, delivery = db.get(RunRecord, first.run_id), db.get(ChannelDeliveryRecord, first.run_id)
        if state in ('pending', 'sending', 'unknown'):
            run.status, delivery.status = 'completed', state
        else:
            run.status, delivery.status = state, 'sent'
    monkeypatch.setattr(service, 'utc_now', lambda: yesterday + timedelta(days=1))
    assert receive(chat, '/help', 'help').status == 'command'
    assert current(chat) == old
    # 待交互的 Run 依旧由原会话承接；此处只验证选择策略，避免伪造输入回答流程。
    with factory() as db:
        binding = db.scalar(select(ChannelSessionBindingRecord))
        assert not service._daily_session_due(db, binding)
    with factory() as db, db.begin():
        db.get(RunRecord, first.run_id).status = 'completed'
        db.get(ChannelDeliveryRecord, first.run_id).status = 'sent'
    assert receive(chat, '新的问题', 'next').status == 'submitted'
    assert current(chat) != old


def test_retry_after_run_commit_and_manual_switch_reuses_original_run(chat):
    factory, _, _, channel = chat
    first = receive(chat, '原始问题', 'first')
    old = current(chat)
    receive(chat, '/new', 'new')
    new = current(chat)
    # 模拟 Run 已提交、Inbox 完成标记尚未写入时进程退出，再收到平台重试。
    with factory() as db, db.begin():
        inbox = db.get(ChannelMessageRecord, (channel, 'first'))
        inbox.processed, inbox.processing_until = False, None
    replay = receive(chat, '原始问题', 'first')
    assert replay.run_id == first.run_id
    assert current(chat) == new and new != old
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RunRecord)) == 1
        assert db.get(SessionRecord, old).title == '企业微信 · 原始问题'
        assert db.get(SessionRecord, new).title == '企业微信'


def test_new_session_and_mapping_roll_back_together(chat, monkeypatch):
    from nexus_platform.sessions import service as sessions
    factory, _, _, _ = chat
    receive(chat, '原始问题', 'first')
    old = current(chat)
    original = sessions.create_session_in_transaction

    def fail_after_create(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('injected failure')

    monkeypatch.setattr(sessions, 'create_session_in_transaction', fail_after_create)
    with pytest.raises(RuntimeError, match='injected failure'):
        receive(chat, '/new', 'new')
    assert current(chat) == old
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(SessionRecord)) == 1


def test_wecom_bot_manual_switch_only_changes_current_member_and_chat(env):
    from test_personal_im import bind
    factory, tid, agent, _ = env
    for actor in (MEMBER, OTHER):
        _grant_use(factory, tid, agent, actor)
    with factory() as db:
        channel = service.create_channel(db, OWNER, tid, agent, kind='wecom_bot',
                                         config={'bot_id': 'shared', 'secret': 'secret'})
    bind(factory, tid, channel, MEMBER, 'alice')
    bind(factory, tid, channel, OTHER, 'bob')

    def inbound(sender, conversation, text, mid):
        with factory() as db:
            return service.process_inbound(db, UUID(channel['id']), sender=sender,
                                            conversation=conversation, text=text, message_id=mid)

    first = inbound('alice', 'chat-a', '第一条问题', 'first')
    second = inbound('alice', 'chat-b', '另一个聊天', 'second')
    third = inbound('bob', 'chat-a', '另一位成员', 'third')
    assert inbound('alice', 'chat-a', '/new', 'new').status == 'session_reset'
    fourth = inbound('alice', 'chat-a', '新问题', 'fourth')
    with factory() as db:
        old, fresh = db.get(RunRecord, first.run_id), db.get(RunRecord, fourth.run_id)
        assert old.session_id != fresh.session_id
        bindings = list(db.scalars(select(ChannelSessionBindingRecord)))
        assert len(bindings) == 3
        assert {b.session_id for b in bindings} == {
            fresh.session_id, db.get(RunRecord, second.run_id).session_id,
            db.get(RunRecord, third.run_id).session_id,
        }
    _finish(factory, first.run_id, '旧问题回复')
    with factory() as db, db.begin():
        assert service.pending_replies(db, kinds=('wecom_bot',)) == []
        assert db.get(ChannelDeliveryRecord, first.run_id).status == 'failed'
