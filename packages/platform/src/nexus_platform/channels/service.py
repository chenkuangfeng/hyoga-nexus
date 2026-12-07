"""IM 渠道、个人身份认领与统一会话投递（企业 SaaS E4）。

个人渠道由拥有智能体使用权的用户创建并独立认领；企微自建应用保留企业入口。
入站 Inbox 加密持久化后，经本人权限提交现有 Session/Run；回复账本只服务 IM Run。
连接/投递租约、认领期限和企业策略均以数据库为准，不在适配器内复制授权规则。
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta
from zoneinfo import ZoneInfo
import json
import secrets
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select, update, or_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_core.platform import Principal, new_id, utc_now
from nexus_platform.agents.access import ENTERPRISE, PERSONAL, can_maintain_agent, can_use_agent
from nexus_platform.auth.sessions import aware
from nexus_platform.authz.audit import audit
from nexus_platform.authz.permissions import effective_permissions
from nexus_platform.errors import Conflict, Forbidden, InvalidConfiguration, NotFound
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.orgs.access import membership_is_active
from nexus_platform.persistence.models import (AgentChannelRecord, AgentRecord, ChannelDeliveryRecord,
                                               ChannelMessageRecord, ChannelMemberBindingRecord, ChannelSessionBindingRecord, MembershipRecord,
                                               MessageRecord, RunRecord, SessionRecord, UserIdentityRecord, WeComAppRecord,
                                               WeComCorpRecord)
from nexus_platform.tenants.policies import get_policy
from nexus_platform.wecom.service import _open, _seal

from .configuration import KINDS, MODES, THREADS, normalize, public_config, identity
#: 保留旧接口字段：协议已实现的平台可配置，真实账号验收另见模块文档。
UNVERIFIED = frozenset()
STOPPED = frozenset({'completed', 'failed', 'cancelled', 'interrupted', 'waiting_input', 'waiting_approval'})
STREAM_EDIT_KINDS = frozenset({'wecom_bot', 'feishu', 'lark', 'slack', 'telegram', 'mattermost'})
TYPING_KINDS = frozenset({'wechat', 'telegram', 'mattermost'})
THINKING_TEXT = '正在思考…'
REPLY_LIMIT = 1800
NO_ACCESS = '你没有使用这个智能体的权限，请联系企业管理员。'
NOT_MEMBER = '你还不是这个企业的成员，或者账号尚未开通。'


def channel_view(row: AgentChannelRecord) -> dict[str, Any]:
    return {'id': str(row.id), 'agent_id': str(row.agent_id), 'kind': row.kind, 'name': row.name,
            'mode': row.mode, 'output_mode': row.output_mode, 'session_mode': row.session_mode, 'locale': row.locale,
            'knowledge_base_id': str(row.knowledge_base_id) if row.knowledge_base_id else None,
            'config': public_config(channel_config(row)),
            'status': row.status, 'owner_user_id': str(row.owner_user_id),
            'wecom_app_id': str(row.wecom_app_id) if row.wecom_app_id else None,
            'personal_binding': row.personal_binding, 'bound': bool(row.bound_external_id), 'review_note': row.review_note,
            'created_at': row.created_at.isoformat(), 'updated_at': row.updated_at.isoformat()}


def _agent(db: Session, tenant_id: UUID, agent_id: UUID) -> AgentRecord:
    agent = db.get(AgentRecord, agent_id)
    if agent is None or agent.tenant_id != tenant_id or agent.status == 'archived':
        raise NotFound('Agent not found')
    return agent


def _actor(db: Session, principal: Principal, tenant_id: UUID):
    user = resolve_user(db, principal)
    require_tenant(db, tenant_id)
    require_membership(db, tenant_id, user.id)
    return user


def _manages_channels(db: Session, tenant_id: UUID, user_id: UUID) -> bool:
    return effective_permissions(db, tenant_id, user_id).allows_api('enterprise_agents:manage')


# ---------------------------------------------------------------------------------------------- management

def create_channel(db: Session, principal: Principal, tenant_id: UUID, agent_id: UUID, *, kind: str,
                   name: str = '', wecom_app_id: UUID | None = None, config: dict[str, Any] | None = None,
                   personal_binding: bool = False, mode: str | None = None, output_mode: str = 'full',
                   session_mode: str = 'user', locale: str = '', knowledge_base_id: UUID | None = None
                   ) -> dict[str, Any]:
    """创建个人或企微共享渠道；校验成员、智能体使用/维护权与企业策略，不回显凭据。"""
    if kind not in KINDS:
        raise InvalidConfiguration('Unknown channel kind')
    if kind in UNVERIFIED:
        raise InvalidConfiguration('channel_kind_unverified: this channel kind is not available yet')
    with db.begin():
        user = _actor(db, principal, tenant_id)
        agent = _agent(db, tenant_id, agent_id)
        policy = get_policy(db, tenant_id)
        if personal_binding:
            if wecom_app_id or not can_use_agent(db, tenant_id, user.id, agent):
                raise Forbidden('You cannot bind this agent')
            if not policy.personal_external_channels:
                raise Forbidden('Your enterprise does not allow personal external channels')
            if kind in ('wecom_bot', 'wecom_app') and policy.personal_wecom_channels == 'disabled':
                raise Forbidden('Your enterprise does not allow WeCom bots')
            status = 'binding'
        else:
            if not can_maintain_agent(db, tenant_id, user.id, agent):
                raise Forbidden("Only the agent's maintainers can add channels")
            if kind != 'wecom_app':
                # Legacy personal-agent callers retain the same ownership, now through explicit binding.
                if agent.ownership == ENTERPRISE and kind != 'wecom_app':
                    status = 'binding' if kind == 'wechat' else 'active'
                elif agent.ownership == PERSONAL and kind in ('wechat', 'qq'):
                    if not policy.personal_external_channels:
                        raise Forbidden('Your enterprise does not allow personal external channels')
                    personal_binding, status = True, 'binding'
                else:
                    raise InvalidConfiguration('Use personal binding for this channel')
            elif agent.ownership != ENTERPRISE:
                raise InvalidConfiguration('WeCom app channels are for enterprise agents only')
            else:
                status = 'active'
        from .configuration import PERSONAL_CHANNEL_KINDS, ENTERPRISE_CHANNEL_KINDS
        allowed = PERSONAL_CHANNEL_KINDS if personal_binding else ENTERPRISE_CHANNEL_KINDS
        if kind not in allowed:
            raise InvalidConfiguration('Channel kind is not available for this ownership')
        mode, config = normalize(kind, mode, config) if kind != 'wecom_app' or not wecom_app_id else ('webhook', {})
        _validate_options(db, tenant_id, user.id, kind, output_mode, session_mode, locale, knowledge_base_id)
        if kind == 'wecom_app' and wecom_app_id:
            app = db.get(WeComAppRecord, wecom_app_id) if wecom_app_id else None
            if app is None or app.tenant_id != tenant_id or app.purpose != 'agent' or app.nexus_agent_id != agent.id:
                raise InvalidConfiguration('Choose the WeCom app registered for this agent')
            if db.scalar(select(AgentChannelRecord.id).where(AgentChannelRecord.wecom_app_id == app.id)):
                raise Conflict('This WeCom app already has a channel')
        connection_key = None
        if config and kind != 'wechat' and not wecom_app_id:
            connection_key = hashlib.sha256(identity(kind, config).encode()).hexdigest()
            if db.scalar(select(AgentChannelRecord.id).where(AgentChannelRecord.kind == kind,
                                                            AgentChannelRecord.connection_key == connection_key)):
                raise Conflict('This bot already has a connection; remove it before binding another agent')
        now, channel_id = utc_now(), new_id()
        row = AgentChannelRecord(id=channel_id, tenant_id=tenant_id, agent_id=agent.id, kind=kind,
                                 name=(name or kind)[:80], owner_user_id=user.id, wecom_app_id=wecom_app_id,
                                 personal_binding=personal_binding, connection_key=connection_key if not personal_binding else None,
                                 mode=mode, output_mode=output_mode, session_mode=session_mode, locale=locale,
                                 knowledge_base_id=knowledge_base_id,
                                 config_ciphertext=_seal(channel_id, json.dumps(config)) if config else None,
                                 status=status, created_at=now, updated_at=now)
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            raise Conflict('This bot already has a connection') from None
        audit(db, tenant_id, user.id, 'channel.created', 'agent_channel', str(row.id),
              {'kind': kind, 'agent_id': str(agent.id), 'status': status})
        return channel_view(row)


def list_agent_channels(db: Session, principal: Principal, tenant_id: UUID, agent_id: UUID) -> list[dict]:
    with db.begin():
        user = _actor(db, principal, tenant_id)
        agent = _agent(db, tenant_id, agent_id)
        if not can_use_agent(db, tenant_id, user.id, agent):
            raise Forbidden('You cannot use this agent')
        rows = db.scalars(select(AgentChannelRecord).where(
            AgentChannelRecord.agent_id == agent.id,
            (AgentChannelRecord.owner_user_id == user.id) |
            (AgentChannelRecord.personal_binding == False))
            .order_by(AgentChannelRecord.created_at)).all()
        views = []
        for row in rows:
            view = channel_view(row)
            member = db.get(ChannelMemberBindingRecord, (row.id, user.id)) if not row.personal_binding else None
            view['member_bound'] = bool(member and member.external_user_id and not member.disabled)
            view['can_manage'] = row.owner_user_id == user.id or can_maintain_agent(db, tenant_id, user.id, agent)
            views.append(view)
        return views


def list_enterprise_channels(db: Session, principal: Principal, tenant_id: UUID, status: str | None = None
                             ) -> list[dict]:
    """The admin console's channel overview and review queue (``enterprise_agents:manage``)."""
    with db.begin():
        user = _actor(db, principal, tenant_id)
        if not _manages_channels(db, tenant_id, user.id):
            raise Forbidden('Your tenant role does not allow this action')
        query = select(AgentChannelRecord).where(AgentChannelRecord.tenant_id == tenant_id)
        if status:
            query = query.where(AgentChannelRecord.status == status)
        return [channel_view(row) for row in db.scalars(query.order_by(AgentChannelRecord.created_at)).all()]


