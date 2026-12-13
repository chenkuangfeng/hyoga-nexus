"""IM channels of agents (openspec 2026-11-11-enterprise-saas E4, design section 7).

- ``/api/v1/tenants/{tenant_id}/agents/{agent_id}/channels``: list and add channels (the agent's maintainers).
- ``/api/v1/tenants/{tenant_id}/channels/{channel_id}``: stop or delete; WeChat QR binding.
- ``/api/v1/tenants/{tenant_id}/admin/channels``: overview and review queue (``enterprise_agents:manage``).

WeCom app messages arrive through the enterprise's WeCom callback (``wecom_apps.callback_event``).
The iLink login client is ``app.state.ilink_login`` when set (tests), otherwise ``ILinkLogin()``.
"""
from __future__ import annotations

import asyncio
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_core.platform import Principal
from nexus_platform.channels import service
from nexus_platform.errors import Conflict, Forbidden, NotFound
from nexus_platform.identity.service import resolve_user
from nexus_platform.persistence.database import read_transaction

router = APIRouter(prefix='/api/v1/tenants/{tenant_id}', tags=['Channels'])


class ChannelInput(BaseModel):
    kind: Literal['wecom_app', 'wecom_bot', 'wechat', 'qq', 'dingtalk', 'feishu', 'lark', 'slack', 'telegram', 'mattermost', 'yunzhijia']
    name: str = Field('', max_length=80)
    wecom_app_id: UUID | None = None
    personal_binding: bool = False
    config: dict[str, str | bool | int] | None = None
    mode: str | None = None
    output_mode: Literal['stream', 'full'] = 'full'
    session_mode: Literal['user', 'thread'] = 'user'
    locale: str = ''
    knowledge_base_id: UUID | None = None


class ReviewInput(BaseModel):
    approve: bool
    note: str = Field('', max_length=500)


def _login(request: Request):
    override = getattr(request.app.state, 'ilink_login', None)
    if override is not None:
        return override
    from nexus_connectors.wechat.ilink import ILinkLogin
    return ILinkLogin()


