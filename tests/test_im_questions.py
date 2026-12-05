"""All text IM transports share durable ask_user delivery/consumption, never approval bypass."""
from uuid import UUID

import pytest
from sqlalchemy import select, func

from nexus_core.platform import new_id, utc_now
from nexus_platform.channels import service
from nexus_platform.channels.configuration import KINDS
from nexus_platform.channels.questions import prompt_text, question_code
from nexus_platform.persistence.models import (
    AgentChannelRecord, ChannelDeliveryRecord, ChannelMemberBindingRecord, ChannelMessageRecord,
    InputRequestRecord, MessageRecord, OutboxRecord, RunRecord, RunEventRecord,
)
from nexus_platform.runs.execution import respond_input
from test_im_session_switching import chat, receive
from test_channels import env, MEMBER
from test_platform import database


def pending(chat, text='请选择方式', candidates=None, *, run_id=None):
    factory, _, _, _ = chat
    if run_id is None:
        run_id = receive(chat, '开始处理', 'initial').run_id
    with factory() as db, db.begin():
        db.get(RunRecord, run_id).status = 'waiting_input'
        request = InputRequestRecord(id=new_id(), run_id=run_id, question=text,
            candidates=['方案 A','方案 B'] if candidates is None else candidates, created_at=utc_now())
        db.add(request)
        db.scalar(select(OutboxRecord).where(OutboxRecord.run_id == run_id)).completed_at = utc_now()
    return run_id, request.id


def notify(chat):
    factory, _, _, channel = chat
    with factory() as db, db.begin():
        replies = service.pending_replies(db, channel_id=channel, kinds=KINDS)
    for reply in replies:
        with factory() as db, db.begin():
            service.mark_delivery(db, reply.run_id, sent=True)
    return replies


def inbound(chat, text, mid, **kwargs):
    factory, _, _, channel = chat
    with factory() as db:
        return service.process_inbound(db,channel,sender=kwargs.pop('sender','li'),conversation=kwargs.pop('conversation','li'),
            text=text,message_id=mid,**kwargs)


@pytest.mark.parametrize('kind', KINDS)
def test_all_text_channels_deliver_numbered_question_and_resume_the_same_run(chat, kind):
    factory, _, _, channel = chat
    # Authenticated transport / shared-member mapping fixtures; no external SDK/network call.
    with factory() as db, db.begin():
        row = db.get(AgentChannelRecord, channel)
        row.kind = kind
        binding_user = db.scalar(select(service.UserIdentityRecord.user_id).where(
            service.UserIdentityRecord.provider == 'wecom', service.UserIdentityRecord.external_id == 'li'))
        db.add(ChannelMemberBindingRecord(channel_id=channel,user_id=binding_user,external_user_id='li',
            disabled=False,created_at=utc_now()))
    run_id, request_id = pending(chat)
    replies = notify(chat)
    assert len(replies) == 1 and replies[0].kind == kind
    assert '1. 方案 A' in replies[0].text and '2. 方案 B' in replies[0].text
    result = inbound(chat,'2','answer',reply_context='latest-context')
    assert result.status == 'input_received' and result.run_id == run_id
    assert result.reply == '已收到你的回答，正在继续处理…'
    assert inbound(chat,'2','answer').status == 'duplicate'
    with factory() as db:
        assert db.get(InputRequestRecord,request_id).response == '方案 B'
        assert db.get(RunRecord,run_id).status == 'queued'
        assert db.scalar(select(func.count()).select_from(RunRecord)) == 1
        assert db.scalar(select(OutboxRecord).where(OutboxRecord.run_id == run_id)).completed_at is None
        delivery = db.get(ChannelDeliveryRecord,run_id)
        assert service._open(channel,delivery.reply_context[7:]) == 'latest-context'
        assert db.scalar(select(func.count()).select_from(RunEventRecord).where(
            RunEventRecord.run_id == run_id,RunEventRecord.event_type == 'input.received')) == 1


def test_consecutive_questions_notify_again_without_observing_intermediate_status(chat):
    run_id, first = pending(chat)
    assert len(notify(chat)) == 1 and notify(chat) == []
    inbound(chat,'1','answer-one')
    _, second = pending(chat, '第二个问题',run_id=run_id)
    replies = notify(chat)
    assert len(replies) == 1 and '第二个问题' in replies[0].text
    assert replies[0].message_sequence == 2
    stale = inbound(chat,f'/answer {question_code(first)} 2','stale')
    assert stale.status == 'input_invalid'
    assert inbound(chat,'1','answer-one').status == 'duplicate'
    assert inbound(chat,f'/answer {question_code(second)} 2','answer-two').run_id == run_id


@pytest.mark.parametrize('text,expected', [('方案 B','方案 B'),('我的其他方案','我的其他方案'),('1','方案 A')])
def test_label_and_free_text_answers(chat,text,expected):
    run_id, request = pending(chat)
    notify(chat)
    assert inbound(chat,text,'answer').run_id == run_id
    with chat[0]() as db:
        assert db.get(InputRequestRecord,request).response == expected