def _channel(db: Session, tenant_id: UUID, channel_id: UUID) -> AgentChannelRecord:
    row = db.get(AgentChannelRecord, channel_id)
    if row is None or row.tenant_id != tenant_id:
        raise NotFound('Channel not found')
    return row


def review_channel(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID, *, approve: bool,
                   note: str = '') -> dict[str, Any]:
    with db.begin():
        user = _actor(db, principal, tenant_id)
        if not _manages_channels(db, tenant_id, user.id):
            raise Forbidden('Your tenant role does not allow this action')
        row = _channel(db, tenant_id, channel_id)
        if row.status != 'pending_review':
            raise Conflict('The channel is not waiting for review')
        if not approve and not note.strip():
            raise InvalidConfiguration('A reason is required to reject')
        if approve and row.personal_binding and not row.bound_external_id:
            raise Conflict('Bind the channel before review')
        row.status = 'active' if approve else 'rejected'
        row.review_note, row.reviewed_by, row.reviewed_at, row.updated_at = (note.strip()[:500] or None, user.id,
                                                                            utc_now(), utc_now())
        audit(db, tenant_id, user.id, 'channel.approved' if approve else 'channel.rejected', 'agent_channel',
              str(row.id), {'note': row.review_note})
        return channel_view(row)


def disable_channel(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID, *, delete: bool = False
                    ) -> None:
    """Stop (or delete) a channel: its maintainers, or enterprise agent managers for any channel."""
    with db.begin():
        user = _actor(db, principal, tenant_id)
        row = _channel(db, tenant_id, channel_id)
        agent = db.get(AgentRecord, row.agent_id)
        if not (row.owner_user_id == user.id or _manages_channels(db, tenant_id, user.id)
                or (not row.personal_binding and can_maintain_agent(db, tenant_id, user.id, agent))):
            raise Forbidden('You cannot change this channel')
        if delete:
            db.delete(row)
        else:
            row.status, row.lease_owner, row.lease_until, row.updated_at = 'disabled', None, None, utc_now()
        audit(db, tenant_id, user.id, 'channel.deleted' if delete else 'channel.disabled', 'agent_channel',
              str(channel_id), {})


def enforce_policy(db: Session, tenant_id: UUID) -> int:
    """After the policy tightens, stop the personal channels it no longer allows; returns how many."""
    policy = get_policy(db, tenant_id)
    stopped = 0
    rows = db.scalars(select(AgentChannelRecord, AgentRecord)
                      .join(AgentRecord, AgentRecord.id == AgentChannelRecord.agent_id)
                      .where(AgentChannelRecord.tenant_id == tenant_id,
                             AgentChannelRecord.status.in_(('active', 'pending_review', 'binding')),
                             ((AgentRecord.ownership == PERSONAL) | (AgentChannelRecord.personal_binding == True)))).all()
    for row in rows:
        refused = ((row.personal_binding and not policy.personal_external_channels) or (row.kind == 'wecom_bot' and policy.personal_wecom_channels == 'disabled')
                   or (row.kind in ('wechat', 'qq', 'dingtalk', 'feishu') and not policy.personal_external_channels))
        if refused:
            row.status, row.lease_owner, row.lease_until, row.updated_at = 'disabled', None, None, utc_now()
            stopped += 1
    return stopped


def usable(db: Session, row: AgentChannelRecord) -> bool:
    """Whether a channel may serve messages right now (state, agent, owner, policy)."""
    if row.status != 'active' and not (row.personal_binding and row.status == 'binding' and row.kind != 'wechat'):
        return False
    agent = db.get(AgentRecord, row.agent_id)
    if agent is None or agent.status == 'archived' or agent.published_version_id is None:
        return False
    if not membership_is_active(db, db.get(MembershipRecord, (row.tenant_id, row.owner_user_id))):
        return False
    if agent.ownership == PERSONAL or row.personal_binding:
        if not can_use_agent(db, row.tenant_id, row.owner_user_id, agent):
            return False
        policy = get_policy(db, row.tenant_id)
        if row.personal_binding and not policy.personal_external_channels:
            return False
        if row.kind in ('wecom_bot', 'wecom_app') and policy.personal_wecom_channels == 'disabled':
            return False
        if row.kind in ('wechat', 'qq', 'dingtalk', 'feishu') and not policy.personal_external_channels:
            return False
    return True


# ---------------------------------------------------------------------------------------------- binding (WeChat)

def channel_config(row: AgentChannelRecord) -> dict[str, Any]:
    return json.loads(_open(row.id, row.config_ciphertext)) if row.config_ciphertext else {}


def store_config(row: AgentChannelRecord, config: dict[str, Any]) -> None:
    row.config_ciphertext = _seal(row.id, json.dumps(config))


