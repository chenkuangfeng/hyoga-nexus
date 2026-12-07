"""IM channel connections and replies in the worker (openspec 2026-11-11-enterprise-saas E4, design 7.3).

- :func:`delivery_tick` (idle-time job): send the replies owed for Runs that stopped. Only an explicit retryable
  failure (network trouble) is tried again, up to three attempts; refusals mark the delivery failed.
- :func:`wechat_poller` (task on the Run loop): hold the long-poll of every active WeChat channel this worker leased.
  A lease lasts 90 seconds and is renewed before every poll, so a channel is polled by one worker at a time; losing
  the lease, or the channel no longer being usable, stops its poll. An expired iLink token marks the channel
  ``expired`` so the owner scans again.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from functools import partial

from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)
LEASE_SECONDS = 90
CLAIM_INTERVAL = 10.0
MAX_WECHAT_CHANNELS = 50
TYPING_REFRESH_SECONDS = 4.0
WECHAT_TICKET_TTL_SECONDS = 600.0
#: Best-effort per-run typing throttle and per-(channel, recipient) iLink ticket cache.
_TYPING_SENT: dict = {}
_WECHAT_TICKETS: dict = {}


def _cached_ticket(channel_id, recipient: str, now: float) -> str:
    entry = _WECHAT_TICKETS.get((channel_id, recipient))
    if entry and entry[1] > now:
        return entry[0]
    return ''


def _store_ticket(channel_id, recipient: str, ticket: str | None, now: float) -> None:
    if ticket:
        _WECHAT_TICKETS[(channel_id, recipient)] = (ticket, now + WECHAT_TICKET_TTL_SECONDS)


async def _send_wechat_typing(client, channel_id, recipient: str, context_token: str, *, typing: bool = True) -> None:
    sender = getattr(client, 'send_typing', None)
    if sender is None:
        return
    now = time.monotonic()
    ticket = _cached_ticket(channel_id, recipient, now)
    try:
        resolved = await sender(recipient, context_token, typing=typing, typing_ticket=ticket)
        _store_ticket(channel_id, recipient, resolved, now)
    except Exception:
        # Stale tickets or transient typing failures must never block or fail chat delivery.
        if ticket:
            _WECHAT_TICKETS.pop((channel_id, recipient), None)
        logger.debug('WeChat typing update skipped', extra={'channel_id': str(channel_id)})


def _refresh_typing(factory: sessionmaker[Session], *, ilink=None, now: float | None = None) -> None:
    """Refresh native typing indicators for active Runs on supported transports (best-effort)."""
    from nexus_platform.channels import service
    from nexus_platform.persistence.models import AgentChannelRecord
    current = time.monotonic() if now is None else now
    with factory() as db:
        targets = service.active_typing_targets(db)
    active_ids = {target.run_id for target in targets}
    for run_id in list(_TYPING_SENT):
        if run_id not in active_ids:
            _TYPING_SENT.pop(run_id, None)
    for target in targets:
        last = _TYPING_SENT.get(target.run_id)
        if last is not None and current - last < TYPING_REFRESH_SECONDS:
            continue
        _TYPING_SENT[target.run_id] = current
        try:
            with factory() as db:
                channel = db.get(AgentChannelRecord, target.channel_id)
                if channel is None:
                    continue
                credentials = service.channel_config(channel)
            if target.kind == 'wechat':
                client = (ilink or _ilink_client)(credentials)
                asyncio.run(_send_wechat_typing(client, target.channel_id, target.recipient,
                                                target.reply_context or '', typing=True))
            else:
                from nexus_connectors.common.extended import Bot
                asyncio.run(Bot(target.kind, credentials).send_typing(target.recipient, target.reply_context or ''))
        except Exception:
            logger.debug('IM typing refresh skipped', extra={'run_id': str(target.run_id), 'kind': target.kind})


def _ilink_client(credentials: dict):
    from nexus_connectors.wechat.ilink import ILinkClient
    return ILinkClient(credentials.get('bot_token') or '', credentials.get('base_url'))


_WECOM = None


def _wecom_api():
    global _WECOM
    if _WECOM is None:
        from nexus_connectors.wecom.client import HttpWeComApi
        _WECOM = HttpWeComApi()
    return _WECOM


def _send(factory, reply, *, wecom=None, ilink=None) -> str | None:
    from nexus_platform.channels import service
    from nexus_platform.persistence.models import AgentChannelRecord, RunRecord
    with factory() as db, db.begin():
        channel = db.get(AgentChannelRecord, reply.channel_id)
        if channel is None or not service.delivery_authorized(db, db.get(RunRecord, reply.run_id), channel, reply.recipient):
            from nexus_connectors.common.im import DeliveryError
            raise DeliveryError('channel_unavailable')
        if reply.kind == 'wecom_app':
            target = service.wecom_app_target(db, reply.channel_id)
        elif reply.kind != 'wecom_bot':
            credentials = service.channel_config(db.get(AgentChannelRecord, reply.channel_id))
        else:
            raise ValueError(f'no sender for {reply.kind}')
    if reply.kind == 'wecom_app':
        (wecom or _wecom_api()).send_text(*target, reply.recipient, reply.text)
    elif reply.kind != 'wechat':
        from nexus_connectors.common.extended import Bot
        from uuid import uuid5
        if reply.remote_message_id or not reply.finish:
            return asyncio.run(Bot(reply.kind, credentials).send_update(reply.recipient, reply.text, reply.reply_context or '',
                remote_id=reply.remote_message_id, delivery_id=uuid5(reply.run_id, str(reply.message_sequence)).hex, finish=reply.finish))
        asyncio.run(Bot(reply.kind, credentials).send_text(reply.recipient, reply.text, reply.reply_context or '',
                                                        delivery_id=uuid5(reply.run_id, str(reply.message_sequence)).hex,
                                                        message_sequence=reply.message_sequence))
    else:
        client = (ilink or _ilink_client)(credentials)
        asyncio.run(client.send_text(reply.recipient, reply.text, reply.reply_context or ''))
        if reply.interim:
            # Sending a message clears WeChat's typing banner; allow immediate re-arm while the Run continues.
            _TYPING_SENT.pop(reply.run_id, None)
        elif reply.status != 'running':
            _TYPING_SENT.pop(reply.run_id, None)
            if _cached_ticket(reply.channel_id, reply.recipient, time.monotonic()):
                asyncio.run(_send_wechat_typing(client, reply.channel_id, reply.recipient,
                                                reply.reply_context or '', typing=False))


def delivery_tick(factory: sessionmaker[Session], *, wecom=None, ilink=None) -> bool:
    """Send pending replies; True when any was attempted."""
    from nexus_platform.channels import service
    from nexus_platform.wecom.client import WeComError
    try:
        from nexus_connectors.wechat.ilink import ILinkError
    except ImportError:  # pragma: no cover
        ILinkError = RuntimeError
    from nexus_connectors.common.im import DeliveryError
    from sqlalchemy import update
    from nexus_core.platform import utc_now
    from nexus_platform.persistence.models import ChannelDeliveryRecord
    with factory() as db, db.begin():
        db.execute(update(ChannelDeliveryRecord).where(ChannelDeliveryRecord.status == 'sending',
            ChannelDeliveryRecord.lease_until < utc_now()).values(status='unknown', last_error='sender_interrupted'))
    with factory() as db:
        pending = service.recover_inbound(db)
    for channel_id, payload in pending:
        try:
            with factory() as db:
                service.process_inbound(db, channel_id, **payload)
        except Exception:
            logger.warning('IM inbound retry deferred', extra={'channel_id': str(channel_id)})
    with factory() as db, db.begin():
        replies = service.pending_replies(db, limit=1)
    for reply in replies:
        sent, retry, error, remote = False, False, '', None
        try:
            remote = _send(factory, reply, wecom=wecom, ilink=ilink)
            sent = True
        except DeliveryError as exc:
            retry, error = exc.retry, str(exc)
        except WeComError as exc:
            retry, error = exc.code == 'unavailable', ('platform_result_unknown' if exc.code == 'unknown' else str(exc))
        except ILinkError as exc:
            retry, error = False, 'platform_result_unknown'
        except Exception as exc:  # unexpected: do not loop on it
            error = type(exc).__name__
            logger.warning('Channel reply failed', extra={'run_id': str(reply.run_id)})
        with factory() as db, db.begin():
            service.mark_delivery(db, reply.run_id, sent=sent, error=error, retry=retry, remote_message_id=remote,
                                  interim=reply.interim, clear_remote=reply.interim and reply.finish)
    _refresh_typing(factory, ilink=ilink)
    return bool(replies)


def _sync(factory, fn, *args, **kwargs):
    with factory() as db, db.begin():
        return fn(db, *args, **kwargs)


def _inbound(factory, channel_id, message: dict, message_id: str, config_version=None):
    from nexus_platform.channels import service
    with factory() as db:
        return service.process_inbound(db, channel_id, sender=message['from'], conversation=message['from'],
                                       text=message['text'], message_id=message_id,
                                       reply_context=message['context_token'], config_version=config_version)


async def _poll_wechat(factory, channel_id, owner: str, stopped: threading.Event, ilink) -> None:
    from nexus_platform.channels import service
    from nexus_platform.persistence.models import AgentChannelRecord
    from nexus_connectors.wechat.ilink import ILinkError
    loop = asyncio.get_running_loop()

    def state(db):
        row = db.get(AgentChannelRecord, channel_id)
        return service.channel_config(row), row.cursor or '', row.tenant_id, row.config_version

    while not stopped.is_set():
        held = await loop.run_in_executor(None, partial(_sync, factory, service.renew_lease, channel_id, owner,
                                                        lease_seconds=LEASE_SECONDS))
        if not held:
            return
        credentials, cursor, _, config_version = await loop.run_in_executor(None, _sync, factory, state)
        client = (ilink or _ilink_client)(credentials)
        try:
            messages, cursor = await client.get_updates(cursor)
        except ILinkError as exc:
            if exc.expired:
                def expire(db):
                    row = db.get(AgentChannelRecord, channel_id)
                    row.status, row.lease_owner, row.lease_until = 'expired', None, None
                await loop.run_in_executor(None, _sync, factory, expire)
                return
            await asyncio.sleep(5)
            continue
        for message in messages:
            if message.get('files'):
                from nexus_platform.channels.files import prepare
                from nexus_connectors.common.files import fetch
                from nexus_connectors.common.extended import Bot
                try:
                    message['text'] += await prepare(factory, channel_id, message['from'], message['files'], lambda item: fetch(Bot('wechat', credentials), item))
                except Exception:
                    await client.send_text(message['from'], '附件暂时无法处理，请检查文件权限或稍后重试。', message['context_token'])
                    continue
            message_id = message['id'] or hashlib.sha256(
                f"{message['from']}:{message['text']}:{message['context_token']}".encode()).hexdigest()[:40]
            result = await loop.run_in_executor(None, _inbound, factory, channel_id, message, message_id, config_version)
            if result.reply:
                try:
                    await client.send_text(message['from'], result.reply, message['context_token'])
                except ILinkError:
                    logger.warning('WeChat refusal not delivered', extra={'channel_id': str(channel_id)})
            if result.run_id and result.status in ('submitted', 'input_received'):
                _TYPING_SENT[result.run_id] = time.monotonic()
                await _send_wechat_typing(client, channel_id, message['from'], message['context_token'], typing=True)

        def save(db, value=cursor):
            row = db.get(AgentChannelRecord, channel_id)
            if row and row.config_version == config_version:
                row.cursor = value
        await loop.run_in_executor(None, _sync, factory, save)


async def wechat_poller(factory, stopped: threading.Event, worker_id: str, *, ilink=None,
                        claim_interval: float = CLAIM_INTERVAL) -> None:
    """Claim WeChat channels and keep one poll task per leased channel until the worker stops."""
    from nexus_platform.channels import service
    loop = asyncio.get_running_loop()
    tasks: dict = {}
    bots = asyncio.create_task(bot_poller(factory, stopped, worker_id, claim_interval=claim_interval))
    try:
        while not stopped.is_set():
            try:
                claimed = await loop.run_in_executor(None, partial(
                    _sync, factory, service.claim_channels, 'wechat', worker_id, lease_seconds=LEASE_SECONDS,
                    limit=MAX_WECHAT_CHANNELS - len(tasks)))
            except Exception:
                logger.warning('Claiming WeChat channels failed', exc_info=True)
                claimed = []
            for channel_id in claimed:
                if channel_id not in tasks or tasks[channel_id].done():
                    tasks[channel_id] = asyncio.create_task(_poll_wechat(factory, channel_id, worker_id, stopped, ilink))
            for channel_id in [key for key, task in tasks.items() if task.done()]:
                tasks.pop(channel_id)
            await asyncio.sleep(claim_interval)
    finally:
        bots.cancel()
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(bots, *tasks.values(), return_exceptions=True)


async def _bot_channel(factory, channel_id, owner: str, stopped: threading.Event) -> None:
    """在租约内运行原生网关；读消息、回投和续租并行，失租即关闭所有任务。"""
    import random
    from nexus_connectors.common.extended import Bot
    from nexus_platform.channels import service
    from nexus_platform.persistence.models import AgentChannelRecord

    def state(db):
        row = db.get(AgentChannelRecord, channel_id)
        return row.kind, service.channel_config(row), row.config_version

    kind, config, config_version = await asyncio.to_thread(_sync, factory, state)
    bot = Bot(kind, config)
    immediate = set()

    async def inbound(message):
        if message.files:
            from dataclasses import replace
            from nexus_platform.channels.files import prepare
            from nexus_connectors.common.files import fetch
            try:
                reference = await prepare(factory, channel_id, message.sender, message.files, lambda item: fetch(bot, item))
            except Exception:
                task = asyncio.create_task(bot.send_text(message.sender, '附件暂时无法处理，请检查账号关联、文件权限或稍后重试。', message.context))
                immediate.add(task)
                task.add_done_callback(lambda done: (immediate.discard(done), done.exception() if not done.cancelled() else None))
                return
            message = replace(message, text=message.text + reference)
        with_factory = partial(_submit_text, factory, channel_id, message, config_version)
        result = await asyncio.to_thread(with_factory)
        if result.reply or (kind == 'wecom_bot' and result.run_id):
            task = asyncio.create_task(bot.send_text(message.sender, result.reply or '正在思考…', message.context,
                delivery_id=str(result.run_id) if result.run_id else '', finish=not bool(result.run_id)))
            immediate.add(task)
            task.add_done_callback(lambda done: (immediate.discard(done), done.exception() if not done.cancelled() else None))
        elif result.run_id and kind in ('telegram', 'mattermost'):
            _TYPING_SENT[result.run_id] = time.monotonic()
            task = asyncio.create_task(bot.send_typing(message.sender, message.context))
            immediate.add(task)
            task.add_done_callback(lambda done: (immediate.discard(done), done.exception() if not done.cancelled() else None))

    async def maintain():
        while not stopped.is_set():
            held = await asyncio.to_thread(_sync, factory, service.renew_lease, channel_id, owner,
                                           lease_seconds=LEASE_SECONDS, config_version=config_version)
            if not held:
                return
            if kind == 'wecom_bot' and bot.socket is not None:
                replies = await asyncio.to_thread(_sync, factory, service.pending_replies,
                                                 kinds=('wecom_bot',), channel_id=channel_id, limit=1)
                for reply in replies:
                    try:
                        await bot.send_text(reply.recipient, reply.text, reply.reply_context or '',
                                            delivery_id=reply.stream_key or str(reply.run_id), finish=reply.finish)
                    except Exception:
                        await asyncio.to_thread(_sync, factory, service.mark_delivery, reply.run_id,
                                                sent=False, error='platform_result_unknown',
                                                interim=reply.interim, clear_remote=reply.interim and reply.finish)
                    else:
                        await asyncio.to_thread(_sync, factory, service.mark_delivery, reply.run_id, sent=True,
                                                interim=reply.interim, clear_remote=reply.interim and reply.finish)
            await asyncio.sleep(2)

    delay = 1
    while not stopped.is_set():
        connection = asyncio.create_task(bot.run(inbound))
        maintenance = asyncio.create_task(maintain())
        try:
            done, _ = await asyncio.wait([connection, maintenance], return_when=asyncio.FIRST_COMPLETED)
            if maintenance in done:
                return
            # Retrieve the exception without logging credentials or endpoint tickets.
            if connection.exception():
                logger.warning('IM connection interrupted', extra={'channel_id': str(channel_id), 'kind': kind})
        finally:
            for task in (connection, maintenance, *immediate):
                task.cancel()
            await asyncio.gather(connection, maintenance, *immediate, return_exceptions=True)
            immediate.clear()
        await asyncio.sleep(delay + random.random())
        delay = min(delay * 2, 30)
        if not await asyncio.to_thread(_sync, factory, service.renew_lease, channel_id, owner,
                                       lease_seconds=LEASE_SECONDS, config_version=config_version):
            return


def _submit_text(factory, channel_id, message, config_version=None):
    from nexus_platform.channels import service
    with factory() as db:
        return service.process_inbound(db, channel_id, sender=message.sender, conversation=message.conversation,
                                       text=message.text, message_id=message.id, reply_context=message.context, config_version=config_version)


async def bot_poller(factory, stopped: threading.Event, worker_id: str, *, claim_interval: float = 10) -> None:
    """领取企微智能机器人、钉钉 Stream 和 QQ 网关；复用数据库租约。"""
    from nexus_platform.channels import service
    tasks = {}
    try:
        while not stopped.is_set():
            for key in list(tasks):
                if tasks[key].done():
                    task = tasks.pop(key)
                    if not task.cancelled():
                        task.exception()
            for kind in ('wecom_bot', 'dingtalk', 'qq', 'feishu', 'lark', 'slack', 'telegram', 'yunzhijia'):
                try:
                    claimed = await asyncio.to_thread(_sync, factory, service.claim_channels, kind, worker_id,
                        lease_seconds=LEASE_SECONDS, limit=max(0, MAX_WECHAT_CHANNELS - len(tasks)))
                except Exception:
                    logger.warning('Claiming IM connections deferred', extra={'kind': kind})
                    continue
                for channel_id in claimed:
                    if channel_id not in tasks:
                        tasks[channel_id] = asyncio.create_task(_bot_channel(factory, channel_id, worker_id, stopped))
            await asyncio.sleep(claim_interval)
    finally:
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