def test_bad_number_waits_and_long_prompt_does_not_hide_or_misnumber_choices(chat):
    run_id, request = pending(chat)
    notify(chat)
    assert inbound(chat,'99','bad').status == 'input_invalid'
    with chat[0]() as db:
        assert db.get(InputRequestRecord,request).responded_at is None
        assert db.get(RunRecord,run_id).status == 'waiting_input'
    # A long new prompt is explicit workspace-only; never accept a number for hidden choices.
    inbound(chat,'1','good')
    _, long_id = pending(chat,'长问题'*1000,run_id=run_id)
    reply = notify(chat)[0]
    assert '工作台' in reply.text and len(reply.text.encode()) <= service.REPLY_LIMIT
    assert inbound(chat,'1','hidden-choice').status == 'input_invalid'
    with chat[0]() as db:
        assert db.get(InputRequestRecord,long_id).responded_at is None


def test_waiting_approval_and_other_senders_are_not_input_answers(chat):
    run_id, request = pending(chat)
    notify(chat)
    assert inbound(chat,'1','intruder',sender='outsider').status in ('refused','ignored')
    with chat[0]() as db, db.begin():
        db.get(RunRecord,run_id).status = 'waiting_approval'
    result = inbound(chat,'同意','approve')
    assert result.status == 'input_invalid' and '审批' in result.reply
    with chat[0]() as db:
        assert db.get(InputRequestRecord,request).responded_at is None
        assert db.get(RunRecord,run_id).status == 'waiting_approval'


def test_old_question_code_after_web_answer_or_session_switch_is_not_a_new_run(chat):
    factory, tenant, _, _ = chat
    run_id, request = pending(chat)
    notify(chat)
    with factory() as db:
        respond_input(db,MEMBER,tenant,run_id,request,'方案 A','web-answer')
    assert inbound(chat,f'/answer {question_code(request)} 2','late').status == 'input_invalid'
    receive(chat,'/new','reset')
    assert inbound(chat,f'/answer {question_code(request)} 2','after-reset').status == 'input_invalid'
    with factory() as db:
        assert db.get(InputRequestRecord,request).response == '方案 A'
        assert db.scalar(select(func.count()).select_from(RunRecord)) == 1