def complete_binding(db: Session, tenant_id: UUID, channel_id: UUID, *, external_user: str,
                     credentials: dict[str, Any]) -> dict[str, Any]:
    """The owner confirmed the QR code: keep the credentials and the owner's platform id, then activate."""
    row = _channel(db, tenant_id, channel_id)
    if row.status != 'binding':
        raise Conflict('The channel is not waiting for binding')
    if not external_user or len(external_user) > 128:
        raise InvalidConfiguration('Invalid external user identifier')
    bot_id = credentials.get('bot_id')
    if bot_id:
        key = hashlib.sha256(str(bot_id).encode()).hexdigest()
        if db.scalar(select(AgentChannelRecord.id).where(AgentChannelRecord.kind == row.kind,
                AgentChannelRecord.connection_key == key, AgentChannelRecord.id != row.id)):
            raise Conflict('This bot already has a connection')
        row.connection_key = key
    store_config(row, credentials)
    row.bound_external_id, row.status, row.cursor, row.updated_at = external_user[:128], 'active', None, utc_now()
    audit(db, tenant_id, row.owner_user_id, 'channel.bound', 'agent_channel', str(row.id), {'kind': row.kind})
    return channel_view(row)


def new_claim_code(row: AgentChannelRecord | ChannelMemberBindingRecord) -> str:
    """生成一次性高熵认领码，仅保存摘要，十分钟有效。"""
    code = secrets.token_urlsafe(18)
    row.claim_expires_at = utc_now() + timedelta(minutes=10)
    row.claim_attempts = 0
    row.claim_code_hash = hashlib.sha256(code.encode()).hexdigest()
    return code


# ---------------------------------------------------------------------------------------------- inbound

@dataclass(frozen=True)
class Inbound:
    """``reply`` is an immediate answer (refusals); ``run_id`` is set when a Run was submitted."""
    status: str
    reply: str | None = None
    run_id: UUID | None = None


def _principal_for(db: Session, user_id: UUID, prefer_provider: str | None = None) -> Principal:
    identities = db.scalars(select(UserIdentityRecord).where(UserIdentityRecord.user_id == user_id)
                            .order_by(UserIdentityRecord.created_at)).all()
    chosen = next((row for row in identities if row.provider == prefer_provider), identities[0] if identities else None)
    if chosen is None:
        raise Forbidden(NOT_MEMBER)
    return Principal(id=chosen.external_id, issuer=chosen.provider, scope=chosen.scope)


def _member_for(db: Session, row: AgentChannelRecord, sender: str, text: str) -> tuple[UUID | None, str | None]:
    """个人连接校验绑定者，共享机器人映射认领成员，企微应用映射企业身份。"""
    if not row.personal_binding:
        digest = hashlib.sha256(text.strip().encode()).hexdigest()
        claim = db.scalar(select(ChannelMemberBindingRecord).where(ChannelMemberBindingRecord.channel_id == row.id,
            ChannelMemberBindingRecord.claim_code_hash == digest).with_for_update())
        if claim and claim.claim_expires_at and aware(claim.claim_expires_at) > utc_now():
            previous = _enterprise_member(db, row, sender)
            if previous and previous != claim.user_id:
                return None, '该账号已绑定其他成员，请先解绑或联系管理员。'
            if (not membership_is_active(db, db.get(MembershipRecord, (row.tenant_id, claim.user_id)))
                    or not can_use_agent(db, row.tenant_id, claim.user_id, db.get(AgentRecord, row.agent_id))):
                return None, NO_ACCESS
            claim.external_user_id, claim.claim_code_hash, claim.claim_expires_at, claim.disabled = sender, None, None, False
            return None, '绑定成功，现在可以和智能体对话了。'
        user_id = _enterprise_member(db, row, sender)
        return (user_id, None) if user_id else (None, NOT_MEMBER)
    if row.bound_external_id is None and row.claim_code_hash:
        if not row.claim_expires_at or aware(row.claim_expires_at) <= utc_now() or row.claim_attempts >= 10:
            return None, None
        row.claim_attempts += 1
        if hmac.compare_digest(hashlib.sha256(text.strip().encode()).hexdigest(), row.claim_code_hash):
            config = channel_config(row)
            key = hashlib.sha256((config.get('app_id') or config.get('bot_id') or '').encode()).hexdigest()
            if db.scalar(select(AgentChannelRecord.id).where(AgentChannelRecord.kind == row.kind,
                    AgentChannelRecord.connection_key == key, AgentChannelRecord.id != row.id)):
                row.status, row.claim_code_hash = 'disabled', None
                return None, '该机器人已有绑定，请在工作台管理现有连接。'
            # Only a message received over the authenticated platform transport may reserve
            # the bot account. Unverified credentials must not squat another tenant's bot id.
            row.connection_key = key
            row.bound_external_id, row.claim_code_hash, row.claim_expires_at = sender, None, None
            policy = get_policy(db, row.tenant_id)
            row.status = ('pending_review' if row.kind == 'wecom_bot' and
                          policy.personal_wecom_channels == 'review' else 'active')
            return None, '绑定成功。待审核的连接请在工作台查看审核结果。'
        return None, None
    if sender != row.bound_external_id:
        return None, None  # someone else wrote to the owner's bot: ignore silently
    return row.owner_user_id, None


# 命令只匹配完整消息，不把自然语言中提到“新建会话”的问题误当作操作。
NEW_SESSION_COMMANDS = frozenset({'/new', '/clear', '新建会话'})
CHANNEL_NAMES = {
    'wechat': '微信', 'wecom_app': '企业微信', 'wecom_bot': '企业微信', 'dingtalk': '钉钉',
    'feishu': '飞书', 'qq': 'QQ', 'lark': 'Lark', 'slack': 'Slack', 'telegram': 'Telegram',
    'mattermost': 'Mattermost', 'yunzhijia': '云之家',
}
SESSION_DAY_ZONE = ZoneInfo('Asia/Shanghai')
SESSION_HELP = ('发送 /new、/clear 或“新建会话”可新建并切换会话，历史记录保留。'
                '每天北京时间跨日后，下一条消息自动进入新会话；'
                '有任务未完成或回复未送达时延后。收到问题时可回复选项编号、选项文字或其他答案；'
                '也可使用 /answer 问题码 答案。执行审批仍请到工作台处理。发送 /help 查看此说明。')


def _daily_session_due(db: Session, binding: ChannelSessionBindingRecord) -> bool:
    """跨日且旧任务、回投均已结束时切换；等待输入/审批也属于未完成。"""
    if aware(binding.created_at).astimezone(SESSION_DAY_ZONE).date() >= utc_now().astimezone(SESSION_DAY_ZONE).date():
        return False
    unfinished = db.scalar(select(RunRecord.id).where(
        RunRecord.session_id == binding.session_id,
        RunRecord.status.not_in(('completed', 'failed', 'cancelled', 'interrupted'))).limit(1))
    pending = db.scalar(select(ChannelDeliveryRecord.run_id).join(
        RunRecord, RunRecord.id == ChannelDeliveryRecord.run_id).where(
        RunRecord.session_id == binding.session_id,
        ChannelDeliveryRecord.status.in_(('pending', 'sending', 'unknown'))).limit(1))
    return unfinished is None and pending is None


def _session_title(channel_name: str, message: str) -> str:
    """用首条普通消息生成单行标题，摘要最多 40 字符。"""
    excerpt = ' '.join(message.split())
    if len(excerpt) > 40:
        excerpt = excerpt[:39].rstrip() + '…'
    return f'{channel_name} · {excerpt}'


