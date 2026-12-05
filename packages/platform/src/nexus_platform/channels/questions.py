"""Durable text fallback for ask_user across all authenticated IM transports.

Number/label matching follows Hermes clarify_gateway; Native input ownership and exactly-once
resume remain in RunInputService. No channel text here can grant an execution approval.
"""
from __future__ import annotations

import re
from uuid import UUID
from sqlalchemy import String, cast, exists, func, select
from sqlalchemy.orm import Session
from nexus_core.platform import utc_now
from nexus_platform.persistence.models import (
    InputRequestRecord, RunEventRecord, RunRecord, ChannelDeliveryRecord,
)

PROMPT_EVENT = 'channel.input_prompted'


def question_code(request_id: UUID) -> str:
    """Use random UUID bits, not the shared time prefix of UUIDv7 question ids."""
    return request_id.hex[-8:]


def prompt_text(request: InputRequestRecord, session_id: UUID, workspace_url: str = '', *, limit: int = 1800) -> tuple[str, bool]:
    """Render complete numbered choices or an explicit workspace fallback, never partial choices."""
    code = question_code(request.id)
    lines = ['需要你补充：', request.question]
    if request.candidates:
        lines.extend(f'{index}. {choice}' for index, choice in enumerate(request.candidates, 1))
        lines.append('回复选项编号、选项文字，或直接输入其他答案。')
    else:
        lines.append('请直接回复你的答案。')
    lines.append(f'问题码：{code}；也可回复 /answer {code} 答案。')
    text = '\n'.join(lines)
    if len(text.encode()) <= limit:
        return text, True
    link = f'{workspace_url.rstrip("/")}/platform/chat/{session_id}' if workspace_url else '请在 Web 工作台打开当前会话。'
    return f'当前问题或选项较长，无法在此完整展示，请到工作台回答。\n{link}', False


def parse_answer(text: str, request: InputRequestRecord) -> tuple[str | None, str | None]:
    """Normalize one choice or free text. Invalid/stale selection keeps the durable input armed."""
    text = text.strip()
    if text.casefold().startswith('/answer'):
        parts = text.split(maxsplit=2)
        if len(parts) != 3 or parts[0].casefold() != '/answer' or parts[1].casefold() != question_code(request.id):
            return None, '问题码已失效或格式不正确，请回答当前问题。'
        text = parts[2].strip()
    if not text:
        return None, '答案不能为空，请重新回复。'
    choices = request.candidates or []
    if choices:
        if re.fullmatch(r'[+-]?\d+', text):
            if len(text) < 5 and 1 <= int(text) <= len(choices):
                return choices[int(text) - 1], None
            if text not in choices:
                return None, f'选项编号无效，请回复 1 到 {len(choices)}，或输入其他答案。'
        matches = [value for value in choices if value.casefold() == text.casefold()]
        if matches:
            return matches[0], None
    return text, None


def _id_equal(expression, column):
    # SQLite UUID storage is hex; PostgreSQL casts UUIDs with dashes. Compare canonical hex on both.
    return func.replace(expression.as_string(), '-', '') == func.replace(cast(column, String), '-', '')


def unnotified_input():
    """Correlated predicate for a new question even when the Run returns to waiting_input twice."""
    prompted = exists(select(RunEventRecord.id).where(
        RunEventRecord.run_id == InputRequestRecord.run_id, RunEventRecord.event_type == PROMPT_EVENT,
        _id_equal(RunEventRecord.payload['input_request_id'], InputRequestRecord.id),
        _id_equal(RunEventRecord.payload['channel_id'], ChannelDeliveryRecord.channel_id),
    ).correlate(InputRequestRecord, ChannelDeliveryRecord))
    return exists(select(InputRequestRecord.id).where(
        InputRequestRecord.run_id == RunRecord.id, InputRequestRecord.responded_at.is_(None), ~prompted,
    ).correlate(RunRecord, ChannelDeliveryRecord))