def test_failure_after_consumption_rolls_back_answer_inbox_and_queue(chat,monkeypatch):
    from nexus_platform.runs.inputs import RunInputService
    factory = chat[0]
    run_id, request = pending(chat)
    notify(chat)
    original = RunInputService.respond_in_work
    def fail(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('injected transaction failure')
    monkeypatch.setattr(RunInputService,'respond_in_work',staticmethod(fail))
    with pytest.raises(RuntimeError,match='injected'):
        inbound(chat,'1','retry')
    with factory() as db:
        assert db.get(InputRequestRecord,request).responded_at is None
        assert db.get(RunRecord,run_id).status == 'waiting_input'
        inbox = db.get(ChannelMessageRecord,(chat[3],'retry'))
        assert inbox is None or (not inbox.processed and inbox.processing_until is None)
        assert db.scalar(select(OutboxRecord).where(OutboxRecord.run_id == run_id)).completed_at is not None
    monkeypatch.setattr(RunInputService,'respond_in_work',staticmethod(original))
    assert inbound(chat,'1','retry').status == 'input_received'


def test_real_ask_user_worker_resumes_from_wechat_and_delivers_final_reply(database,deployment_config):
    from cryptography.fernet import Fernet
    from nexus_core.runtime import ModelChunk
    from nexus_platform.persistence.models import AgentVersionRecord, ChannelSessionBindingRecord
    from nexus_tools.builtins.ask_user import ask_user_tool
    from nexus_tools.registry import ToolRegistry
    from nexus_worker.__main__ import run_once
    from nexus_worker.channels import delivery_tick
    from test_native_runtime import stack, FakeModel, call
    deployment_config(f'[security]\ncredential_encryption_key = "{Fernet.generate_key().decode()}"\n')
    principal, tenant, session, run, _ = stack(database,['ask_user'])
    with database() as db:
        agent_id = db.get(AgentVersionRecord,session.agent_version_id).agent_id
    with database() as db:
        channel_id = UUID(service.create_channel(db,principal,tenant.id,agent_id,kind='wechat')['id'])
    with database() as db, db.begin():
        channel = db.get(AgentChannelRecord,channel_id)
        channel.status, channel.bound_external_id = 'active','me'
        db.add(ChannelSessionBindingRecord(id=new_id(),channel_id=channel_id,conversation='me',
            user_id=run.principal_id,session_id=session.id,created_at=utc_now()))
        db.add(ChannelDeliveryRecord(run_id=run.id,channel_id=channel_id,conversation='me',recipient='me',
            status='pending',attempts=0,created_at=utc_now(),updated_at=utc_now()))
    registry = ToolRegistry()
    registry.register(ask_user_tool())
    first = FakeModel([[call('ask_user','{"question":"选择市场","candidates":["A股","港股"]}')]])
    run_once(database,'worker',model_factory=lambda _:first,registry_factory=lambda _:registry)
    class ILink:
        def __init__(self): self.sent=[]
        async def send_text(self,to,text,context_token=''):
            self.sent.append((to,text,context_token))
    transport=ILink()
    assert delivery_tick(database,ilink=lambda _:transport)
    assert '2. 港股' in transport.sent[0][1]
    with database() as db:
        resumed=service.process_inbound(db,channel_id,sender='me',conversation='me',text='2',
            message_id='choice',reply_context='fresh-token')
    assert resumed.status == 'input_received' and resumed.run_id == run.id
    final=FakeModel([[ModelChunk('text',text='已选择港股')]])
    run_once(database,'worker',model_factory=lambda _:final,registry_factory=lambda _:registry)
    assert sum(message.role == 'user' and message.content == '港股' for message in final.requests[0].messages) == 1
    assert delivery_tick(database,ilink=lambda _:transport)
    assert transport.sent[-1] == ('me','已选择港股','fresh-token')
    with database() as db:
        assert db.get(RunRecord,run.id).status == 'completed'
        assert db.scalar(select(func.count()).select_from(RunRecord)) == 1


def test_undelivered_or_other_conversation_cannot_consume_current_question(chat):
    run_id, request = pending(chat)
    assert inbound(chat,'1','too-early').status == 'input_invalid'
    notify(chat)
    other = inbound(chat,f'/answer {question_code(request)} 1','other-chat',conversation='other')
    assert other.status == 'input_invalid'
    with chat[0]() as db:
        assert db.get(InputRequestRecord,request).responded_at is None
        assert db.get(RunRecord,run_id).status == 'waiting_input'
    assert inbound(chat,'1','valid').status == 'input_received'


def test_open_question_accepts_numeric_free_text_and_revocation_blocks_input(chat):
    run_id, request = pending(chat, '请输入数量', candidates=[])
    assert '直接回复你的答案' in notify(chat)[0].text
    assert inbound(chat,'100','quantity').status == 'input_received'
    with chat[0]() as db:
        assert db.get(InputRequestRecord,request).response == '100'
    _, second = pending(chat,run_id=run_id)
    notify(chat)
    with chat[0]() as db, db.begin():
        db.get(AgentChannelRecord,chat[3]).status = 'disabled'
    assert inbound(chat,'1','revoked').status == 'ignored'
    with chat[0]() as db:
        assert db.get(InputRequestRecord,second).responded_at is None


def test_web_answer_starts_a_new_remote_stream_segment(chat):
    factory, tenant, _, _ = chat
    run_id, request = pending(chat)
    first = notify(chat)[0]
    assert first.stream_key == str(run_id)
    with factory() as db, db.begin():
        db.get(ChannelDeliveryRecord,run_id).remote_message_id = 'finished-question-card'
    with factory() as db:
        respond_input(db,MEMBER,tenant,run_id,request,'方案 B','web-answer')
    with factory() as db, db.begin():
        db.get(RunRecord,run_id).status = 'completed'
    final = notify(chat)[0]
    assert final.remote_message_id is None and final.stream_key != first.stream_key


def test_streaming_sender_finalizes_questions_and_uses_a_new_card_after_answer(chat,monkeypatch):
    from nexus_worker.channels import _send
    from nexus_connectors.common.extended import Bot
    factory, _, _, channel = chat
    run_id, _ = pending(chat)
    with factory() as db, db.begin():
        row = db.get(AgentChannelRecord,channel)
        row.kind = 'dingtalk'
        member = db.scalar(select(service.UserIdentityRecord.user_id).where(
            service.UserIdentityRecord.provider == 'wecom',service.UserIdentityRecord.external_id == 'li'))
        db.add(ChannelMemberBindingRecord(channel_id=channel,user_id=member,external_user_id='li',disabled=False,created_at=utc_now()))
        service.store_config(row,{'app_id':'a','app_secret':'s','card_template_id':'t'})
        db.get(ChannelDeliveryRecord,run_id).remote_message_id = 'question-card'
    with factory() as db, db.begin():
        reply = service.pending_replies(db,channel_id=channel,kinds=KINDS)[0]
    sent=[]
    async def update(self, recipient, text, context, **kwargs):
        sent.append(kwargs)
        return 'question-card'
    monkeypatch.setattr(Bot,'send_update',update)
    assert _send(factory,reply) == 'question-card'
    assert sent[0]['finish'] is True
    with factory() as db, db.begin():
        service.mark_delivery(db,run_id,sent=True)
    assert inbound(chat,'2','next').status == 'input_received'
    with factory() as db:
        assert db.get(ChannelDeliveryRecord,run_id).remote_message_id is None