def process_inbound(db: Session, channel_id: UUID, *, sender: str, conversation: str, text: str,
                    message_id: str, reply_context: str | None = None, config_version: int | None = None) -> Inbound:
    """处理已验证的文字入站，按本人授权执行命令或提交统一会话 Run。

    平台消息 ID 去重；手动指令和每日切换只替换当前成员/聊天映射，保留历史。
    Session 与映射同事务写入，模型 Run 仍通过既有提交服务完成权限及幂等校验。
    返回 Inbound 状态、立即回复或 Run ID；数据库/授权异常交给调用方重试策略。
    """
    from nexus_platform.runs.compatibility import create_run
    from nexus_platform.sessions.service import create_session_in_transaction
    text = (text or '').strip()
    if len(text) > 32000:
        return Inbound('ignored')
    with db.begin():
        row = db.scalar(select(AgentChannelRecord).where(AgentChannelRecord.id == channel_id).with_for_update())
        if row is None:
            return Inbound('unknown_channel')
        if config_version is not None and row.config_version != config_version:
            return Inbound('ignored')
        if not sender or len(sender) > 128 or not message_id or len(message_id) > 128 or len(conversation) > 255:
            return Inbound('ignored')
        inbox = db.get(ChannelMessageRecord, (channel_id, message_id))
        if inbox and (inbox.processed or (inbox.processing_until and aware(inbox.processing_until) > utc_now())):
            return Inbound('duplicate')
        if inbox is not None and inbox.payload_ciphertext:
            payload = json.loads(_open(channel_id, inbox.payload_ciphertext))
            sender, conversation, text, reply_context = (payload['sender'], payload['conversation'],
                                                       payload['text'], payload.get('reply_context'))
        if inbox is None:
            payload = dict(sender=sender, conversation=conversation, text=text, message_id=message_id,
                           reply_context=reply_context)
            try:
                with db.begin_nested():
                    inbox = ChannelMessageRecord(channel_id=row.id, message_id=message_id, received_at=utc_now(),
                        processed=False, payload_ciphertext=_seal(row.id, json.dumps(payload)))
                    db.add(inbox)
            except IntegrityError:
                return Inbound('duplicate')
        claimed = db.execute(update(ChannelMessageRecord).where(
            ChannelMessageRecord.channel_id == channel_id, ChannelMessageRecord.message_id == message_id,
            ChannelMessageRecord.processed == False,
            or_(ChannelMessageRecord.processing_until.is_(None), ChannelMessageRecord.processing_until <= utc_now()))
            .values(processing_until=utc_now() + timedelta(seconds=90)).execution_options(synchronize_session=False))
        if claimed.rowcount != 1:
            return Inbound('duplicate')
        if not usable(db, row) or not text:
            inbox.processed, inbox.payload_ciphertext = True, None
            return Inbound('ignored')
        user_id, reply = _member_for(db, row, sender, text)
        if user_id is None:
            inbox.processed, inbox.payload_ciphertext = True, None
            return Inbound('refused' if reply else 'ignored', reply=reply)
        if row.session_mode == 'thread' and reply_context and reply_context.startswith('{'):
            try:
                thread = json.loads(reply_context).get('thread')
                if thread:
                    conversation = 'thread:' + hashlib.sha256((conversation + ':' + str(thread)).encode()).hexdigest()
            except (ValueError, TypeError):
                pass
        agent = db.get(AgentRecord, row.agent_id)
        if not membership_is_active(db, db.get(MembershipRecord, (row.tenant_id, user_id))):
            inbox.processed, inbox.payload_ciphertext = True, None
            return Inbound('refused', reply=NOT_MEMBER)
        if not can_use_agent(db, row.tenant_id, user_id, agent):
            inbox.processed, inbox.payload_ciphertext = True, None
            return Inbound('refused', reply=NO_ACCESS)
        principal = _principal_for(db, user_id, 'wecom' if row.kind.startswith('wecom') else None)
        binding = db.scalar(select(ChannelSessionBindingRecord).where(
            ChannelSessionBindingRecord.channel_id == row.id,
            ChannelSessionBindingRecord.conversation == conversation[:255],
            ChannelSessionBindingRecord.user_id == user_id))
        if text.casefold() == '/help':
            inbox.processed, inbox.payload_ciphertext = True, None
            return Inbound('command', reply=SESSION_HELP)
        reset = text.casefold() in NEW_SESSION_COMMANDS
        tenant_id, channel_locale = row.tenant_id, row.locale
        key = f'channel:{channel_id}:' + hashlib.sha256(message_id.encode()).hexdigest()
        # Inbox 租约到期后重放必须继续已提交的 Run，而非因跨日/手动切换另开会话。
        previous = db.scalar(select(RunRecord).where(
            RunRecord.tenant_id == tenant_id, RunRecord.principal_id == user_id,
            RunRecord.idempotency_key == key)) if not reset else None
        if not reset and previous is None:
            from .questions import answer_pending
            result = answer_pending(db, channel=row, binding=binding, user_id=user_id,
                sender=sender, principal=principal, text=text, key=key, reply_context=reply_context)
            if result is not None:
                resumed, hint = result
                inbox.processed, inbox.payload_ciphertext, inbox.processing_until = True, None, None
                return Inbound('input_received' if resumed else 'input_invalid', run_id=resumed,
                    reply='已收到你的回答，正在继续处理…' if resumed else hint)
            if text.casefold().startswith('/answer'):
                inbox.processed, inbox.payload_ciphertext, inbox.processing_until = True, None, None
                return Inbound('input_invalid', reply='当前会话没有可回答的问题，问题码可能已失效。')
        if previous is not None:
            session_id = previous.session_id
        else:
            channel_name = CHANNEL_NAMES[row.kind]
            if binding is None or reset or _daily_session_due(db, binding):
                session = create_session_in_transaction(db, principal, tenant_id,
                    agent_version_id=agent.published_version_id,
                    title=channel_name if reset else _session_title(channel_name, text))
                if binding is None:
                    binding = ChannelSessionBindingRecord(id=new_id(), channel_id=channel_id,
                        conversation=conversation[:255], user_id=user_id, session_id=session.id, created_at=utc_now())
                    db.add(binding)
                else:
                    binding.session_id, binding.created_at = session.id, utc_now()
                # Session 与映射在渠道行锁的同一个事务中提交，避免两个首条消息各建一个会话。
            else:
                # 渠道名是手动新建后的临时标题。条件更新使后续消息和重试不覆盖已写入的标题。
                db.execute(update(SessionRecord).where(
                    SessionRecord.id == binding.session_id,
                    SessionRecord.tenant_id == tenant_id,
                    SessionRecord.owner_user_id == user_id,
                    SessionRecord.title == channel_name,
                ).values(title=_session_title(channel_name, text)))
            session_id = binding.session_id
        if reset:
            inbox.processed, inbox.payload_ciphertext = True, None
            return Inbound('session_reset', reply='已新建并切换会话，请发送新问题。历史记录保留；'
                           '旧会话的任务可在工作台查看，回复不再发送到当前聊天。')
    run, _ = create_run(db, principal, tenant_id, session_id, message=text,
                        idempotency_key=key, channel_locale=channel_locale)
    with db.begin():
        now = utc_now()
        inbox = db.get(ChannelMessageRecord, (channel_id, message_id))
        inbox.processed, inbox.payload_ciphertext = True, None
        if db.get(ChannelDeliveryRecord, run.id) is None:
            db.add(ChannelDeliveryRecord(run_id=run.id, channel_id=channel_id, conversation=conversation[:255],
                                         recipient=sender, reply_context=('sealed:' + _seal(channel_id, reply_context)) if reply_context else None, status='pending',
                                         attempts=0, created_at=now, updated_at=now))
    return Inbound('submitted', run_id=run.id)


# ---------------------------------------------------------------------------------------------- replies

@dataclass(frozen=True)
class Reply:
    run_id: UUID
    channel_id: UUID
    kind: str
    recipient: str
    reply_context: str | None
    text: str
    message_sequence: int = 1
    status: str = 'completed'
    remote_message_id: str | None = None
    stream_key: str = ''
    interim: bool = False
    finish: bool = True


