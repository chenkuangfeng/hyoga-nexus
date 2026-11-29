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

router = APIRouter(prefix='/api/v1/tenants/{tenant_id}', tags=['Channels'])


class ChannelInput(BaseModel):
    kind: Literal['wecom_app', 'wecom_bot', 'wechat', 'qq', 'dingtalk', 'feishu']
    name: str = Field('', max_length=80)
    wecom_app_id: UUID | None = None
    personal_binding: bool = False
    config: dict[str, str] | None = None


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
                                  config=body.config)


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
    user = resolve_user(db, principal)
    row = service._channel(db, tenant_id, channel_id)
    if row.owner_user_id != user.id:
        raise NotFound('Channel not found')
    if row.kind != 'wechat' or row.status not in ('binding', 'expired'):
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
    with db.begin():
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
    from nexus_connectors.common.bots import Bot, parse_message
    from nexus_platform.channels.feishu import verify_event
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 1024 * 1024:
            raise Forbidden('IM callback too large')
    with db.begin():
        row = service._channel(db, tenant_id, channel_id)
        if row.kind != 'feishu' or row.status not in ('binding', 'active'):
            raise NotFound('Channel not found')
        config = service.channel_config(row)
    event = verify_event(bytes(raw), request.headers, config)
    if event.get('type') == 'url_verification':
        return {'challenge': event.get('challenge', '')}
    try:
        message = parse_message('feishu', event)
    except (ValueError, TypeError, AttributeError):
        return {'code': 0}
    if message:
        result = service.process_inbound(db, channel_id, sender=message.sender, conversation=message.conversation,
                                         text=message.text, message_id=message.id)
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
    from nexus_connectors.common.bots import Bot, parse_message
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
            result = service.process_inbound(db, channel_id, sender=message.sender, conversation=message.conversation,
                                             text=message.text, message_id=message.id, reply_context=message.context)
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