@router.get('/agents/{agent_id}/channels')
def list_channels(tenant_id: UUID, agent_id: UUID, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return {'items': service.list_agent_channels(db, principal, tenant_id, agent_id),
            'unverified_kinds': sorted(service.UNVERIFIED)}


@router.post('/agents/{agent_id}/channels', status_code=status.HTTP_201_CREATED)
def create_channel(tenant_id: UUID, agent_id: UUID, body: ChannelInput, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.create_channel(db, principal, tenant_id, agent_id, kind=body.kind, name=body.name,
                                  wecom_app_id=body.wecom_app_id, personal_binding=body.personal_binding,
                                  config=body.config, mode=body.mode, output_mode=body.output_mode,
                                  session_mode=body.session_mode, locale=body.locale, knowledge_base_id=body.knowledge_base_id)


@router.post('/channels/{channel_id}/disable')
def disable_channel(tenant_id: UUID, channel_id: UUID, principal: Principal = Depends(get_principal),
                    db: Session = Depends(get_database_session)) -> dict[str, bool]:
    service.disable_channel(db, principal, tenant_id, channel_id)
    return {'disabled': True}


@router.delete('/channels/{channel_id}', status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(tenant_id: UUID, channel_id: UUID, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> Response:
    service.disable_channel(db, principal, tenant_id, channel_id, delete=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _owned_binding_channel(db: Session, principal: Principal, tenant_id: UUID, channel_id: UUID):
    user, row = service._managed(db, principal, tenant_id, channel_id)
    if row.kind != 'wechat' or row.status not in ('binding', 'expired', 'active'):
        raise Conflict('The channel is not waiting for WeChat binding')
    return row


@router.post('/channels/{channel_id}/wechat/qr')
def wechat_qr(tenant_id: UUID, channel_id: UUID, request: Request, principal: Principal = Depends(get_principal),
              db: Session = Depends(get_database_session)) -> dict[str, str]:
    """Start binding: the owner scans this QR code with their own WeChat."""
    with db.begin():
        row = _owned_binding_channel(db, principal, tenant_id, channel_id)
        row.status = 'binding'
    qr = asyncio.run(_login(request).fetch_qr())
    with db.begin():
        row = _owned_binding_channel(db, principal, tenant_id, channel_id)
        service.store_config(row, {'qrcode': qr['qrcode']})
    return {'qrcode_url': qr['qrcode_url']}


@router.get('/channels/{channel_id}/wechat/status')
def wechat_status(tenant_id: UUID, channel_id: UUID, request: Request, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Poll the binding once; on confirmation keep the bot token and activate the channel."""
    with read_transaction(db):
        row = _owned_binding_channel(db, principal, tenant_id, channel_id)
        qrcode = service.channel_config(row).get('qrcode')
    if not qrcode:
        raise Conflict('Start the WeChat binding first')
    result = asyncio.run(_login(request).status(qrcode))
    if result['status'] != 'confirmed':
        return {'status': result['status']}
    if not result.get('bot_token') or not result.get('ilink_user_id'):
        raise Forbidden('WeChat did not return the bot credentials')
    with db.begin():
        row = _owned_binding_channel(db, principal, tenant_id, channel_id)
        if service.channel_config(row).get('qrcode') != qrcode:
            raise Conflict('The binding QR code has changed; scan the current code')
        view = service.complete_binding(db, tenant_id, channel_id, external_user=str(result['ilink_user_id']),
                                        credentials={'bot_token': result['bot_token'], 'base_url': result['baseurl'],
                                                     'bot_id': result.get('ilink_bot_id')})
    return {'status': 'confirmed', 'channel': view}


@router.get('/admin/channels')
def list_enterprise_channels(tenant_id: UUID, status_filter: str | None = None,
                             principal: Principal = Depends(get_principal),
                             db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return {'items': service.list_enterprise_channels(db, principal, tenant_id, status_filter)}


@router.post('/admin/channels/{channel_id}/review')
def review_channel(tenant_id: UUID, channel_id: UUID, body: ReviewInput, principal: Principal = Depends(get_principal),
                   db: Session = Depends(get_database_session)) -> dict[str, Any]:
    return service.review_channel(db, principal, tenant_id, channel_id, approve=body.approve, note=body.note)


@router.post('/channels/{channel_id}/claim-code')
def claim_code(tenant_id: UUID, channel_id: UUID, principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)) -> dict[str, str]:
    """生成本人的短时认领码；个人连接限所有者，共享入口限有使用权的成员。"""
    return service.issue_claim(db, principal, tenant_id, channel_id)


@router.post('/channels/{channel_id}/feishu/callback')
async def feishu_callback(tenant_id: UUID, channel_id: UUID, request: Request,
                          db: Session = Depends(get_database_session)) -> dict:
    """飞书公开入口：以加密事件签名认证，不使用工作台登录令牌。"""
    from nexus_connectors.common.extended import Bot, parse_message
    from nexus_platform.channels.feishu import verify_event
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 1024 * 1024:
            raise Forbidden('IM callback too large')
    with db.begin():
        row = service._channel(db, tenant_id, channel_id)
        if row.kind != 'feishu' or row.mode != 'webhook' or row.status not in ('binding', 'active'):
            raise NotFound('Channel not found')
        config = service.channel_config(row)
        config_version = row.config_version
    event = verify_event(bytes(raw), request.headers, config)
    if event.get('type') == 'url_verification':
        return {'challenge': event.get('challenge', '')}
    try:
        message = parse_message('feishu', event)
    except (ValueError, TypeError, AttributeError):
        return {'code': 0}
    if message:
        message = await _prepare_files(db, channel_id, config, message, 'feishu')
        result = service.process_inbound(db, channel_id, sender=message.sender, conversation=message.conversation,
                                         text=message.text, message_id=message.id, config_version=config_version)
        if result.reply:
            # The user has not started a Run (binding or rejection), so reply directly.
            try:
                await asyncio.wait_for(Bot('feishu', config).send_text(message.sender, result.reply), timeout=1.5)
            except Exception:
                pass
    return {'code': 0}


@router.post('/channels/{channel_id}/qq/callback')
async def qq_callback(tenant_id: UUID, channel_id: UUID, request: Request,
                       db: Session = Depends(get_database_session)) -> dict:
    """QQ 官方公开回调：签名校验先于挑战应答、认领和消息处理。"""
    from nexus_connectors.common.extended import Bot, parse_message
    from nexus_platform.channels.qq import verify_event
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 1024 * 1024:
            raise Forbidden('IM callback too large')
    with db.begin():
        row = service._channel(db, tenant_id, channel_id)
        if row.kind != 'qq' or row.status not in ('binding', 'active'):
            raise NotFound('Channel not found')
        config = service.channel_config(row)
        config_version = row.config_version
        if config.get('transport', 'webhook') != 'webhook':
            raise NotFound('Channel not found')
    event, challenge = verify_event(bytes(raw), request.headers, config)
    if challenge is not None:
        return challenge
    if event.get('op') == 1:
        return {'op': 11, 'd': event.get('d')}
    if event.get('op') == 0 and event.get('t') == 'C2C_MESSAGE_CREATE':
        body = event.get('d', {})
        message = parse_message('qq', body, body.get('id', ''))
        if message:
            message = await _prepare_files(db, channel_id, config, message, 'qq')
            result = service.process_inbound(db, channel_id, sender=message.sender, conversation=message.conversation,
                                             text=message.text, message_id=message.id, reply_context=message.context, config_version=config_version)
            if result.reply:
                try:
                    await asyncio.wait_for(Bot('qq', config).send_text(message.sender, result.reply, message.context), 1.5)
                except Exception:
                    pass
    return {'op': 12, 'd': 0}


@router.delete('/channels/{channel_id}/member-binding', status_code=status.HTTP_204_NO_CONTENT)
def unbind_channel_member(tenant_id: UUID, channel_id: UUID, principal: Principal = Depends(get_principal),
                           db: Session = Depends(get_database_session)) -> Response:
    """成员退出共享 IM 入口，保留其原会话。"""
    service.unbind_member(db, principal, tenant_id, channel_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ChannelUpdate(BaseModel):
    """只写凭据更新；未提供字段保持原值。"""
    name: str | None = Field(None, max_length=80)
    agent_id: UUID | None = None
    mode: str | None = None
    output_mode: Literal['stream', 'full'] | None = None
    session_mode: Literal['user', 'thread'] | None = None
    locale: str | None = None
    knowledge_base_id: UUID | None = None
    enabled: bool | None = None
    config: dict[str, str | bool | int] | None = None


@router.patch('/channels/{channel_id}')
def update_channel(tenant_id: UUID, channel_id: UUID, body: ChannelUpdate,
                   principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)) -> dict:
    changes = body.model_dump(exclude_unset=True)
    if any(value is None for key, value in changes.items() if key != 'knowledge_base_id'):
        from nexus_platform.errors import InvalidConfiguration
        raise InvalidConfiguration('Channel fields cannot be null')
    return service.update_channel(db, principal, tenant_id, channel_id, changes)


@router.get('/me/channels')
def my_channels(tenant_id: UUID, principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> dict:
    return service.list_my_connections(db, principal, tenant_id)


class AccountMapping(BaseModel):
    user_id: UUID
    external_user_id: str | None = Field(None, min_length=1, max_length=128)


@router.get('/admin/channels/{channel_id}/accounts')
def channel_accounts(tenant_id: UUID, channel_id: UUID, principal: Principal = Depends(get_principal),
                     db: Session = Depends(get_database_session)) -> dict:
    return {'items': service.list_account_bindings(db, principal, tenant_id, channel_id)}


@router.put('/admin/channels/{channel_id}/accounts')
def map_channel_account(tenant_id: UUID, channel_id: UUID, body: AccountMapping,
                        principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)) -> dict:
    service.bind_account(db, principal, tenant_id, channel_id, body.user_id, body.external_user_id)
    return {'updated': True}


@router.api_route('/channels/{channel_id}/{platform}/callback', methods=['GET', 'POST'])
async def platform_callback(tenant_id: UUID, channel_id: UUID, platform: str, request: Request,
                            db: Session = Depends(get_database_session)):
    """企业和个人共用的认证回调；先验签、再挑战或入站，不依赖工作台 cookie。"""
    from nexus_connectors.common.extended import Bot, parse_message
    from nexus_connectors.common.im import TextMessage
    from nexus_platform.channels.callbacks import verify_callback
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 1024 * 1024:
            raise Forbidden('IM callback too large')
    with db.begin():
        row = service._channel(db, tenant_id, channel_id)
        if platform != row.kind or row.mode != 'webhook' or row.status not in ('binding', 'active'):
            raise NotFound('Channel not found')
        config = service.channel_config(row)
        config_version = row.config_version
    event, challenge = verify_callback(platform, config, bytes(raw), request.headers, request.query_params)
    if challenge is not None:
        return Response(challenge, media_type='text/plain') if isinstance(challenge, str) else challenge
    try:
        if platform == 'wecom_app':
            from nexus_connectors.common.files import descriptors
            files = descriptors('wecom_app', event)
            message = (TextMessage(event.get('MsgId', ''), event.get('FromUserName', ''), event.get('FromUserName', ''), event.get('Content') or '请查看附件', files=files)
                       if event.get('MsgType') == 'text' or files else None)
        else:
            message = parse_message(platform, event)
    except (ValueError, TypeError, AttributeError):
        message = None
    if message:
        message = await _prepare_files(db, channel_id, config, message, platform)
        result = service.process_inbound(db, channel_id, sender=message.sender, conversation=message.conversation,
            text=message.text, message_id=message.id, reply_context=message.context, config_version=config_version)
        if result.reply and platform != 'wecom_app':
            try:
                await asyncio.wait_for(Bot(platform, config).send_text(message.sender, result.reply, message.context), 1.5)
            except Exception:
                pass
    return Response('success', media_type='text/plain') if platform == 'wecom_app' else {'code': 0}


@router.get('/admin/channel-members')
def channel_member_choices(tenant_id: UUID, principal: Principal = Depends(get_principal),
                           db: Session = Depends(get_database_session)) -> dict:
    return {'items': service.account_choices(db, principal, tenant_id)}


async def _prepare_files(db: Session, channel_id: UUID, config: dict, message, kind: str):
    """注入连接器下载器，平台负责下载前授权和转存后的权限复核。"""
    if not message.files:
        return message
    from dataclasses import replace
    from sqlalchemy.orm import sessionmaker
    from nexus_connectors.common.extended import Bot
    from nexus_connectors.common.files import fetch
    from nexus_platform.channels.files import prepare
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    bot = Bot(kind, config)
    reference = await prepare(factory, channel_id, message.sender, message.files, lambda item: fetch(bot, item))
    return replace(message, text=message.text + reference)