@dataclass(frozen=True)
class TypingTarget:
    """Active IM Run whose transport supports a native typing indicator."""
    run_id: UUID
    channel_id: UUID
    kind: str
    recipient: str
    reply_context: str | None


def _bound_text(text: str, run: RunRecord, workspace_url: str = '') -> str:
    if len(text.encode('utf-8')) > REPLY_LIMIT:
        suffix = f'…\n完整内容请到工作台查看：{workspace_url}/platform/chat/{run.session_id}'.rstrip()
        budget = max(0, REPLY_LIMIT - len(suffix.encode('utf-8')))
        return text.encode('utf-8')[:budget].decode('utf-8', 'ignore') + suffix
    return text


def _supports_stream_edit(channel: AgentChannelRecord) -> bool:
    if channel.output_mode != 'stream':
        return False
    return channel.kind in STREAM_EDIT_KINDS or (
        channel.kind == 'dingtalk' and bool(channel_config(channel).get('card_template_id'))
    )


def _open_reply_context(channel_id: UUID, value: str | None) -> str | None:
    if value and value.startswith('sealed:'):
        return _open(channel_id, value[7:])
    return value


def _is_interim_event(event) -> bool:
    payload = event.payload if isinstance(event.payload, dict) else {}
    return payload.get('interim') is True and bool(str(payload.get('text') or '').strip())


def _next_interim_event(db: Session, run_id: UUID, after_sequence: int):
    from nexus_platform.persistence.models import RunEventRecord
    events = db.scalars(select(RunEventRecord).where(
        RunEventRecord.run_id == run_id,
        RunEventRecord.event_type == 'message.completed',
        RunEventRecord.sequence > after_sequence,
    ).order_by(RunEventRecord.sequence)).all()
    return next((event for event in events if _is_interim_event(event)), None)


def _sent_interim_count(db: Session, run_id: UUID, up_to_sequence: int) -> int:
    if up_to_sequence <= 0:
        return 0
    from nexus_platform.persistence.models import RunEventRecord
    events = db.scalars(select(RunEventRecord).where(
        RunEventRecord.run_id == run_id,
        RunEventRecord.event_type == 'message.completed',
        RunEventRecord.sequence <= up_to_sequence,
    ).order_by(RunEventRecord.sequence)).all()
    return sum(1 for event in events if _is_interim_event(event))


def _latest_activity_event(db: Session, run_id: UUID, after_sequence: int):
    from nexus_platform.persistence.models import RunEventRecord
    return db.scalar(select(RunEventRecord).where(
        RunEventRecord.run_id == run_id,
        RunEventRecord.event_type.in_(('reasoning.delta', 'reasoning.completed', 'tool.started')),
        RunEventRecord.sequence > after_sequence,
    ).order_by(RunEventRecord.sequence.desc()).limit(1))


def reply_text(db: Session, run: RunRecord, workspace_url: str = '') -> str:
    if run.status == 'waiting_input':
        from .questions import current_request, prompt_text
        request = current_request(db, run.id)
        if request is not None:
            return prompt_text(request, run.session_id, workspace_url, limit=REPLY_LIMIT)[0]
    if run.status in ('waiting_approval', 'waiting_input'):
        return f'这一步需要你确认，请到工作台处理：{workspace_url}/platform/chat/{run.session_id}'.strip()
    if run.status != 'completed':
        return '这次没有处理成功，请稍后再试，或到工作台查看。'
    message = db.scalar(select(MessageRecord).where(MessageRecord.run_id == run.id, MessageRecord.role == 'assistant')
                        .order_by(MessageRecord.sequence.desc()).limit(1))
    text = (message.content if message else '').strip() or '（没有回复内容）'
    return _bound_text(text, run, workspace_url)


def delivery_authorized(db: Session, run: RunRecord, channel: AgentChannelRecord, recipient: str | None = None) -> bool:
    """回投前检查连接、实际发送者、智能体与历史来源，避免撤权后泄露正文。"""
    from nexus_platform.runs.messages import histories_allowed
    if run is None or not usable(db, channel) or channel.status != 'active':
        return False
    if not channel.personal_binding and recipient is not None:
        if _enterprise_member(db, channel, recipient) != run.principal_id:
            return False
    binding = db.scalar(select(ChannelSessionBindingRecord).where(
        ChannelSessionBindingRecord.channel_id == channel.id,
        ChannelSessionBindingRecord.session_id == run.session_id))
    agent = db.get(AgentRecord, channel.agent_id)
    return bool(binding and binding.user_id == run.principal_id
                and membership_is_active(db, db.get(MembershipRecord, (channel.tenant_id, binding.user_id)))
                and can_use_agent(db, channel.tenant_id, binding.user_id, agent)
                and histories_allowed(db, [run], viewer=run).get(run.id))


def pending_replies(db: Session, *, limit: int = 20, workspace_url: str = '',
                    kinds: tuple[str, ...] = tuple(kind for kind in KINDS if kind != 'wecom_bot'),
                    channel_id: UUID | None = None) -> list[Reply]:
    """Replies owed for completed Runs, interim assistant replies, IM questions, approvals or supported streams."""
    from .questions import unnotified_input, current_request, prompt_text, record_prompt
    rows = db.execute(select(ChannelDeliveryRecord, RunRecord, AgentChannelRecord)
                      .join(RunRecord, RunRecord.id == ChannelDeliveryRecord.run_id)
                      .join(AgentChannelRecord, AgentChannelRecord.id == ChannelDeliveryRecord.channel_id)
                      .where(or_(ChannelDeliveryRecord.status == 'pending',
                                 (ChannelDeliveryRecord.status == 'sent') &
                                 (ChannelDeliveryRecord.last_notified_status.in_(('waiting_input', 'waiting_approval', 'running'))) &
                                 or_(ChannelDeliveryRecord.last_notified_status != RunRecord.status, RunRecord.status == 'running',
                                     (RunRecord.status == 'waiting_input') & unnotified_input())),
                             or_(RunRecord.status.in_(STOPPED), RunRecord.status == 'running'),
                             AgentChannelRecord.kind.in_(kinds),
                             *([AgentChannelRecord.id == channel_id] if channel_id else []))
                      .order_by(ChannelDeliveryRecord.created_at).limit(limit).with_for_update(of=RunRecord, skip_locked=True)).all()
    replies = []
    for delivery, run, channel in rows:
        if not delivery_authorized(db, run, channel, delivery.recipient):
            delivery.status, delivery.last_error = 'failed', 'permission_revoked'
            continue
        previous_streamed = delivery.streamed_sequence or 0
        streamed_sequence = previous_streamed
        remote_message_id = delivery.remote_message_id
        interim = False
        finish = run.status not in ('running', 'waiting_approval')
        text = ''
        if run.status == 'running':
            interim_event = _next_interim_event(db, run.id, previous_streamed)
            if interim_event is not None:
                text = _bound_text(str(interim_event.payload.get('text') or '').strip(), run, workspace_url)
                streamed_sequence = interim_event.sequence
                interim = True
                finish = True
            else:
                if not _supports_stream_edit(channel):
                    continue
                from nexus_platform.persistence.models import RunEventRecord
                new_deltas = db.scalars(select(RunEventRecord).where(
                    RunEventRecord.run_id == run.id,
                    RunEventRecord.event_type == 'message.delta',
                    RunEventRecord.sequence > previous_streamed,
                ).order_by(RunEventRecord.sequence)).all()
                if new_deltas:
                    all_deltas = db.scalars(select(RunEventRecord).where(
                        RunEventRecord.run_id == run.id,
                        RunEventRecord.event_type == 'message.delta',
                    ).order_by(RunEventRecord.sequence)).all()
                    turn = new_deltas[-1].payload.get('turn')
                    text = ''.join(str(event.payload.get('text') or '') for event in all_deltas
                                   if event.payload.get('turn') == turn)
                    if not text.strip():
                        continue
                    text = text.encode()[:REPLY_LIMIT].decode('utf-8', 'ignore')
                    streamed_sequence = new_deltas[-1].sequence
                    finish = False
                elif channel.kind != 'wecom_bot' and remote_message_id is None:
                    if delivery.last_notified_status != 'running':
                        text = THINKING_TEXT
                        finish = False
                    else:
                        activity = _latest_activity_event(db, run.id, previous_streamed)
                        if activity is None:
                            continue
                        text = THINKING_TEXT
                        streamed_sequence = activity.sequence
                        finish = False
                else:
                    continue
        else:
            text = reply_text(db, run, workspace_url)
            if delivery.last_notified_status == 'waiting_input' and run.status not in ('waiting_input', 'waiting_approval'):
                # The question ended the previous stream/card. A Web or IM answer opens a new segment.
                remote_message_id = None
        request = current_request(db, run.id) if run.status == 'waiting_input' else None
        message_sequence = (delivery.message_sequence or 0) + (delivery.last_notified_status != run.status
            or streamed_sequence != previous_streamed or request is not None or interim)
        claimed = db.execute(update(ChannelDeliveryRecord).where(
            ChannelDeliveryRecord.run_id == run.id, ChannelDeliveryRecord.status == delivery.status,
            *([ChannelDeliveryRecord.last_notified_status == delivery.last_notified_status] if delivery.status == 'sent' else [])).values(
                status='sending', remote_message_id=remote_message_id, streamed_sequence=streamed_sequence, message_sequence=message_sequence, last_notified_status=run.status, lease_until=utc_now() + timedelta(seconds=60)))
        if claimed.rowcount:
            if request is not None:
                record_prompt(db, run, channel.id,
                    answerable=prompt_text(request, run.session_id, workspace_url, limit=REPLY_LIMIT)[1])
            from uuid import uuid5
            from nexus_platform.persistence.models import InputRequestRecord
            answered = db.scalar(select(func.count()).select_from(InputRequestRecord).where(
                InputRequestRecord.run_id == run.id, InputRequestRecord.responded_at.is_not(None)))
            prior_interims = _sent_interim_count(db, run.id, previous_streamed)
            if prior_interims:
                stream_key = str(uuid5(run.id, f'input-segment:{answered}:interim:{prior_interims}'))
            elif answered:
                stream_key = str(uuid5(run.id, f'input-segment:{answered}'))
            else:
                stream_key = str(run.id)
            replies.append(Reply(delivery.run_id, channel.id, channel.kind, delivery.recipient,
                                 _open_reply_context(channel.id, delivery.reply_context), text, message_sequence,
                                 run.status, remote_message_id, stream_key, interim, finish))
    return replies