def current_request(db: Session, run_id: UUID) -> InputRequestRecord | None:
    rows = db.scalars(select(InputRequestRecord).where(InputRequestRecord.run_id == run_id,
        InputRequestRecord.responded_at.is_(None)).order_by(InputRequestRecord.created_at).limit(2)).all()
    return rows[0] if len(rows) == 1 else None


def record_prompt(db: Session, run, channel_id: UUID, *, answerable: bool) -> None:
    """Write a durable question binding in the same transaction as claiming its outbound delivery."""
    from nexus_platform.runs.events import append_event
    request = current_request(db, run.id)
    if request is None:
        return
    previous = db.scalar(select(RunEventRecord.id).where(RunEventRecord.run_id == run.id,
        RunEventRecord.event_type == PROMPT_EVENT,
        RunEventRecord.payload['input_request_id'].as_string() == str(request.id),
        RunEventRecord.payload['channel_id'].as_string() == str(channel_id)).limit(1))
    if previous is None:
        append_event(db, run.id, PROMPT_EVENT, {'input_request_id': str(request.id),
            'channel_id': str(channel_id), 'text_answerable': answerable})


def answer_pending(db: Session, *, channel, binding, user_id: UUID, sender: str, principal, text: str,
                   key: str, reply_context: str | None) -> tuple[UUID | None, str | None] | None:
    """Consume only this member/conversation's delivered question, under the caller's channel lock.

    None means ordinary conversation; otherwise return the original Run or a retry/workspace hint.
    All updates use the same active transaction, including the original Run lock and execute Outbox.
    """
    if binding is None:
        return None
    run = db.scalar(select(RunRecord).where(RunRecord.session_id == binding.session_id,
        RunRecord.tenant_id == channel.tenant_id, RunRecord.principal_id == user_id,
        RunRecord.status.in_(('waiting_input', 'waiting_approval'))).with_for_update())
    if run is None:
        return None
    if run.cancel_requested_at:
        return None, '当前任务已在取消，请勿继续回答旧问题。'
    if run.status == 'waiting_approval':
        return None, '当前任务需要执行审批，请到 Web 工作台确认；这里的文字回复不能代替审批。'
    delivery = db.get(ChannelDeliveryRecord, run.id)
    request = current_request(db, run.id)
    if (delivery is None or delivery.channel_id != channel.id or delivery.recipient != sender
            or delivery.conversation != binding.conversation or request is None):
        return None, '当前任务正在等待输入，请到 Web 工作台处理该问题。'
    notice = db.scalar(select(RunEventRecord).where(RunEventRecord.run_id == run.id,
        RunEventRecord.event_type == PROMPT_EVENT,
        RunEventRecord.payload['input_request_id'].as_string() == str(request.id),
        RunEventRecord.payload['channel_id'].as_string() == str(channel.id)).order_by(RunEventRecord.sequence.desc()).limit(1))
    if delivery.status not in ('sent', 'sending', 'unknown') or notice is None:
        return None, '正在发送当前问题，请看到问题后再回复答案。'
    if not notice.payload.get('text_answerable'):
        return None, '当前问题较长，请在 Web 工作台查看完整问题并回答。'
    answer, error = parse_answer(text, request)
    if error:
        return None, error
    from nexus_platform.runs.inputs import RunInputService
    from nexus_platform.runs.input_repository import SqlAlchemyRunInputWork
    RunInputService.respond_in_work(SqlAlchemyRunInputWork(db), principal, channel.tenant_id,
        run.id, request.id, answer, key)
    # Refresh only the bound conversation's transport context; never change recipient or identity.
    if reply_context is not None:
        from nexus_platform.wecom.service import _seal
        delivery.reply_context = 'sealed:' + _seal(channel.id, reply_context)
    delivery.status, delivery.lease_until, delivery.updated_at = 'pending', None, utc_now()
    delivery.remote_message_id = None
    return run.id, None