def active_typing_targets(db: Session, *, limit: int = 20) -> list[TypingTarget]:
    """Return authorized in-flight IM deliveries whose transport supports native typing indicators."""
    rows = db.execute(select(ChannelDeliveryRecord, RunRecord, AgentChannelRecord)
                      .join(RunRecord, RunRecord.id == ChannelDeliveryRecord.run_id)
                      .join(AgentChannelRecord, AgentChannelRecord.id == ChannelDeliveryRecord.channel_id)
                      .where(RunRecord.status.in_(('queued', 'running')),
                             ChannelDeliveryRecord.status.in_(('pending', 'sent')),
                             AgentChannelRecord.kind.in_(TYPING_KINDS))
                      .order_by(ChannelDeliveryRecord.updated_at).limit(limit)).all()
    targets: list[TypingTarget] = []
    for delivery, run, channel in rows:
        if not delivery_authorized(db, run, channel, delivery.recipient):
            continue
        targets.append(TypingTarget(delivery.run_id, channel.id, channel.kind, delivery.recipient,
                                    _open_reply_context(channel.id, delivery.reply_context)))
    return targets


def mark_delivery(db: Session, run_id: UUID, *, sent: bool, error: str = '', retry: bool = False,
                  max_attempts: int = 3, remote_message_id: str | None = None,
                  interim: bool = False, clear_remote: bool = False) -> None:
    """Record a send. Only an explicit retryable failure (``retry``) is tried again, up to ``max_attempts``.

    Interim / running progress updates never poison the delivery row on failure so the final reply is still sent.
    """
    row = db.get(ChannelDeliveryRecord, run_id)
    if row is None:
        return
    row.updated_at = utc_now()
    row.lease_until = None
    if sent:
        row.status, row.last_error, row.attempts = 'sent', None, 0
        if clear_remote:
            row.remote_message_id = None
        elif remote_message_id:
            row.remote_message_id = remote_message_id
        return
    if interim or row.last_notified_status == 'running':
        row.status, row.last_error, row.attempts = 'sent', error[:300] or None, 0
        if clear_remote:
            row.remote_message_id = None
        return
    row.attempts += 1
    if error in ('platform_result_unknown', 'TimeoutError', 'ConnectionError'):
        row.status, row.last_error = 'unknown', 'platform_result_unknown'
    elif retry and row.attempts < max_attempts:
        row.status, row.last_error = 'pending', error[:300]
    else:
        row.status, row.last_error = 'failed', error[:300]


# ---------------------------------------------------------------------------------------------- WeCom app messages

def wecom_app_message(db: Session, tenant_id: UUID, message) -> Inbound:
    """Route a decrypted WeCom application message (``MsgType`` text) to the channel of its agent app."""
    agentid = (message.findtext('AgentID') or '').strip()
    with db.begin():
        app = db.scalar(select(WeComAppRecord).where(WeComAppRecord.tenant_id == tenant_id,
                                                     WeComAppRecord.wecom_agentid == agentid))
        channel = db.scalar(select(AgentChannelRecord).where(AgentChannelRecord.wecom_app_id == app.id)) if app else None
        channel_id = channel.id if channel else None
    if channel_id is None or (message.findtext('MsgType') or '') != 'text':
        return Inbound('ignored')
    sender = message.findtext('FromUserName') or ''
    return process_inbound(db, channel_id, sender=sender, conversation=sender, text=message.findtext('Content') or '',
                           message_id=message.findtext('MsgId') or f'{sender}:{message.findtext("CreateTime")}')


def wecom_app_target(db: Session, channel_id: UUID) -> tuple[str, str, str]:
    """(corp id, app secret, AgentId) to send a reply through a WeCom app channel."""
    channel = db.get(AgentChannelRecord, channel_id)
    if not channel.wecom_app_id:
        config = channel_config(channel)
        return config['corp_id'], config['agent_secret'], config['corp_agent_id']
    app = db.get(WeComAppRecord, channel.wecom_app_id)
    corp = db.get(WeComCorpRecord, channel.tenant_id)
    return corp.corp_id, _open(app.id, app.secret_ciphertext), app.wecom_agentid


# ---------------------------------------------------------------------------------------------- leases

def claim_channels(db: Session, kind: str, owner: str, *, lease_seconds: int, limit: int) -> list[UUID]:
    """Take the lease of active channels of one kind whose lease expired, so one worker holds each connection."""
    now = utc_now()
    rows = db.scalars(select(AgentChannelRecord).where(AgentChannelRecord.kind == kind,
                                                       AgentChannelRecord.status.in_(('active', 'binding') if kind != 'wechat' else ('active',)))
                      .with_for_update(skip_locked=True)).all()
    claimed = []
    for row in rows:
        if len(claimed) >= limit:
            break
        if row.lease_until is not None and aware(row.lease_until) > now and row.lease_owner != owner:
            continue
        if not usable(db, row):
            continue
        if row.kind != 'wechat' and row.mode != 'websocket':
            continue
        row.lease_owner, row.lease_until = owner, now + timedelta(seconds=lease_seconds)
        claimed.append(row.id)
    return claimed


def renew_lease(db: Session, channel_id: UUID, owner: str, *, lease_seconds: int, config_version: int | None = None) -> bool:
    """Extend a lease this worker holds; False when it was lost or the channel can no longer serve."""
    from datetime import timedelta
    row = db.get(AgentChannelRecord, channel_id)
    if row is None or row.lease_owner != owner or not usable(db, row) or (config_version is not None and row.config_version != config_version):
        return False
    row.lease_until = utc_now() + timedelta(seconds=lease_seconds)
    return True


def issue_claim(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID) -> dict[str, str]:
    """为当前成员刷新十分钟认领码；个人连接仅所有者可操作，不返回平台凭据。"""
    with db.begin():
        user = _actor(db, principal, tenant_id)
        row = _channel(db, tenant_id, channel_id)
        db.execute(select(AgentChannelRecord.id).where(AgentChannelRecord.id == row.id).with_for_update())
        if not row.personal_binding:
            if row.status != 'active' or not can_use_agent(db, tenant_id, user.id, _agent(db, tenant_id, row.agent_id)):
                raise Forbidden(NO_ACCESS)
            member = db.get(ChannelMemberBindingRecord, (row.id, user.id))
            if member is None:
                member = ChannelMemberBindingRecord(channel_id=row.id, user_id=user.id, created_at=utc_now())
                db.add(member)
            return {'code': new_claim_code(member), 'expires_at': member.claim_expires_at.isoformat()}
        if row.owner_user_id != user.id or row.kind == 'wechat':
            raise NotFound('Channel not found')
        if row.status != 'binding' or row.bound_external_id:
            raise Conflict('Channel is not waiting for binding')
        return {'code': new_claim_code(row), 'expires_at': row.claim_expires_at.isoformat()}


def recover_inbound(db: Session, *, limit: int = 20) -> list[tuple[UUID, dict]]:
    """只读出未完成的加密 Inbox；重试仍走相同授权和 Run 幂等入口。"""
    with db.begin():
        rows = db.scalars(select(ChannelMessageRecord).where(
            ChannelMessageRecord.processed == False,
            or_(ChannelMessageRecord.processing_until.is_(None), ChannelMessageRecord.processing_until <= utc_now()),
            ChannelMessageRecord.received_at < utc_now() - timedelta(seconds=90))
            .order_by(ChannelMessageRecord.received_at).limit(limit)).all()
        return [(r.channel_id, json.loads(_open(r.channel_id, r.payload_ciphertext)))
                for r in rows if r.payload_ciphertext]


def unbind_member(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID) -> None:
    """只解绑当前用户在共享机器人上的身份，不删除他人入口或聊天记录。"""
    with db.begin():
        user = _actor(db, principal, tenant_id)
        row = _channel(db, tenant_id, channel_id)
        if row.personal_binding:
            raise Conflict('Remove a personal channel to unbind it')
        member = db.get(ChannelMemberBindingRecord, (channel_id, user.id))
        if member:
            member.disabled, member.claim_code_hash, member.claim_expires_at = True, None, None
        else:
            corp = db.get(WeComCorpRecord, tenant_id)
            identity_row = db.scalar(select(UserIdentityRecord).where(UserIdentityRecord.user_id == user.id, UserIdentityRecord.provider == 'wecom', UserIdentityRecord.scope == corp.corp_id)) if corp else None
            if identity_row:
                db.add(ChannelMemberBindingRecord(channel_id=row.id, user_id=user.id, external_user_id=identity_row.external_id, disabled=True, created_at=utc_now()))
        audit(db, tenant_id, user.id, 'channel.member_unbound', 'agent_channel', str(channel_id), {})


def _validate_options(db, tenant_id, user_id, kind, output_mode, session_mode, locale, knowledge_base_id):
    """配置与知识库在写入事务内校验，跨企业或无内容维护权的库不能转存。"""
    if output_mode not in ('stream', 'full') or session_mode not in ('user', 'thread'):
        raise InvalidConfiguration('Invalid channel output or session mode')
    if session_mode == 'thread' and kind not in THREADS:
        raise InvalidConfiguration('This platform does not support thread sessions')
    if locale not in ('', 'zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'ru-RU'):
        raise InvalidConfiguration('Unsupported channel locale')
    if knowledge_base_id:
        from nexus_platform.knowledge.access import maintainable_base
        maintainable_base(db, knowledge_base_id, tenant_id, user_id)


def _managed(db, principal, tenant_id, channel_id):
    user = _actor(db, principal, tenant_id)
    row = _channel(db, tenant_id, channel_id)
    if row.personal_binding:
        if row.owner_user_id != user.id:
            raise NotFound('Channel not found')
    elif not _manages_channels(db, tenant_id, user.id):
        raise Forbidden('Your tenant role does not allow this action')
    return user, row


def update_channel(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID, changes: dict) -> dict:
    """编辑配置或恢复启用；秘密只写、旧连接失租，路由变更不复用旧会话。"""
    with db.begin():
        user, row = _managed(db, principal, tenant_id, channel_id)
        old = channel_config(row)
        mode, config = normalize(row.kind, changes.get('mode', row.mode), changes.get('config'), existing=old) if not row.wecom_app_id else ('webhook', old)
        target = UUID(str(changes.get('agent_id', row.agent_id)))
        agent = _agent(db, tenant_id, target)
        if row.personal_binding:
            if not can_use_agent(db, tenant_id, user.id, agent) or not get_policy(db, tenant_id).personal_external_channels:
                raise Forbidden(NO_ACCESS)
        elif agent.ownership != ENTERPRISE or not can_maintain_agent(db, tenant_id, user.id, agent):
            raise Forbidden('Choose an enterprise agent you can maintain')
        output = changes.get('output_mode', row.output_mode)
        session = changes.get('session_mode', row.session_mode)
        locale = changes.get('locale', row.locale)
        kb = changes.get('knowledge_base_id', row.knowledge_base_id)
        kb = UUID(str(kb)) if kb else None
        _validate_options(db, tenant_id, user.id, row.kind, output, session, locale, kb)
        if row.wecom_app_id and target != row.agent_id:
            raise InvalidConfiguration('Change the registered WeCom app agent first')
        changed_identity = identity(row.kind, old) != identity(row.kind, config)
        if target != row.agent_id or session != row.session_mode or changed_identity:
            # Only remove routing links; original sessions/messages remain owned by their users.
            from sqlalchemy import delete
            db.execute(delete(ChannelSessionBindingRecord).where(ChannelSessionBindingRecord.channel_id == row.id))
        if changed_identity and row.kind != 'wechat':
            # Account replacement must not inherit previously verified external identities.
            from sqlalchemy import delete
            db.execute(delete(ChannelMemberBindingRecord).where(ChannelMemberBindingRecord.channel_id == row.id))
            row.bound_external_id, row.connection_key, row.claim_code_hash, row.claim_expires_at = None, None, None, None
            if row.personal_binding:
                row.status = 'binding'
        key = hashlib.sha256(identity(row.kind, config).encode()).hexdigest() if identity(row.kind, config) else None
        if key and (not row.personal_binding or row.bound_external_id):
            if db.scalar(select(AgentChannelRecord.id).where(AgentChannelRecord.kind == row.kind, AgentChannelRecord.connection_key == key, AgentChannelRecord.id != row.id)):
                raise Conflict('This bot already has a connection')
            row.connection_key = key
        row.agent_id, row.mode, row.output_mode, row.session_mode, row.locale, row.knowledge_base_id = target, mode, output, session, locale, kb
        if 'name' in changes:
            row.name = changes['name'].strip() or row.kind
        if 'enabled' in changes:
            if changes['enabled'] and row.status in ('pending_review', 'rejected'):
                raise Conflict('This channel requires review')
            row.status = ('active' if not row.personal_binding or row.bound_external_id else 'binding') if changes['enabled'] else 'disabled'
        store_config(row, config)
        row.lease_owner, row.lease_until, row.updated_at = None, None, utc_now()
        row.config_version += 1
        audit(db, tenant_id, user.id, 'channel.updated', 'agent_channel', str(row.id), {'fields': sorted(changes)})
        return channel_view(row)


def list_my_connections(db: Session, principal: Principal, tenant_id: UUID) -> dict:
    """个人两区列表：企业机器人只读，个人凭据和连接仅所有者可维护。"""
    with db.begin():
        user = _actor(db, principal, tenant_id)
        rows = db.scalars(select(AgentChannelRecord).where(AgentChannelRecord.tenant_id == tenant_id).order_by(AgentChannelRecord.created_at)).all()
        company, personal = [], []
        for row in rows:
            if row.personal_binding and row.owner_user_id != user.id:
                continue
            agent = db.get(AgentRecord, row.agent_id)
            if not can_use_agent(db, tenant_id, user.id, agent):
                continue
            view = channel_view(row)
            view['can_manage'] = row.personal_binding
            if not row.personal_binding:
                view['config'] = {}
            binding = db.get(ChannelMemberBindingRecord, (row.id, user.id))
            view['member_bound'] = bool(binding and binding.external_user_id and not binding.disabled)
            if not row.personal_binding and row.kind.startswith('wecom') and not (binding and binding.disabled):
                corp = db.get(WeComCorpRecord, tenant_id)
                if corp:
                    view['member_bound'] = view['member_bound'] or bool(db.scalar(select(UserIdentityRecord.id).where(UserIdentityRecord.user_id == user.id, UserIdentityRecord.provider == 'wecom', UserIdentityRecord.scope == corp.corp_id)))
            (personal if row.personal_binding else company).append(view)
        return {'enterprise': company, 'personal': personal}


def _enterprise_member(db: Session, row: AgentChannelRecord, sender: str) -> UUID | None:
    """管理员映射优先；企微使用企业可信身份，绝不以机器人所有者代替发送者。"""
    explicit = db.scalar(select(ChannelMemberBindingRecord).where(
        ChannelMemberBindingRecord.channel_id == row.id, ChannelMemberBindingRecord.external_user_id == sender))
    if explicit:
        return None if explicit.disabled else explicit.user_id
    if row.kind not in ('wecom_app', 'wecom_bot'):
        return None
    corp = db.get(WeComCorpRecord, row.tenant_id)
    config = channel_config(row)
    corp_id = config.get('corp_id') or (corp.corp_id if corp else None)
    if not corp_id:
        return None
    # A per-channel Corp ID must agree with the trusted directory's enterprise.
    if corp is None or corp.corp_id != corp_id:
        return None
    identity_row = db.scalar(select(UserIdentityRecord).where(UserIdentityRecord.provider == 'wecom',
        UserIdentityRecord.scope == corp_id, UserIdentityRecord.external_id == sender))
    if identity_row:
        return identity_row.user_id
    from nexus_platform.persistence.models import WeComMemberRecord, UserRecord
    from nexus_platform.wecom.service import _ensure_membership, _place_member
    member = db.get(WeComMemberRecord, (row.tenant_id, sender))
    if member is None or not member.active:
        return None
    now = utc_now()
    user = db.get(UserRecord, member.user_id) if member.user_id else None
    if user is None:
        user = UserRecord(id=new_id(), display_name=(member.name or sender)[:160], status='active',
                          must_change_password=False, created_at=now)
        db.add(user)
        db.flush()
    if user.status != 'active':
        return None
    db.add(UserIdentityRecord(id=new_id(), user_id=user.id, provider='wecom', scope=corp_id,
        external_id=sender, verified_at=now, created_at=now))
    _ensure_membership(db, row.tenant_id, user.id, member)
    member.user_id = user.id
    _place_member(db, row.tenant_id, user.id, member.department_ids)
    audit(db, row.tenant_id, user.id, 'channel.directory_linked', 'agent_channel', str(row.id), {})
    return user.id


def list_account_bindings(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID) -> list[dict]:
    """管理员读取成员映射，不返回任何认领摘要或平台密钥。"""
    with db.begin():
        user, row = _managed(db, principal, tenant_id, channel_id)
        if row.personal_binding or not _manages_channels(db, tenant_id, user.id):
            raise Forbidden('Enterprise connection management required')
        from nexus_platform.persistence.models import UserRecord
        return [{'user_id': str(item.user_id), 'display_name': name, 'external_user_id': item.external_user_id}
                for item, name in db.execute(select(ChannelMemberBindingRecord, UserRecord.display_name)
                    .join(UserRecord, UserRecord.id == ChannelMemberBindingRecord.user_id)
                    .where(ChannelMemberBindingRecord.channel_id == row.id)) if item.external_user_id and not item.disabled]


def bind_account(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID,
                 user_id: UUID, external_user_id: str | None) -> None:
    """管理员将已确认的外部账号映射到活跃企业成员；空值解除显式映射。"""
    with db.begin():
        actor, row = _managed(db, principal, tenant_id, channel_id)
        if row.personal_binding or not _manages_channels(db, tenant_id, actor.id):
            raise Forbidden('Enterprise connection management required')
        if not membership_is_active(db, db.get(MembershipRecord, (tenant_id, user_id))):
            raise NotFound('Active enterprise member not found')
        if external_user_id is not None and (not external_user_id.strip() or len(external_user_id) > 128):
            raise InvalidConfiguration('Invalid external account')
        existing = db.get(ChannelMemberBindingRecord, (row.id, user_id))
        if external_user_id is None:
            if existing:
                existing.disabled = True
        else:
            external_user_id = external_user_id.strip()
            conflict = db.scalar(select(ChannelMemberBindingRecord).where(ChannelMemberBindingRecord.channel_id == row.id,
                ChannelMemberBindingRecord.external_user_id == external_user_id, ChannelMemberBindingRecord.user_id != user_id))
            if conflict:
                raise Conflict('External account is already assigned to another member')
            if existing is None:
                existing = ChannelMemberBindingRecord(channel_id=row.id, user_id=user_id, created_at=utc_now())
                db.add(existing)
            existing.external_user_id, existing.claim_code_hash, existing.claim_expires_at, existing.disabled = external_user_id, None, None, False
        audit(db, tenant_id, actor.id, 'channel.account_mapped' if external_user_id else 'channel.account_unmapped',
              'agent_channel', str(row.id), {'user_id': str(user_id)})


def account_choices(db: Session, principal: Principal, tenant_id: UUID) -> list[dict]:
    """连接管理员选择活跃成员；不依赖额外的成员管理权限。"""
    with db.begin():
        actor = _actor(db, principal, tenant_id)
        if not _manages_channels(db, tenant_id, actor.id):
            raise Forbidden('Enterprise connection management required')
        from nexus_platform.persistence.models import UserRecord, WeComMemberRecord
        return [{'user_id': str(user.id), 'display_name': user.display_name,
                 'wecom_userid': db.scalar(select(WeComMemberRecord.userid).where(
                     WeComMemberRecord.tenant_id == tenant_id, WeComMemberRecord.user_id == user.id))}
                for user in db.scalars(select(UserRecord).join(MembershipRecord, MembershipRecord.user_id == UserRecord.id)
                    .where(MembershipRecord.tenant_id == tenant_id, MembershipRecord.status == 'active', UserRecord.status == 'active'))]
