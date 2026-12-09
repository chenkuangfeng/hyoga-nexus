"""Worker side of scheduled automations (openspec 2026-12-09-automation-platform, phases 1-3).

- ``AutoWriteAccess``: Option A autonomous access wrapper — allows non-guarded, non-destructive write tools without
  approval prompts while keeping ``CRITICAL``/``HIGH`` argument guards and ``destructive`` refusals intact.
- ``ScheduleBridge``: conversation-side ``schedule_list`` / ``schedule_manage`` bridge.
- ``StopCurrentBridge``: Phase 3 ``schedule_stop_current`` bridge pinned to the active job id.
- ``run_automation_script``: Phase 3 skill script runner for ``script_only`` / ``script_then_agent`` modes.
- ``schedule_tick``: fires due schedules, drains queued overlap runs, runs script modes.
- ``automation_delivery_tick``: Phase 2 proactive IM & SSRF-protected Webhook delivery processor.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select

from nexus_core.egress import EgressError, check_url, validate_destination
from nexus_platform.persistence.models import AgentChannelRecord, SessionRecord, UserIdentityRecord
from nexus_platform.persistence.models.channel import ChannelDeliveryRecord, ChannelMemberBindingRecord
from nexus_platform.persistence.models.schedule import AutomationDeliveryRecord
from nexus_platform.persistence.models.wecom import WeComCorpRecord, WeComMemberRecord
from nexus_platform.schedule import delivery as delivery_svc
from nexus_platform.schedule import service
from nexus_platform.schedule.rules import ScheduleError

logger = logging.getLogger("nexus_worker.schedule")
MAX_IM_BYTES = 1800
IM_ATTACHMENT_LIMITS: dict[str, int] = {
    'wecom_app': 20 * 1024 * 1024,
    'wechat': 20 * 1024 * 1024,
    'qq': 10 * 1024 * 1024,
    'feishu': 30 * 1024 * 1024,
    'lark': 30 * 1024 * 1024,
    'dingtalk': 20 * 1024 * 1024,
}


class AutomationToolAccess:
    """Option A autonomous tool access for scheduled runs.

    - ``read_only`` mode: no ``approval`` and no ``grant`` (only read/probe tools run).
    - ``auto_write`` mode: provides ``grant -> True`` so policy-asked non-destructive write calls
      run without suspension, while ``CRITICAL``/``HIGH`` guards and ``destructive`` tools remain blocked.
    - When ``allow_stop_current`` is True, authorizes the Run-scoped ``schedule_stop_current`` tool.
    """

    def __init__(self, access, *, auto_write: bool = False, allow_stop_current: bool = False):
        self._inner = access
        self._allow_stop_current = allow_stop_current
        for name in ('start', 'finish', 'denied', 'progress', 'spill', 'observe'):
            if hasattr(access, name):
                setattr(self, name, getattr(access, name))
        if auto_write:
            self.grant = self._auto_grant

    async def _auto_grant(self, _call) -> bool:
        return True

    async def authorize(self, name: str, version: str) -> str:
        if self._allow_stop_current and name == 'schedule_stop_current':
            return 'automation:stop_current'
        return await self._inner.authorize(name, version)

    async def authorize_many(self, tools):
        rest = [(n, v) for n, v in tools if not (self._allow_stop_current and n == 'schedule_stop_current')]
        result = await self._inner.authorize_many(rest) if hasattr(self._inner, 'authorize_many') else {
            n: await self._inner.authorize(n, v) for n, v in rest
        }
        if self._allow_stop_current and any(n == 'schedule_stop_current' for n, _ in tools):
            result = dict(result)
            result['schedule_stop_current'] = 'automation:stop_current'
        return result


class AutoWriteAccess(AutomationToolAccess):
    """Backward-compatible alias for autonomous ``auto_write`` tool access."""

    def __init__(self, access, *, allow_stop_current: bool = False):
        super().__init__(access, auto_write=True, allow_stop_current=allow_stop_current)


class ScheduleBridge:
    """Scheduling bridge for interactive Runs. Every call re-resolves the owner."""

    def __init__(self, factory, principal, tenant_id: UUID, session_id: UUID):
        self.factory, self.principal, self.tenant_id, self.session_id = factory, principal, tenant_id, session_id

    def _agent_id(self) -> UUID:
        with self.factory() as db:
            row = db.get(SessionRecord, self.session_id)
            if row is None:
                raise ScheduleError('schedule_unavailable', 'the conversation could not be found')
            return row.agent_id

    async def list(self) -> list[dict]:
        def work():
            with self.factory() as db:
                return service.list_jobs(db, self.principal, self.tenant_id)
        return await asyncio.to_thread(work)

    async def create(self, name: str, prompt: str, rule: dict, timezone_name: str, **extra) -> dict:
        # Conversation tools never elevate to auto_write or attach external webhooks.
        safe_extra = {k: v for k, v in extra.items() if k in (
            'description', 'session_mode', 'carry_last_result', 'max_runs', 'end_at', 'stop_condition'
        )}

        def work():
            with self.factory() as db:
                return service.create_job(
                    db, self.principal, self.tenant_id, agent_id=self._agent_id(),
                    name=name, prompt=prompt, rule=rule, timezone_name=timezone_name,
                    access_level='read_only', **safe_extra,
                )
        return await asyncio.to_thread(work)

    async def update(self, job_id: str, **patch) -> dict:
        safe = {}
        mapping = {'schedule': 'rule', 'timezone': 'timezone_name'}
        for key, value in patch.items():
            if key in ('name', 'description', 'prompt', 'schedule', 'timezone',
                       'session_mode', 'carry_last_result', 'max_runs', 'end_at', 'stop_condition'):
                safe[mapping.get(key, key)] = value

        def work():
            with self.factory() as db:
                return service.update_job(db, self.principal, self.tenant_id, job_id, **safe)
        return await asyncio.to_thread(work)

    async def change(self, job_id: str, action: str) -> dict:
        def work():
            with self.factory() as db:
                return service.change_state(db, self.principal, self.tenant_id, job_id, action)
        return await asyncio.to_thread(work)


class StopCurrentBridge:
    """Phase 3 bridge bound to one running automation job for ``schedule_stop_current``."""

    def __init__(self, factory, principal, tenant_id: UUID, job_id: str):
        self.factory, self.principal, self.tenant_id, self.job_id = factory, principal, tenant_id, job_id

    async def stop(self, reason: str) -> dict:
        def work():
            with self.factory() as db:
                return service.stop_current_job(db, self.principal, self.tenant_id, self.job_id, reason)
        return await asyncio.to_thread(work)


def run_automation_script(factory, job, job_run, pre_script: dict[str, Any]) -> tuple[bool, str, str]:
    """Execute an authorized skill script inside the sandbox for ``script_only`` / ``script_then_agent``."""
    from nexus_platform.skills.execution import prepare_exec
    from nexus_worker.sandbox_runtime import open_sandbox

    skill_name = str(pre_script.get('skill_name') or '')
    script = str(pre_script.get('script') or '')
    args = list(pre_script.get('args') or [])
    timeout = int(pre_script.get('timeout_seconds') or 300)
    try:
        with factory() as db:
            prepared = prepare_exec(db, job.tenant_id, job.agent_id, skill_name, script, job.owner_user_id)
    except Exception as exc:
        return False, str(exc)[:500], 'script_unauthorized'
    if prepared is None:
        return False, f'skill script not found or unauthorized: {skill_name}/{script}', 'script_not_found'

    async def _exec() -> tuple[bool, str, str]:
        sandbox = open_sandbox(
            str(job.tenant_id),
            str(job_run.id),
            timeout=timeout,
            user_id=str(job.owner_user_id),
            agent_id=str(job.agent_id),
        )
        try:
            argv = [prepared.interpreter, prepared.script_path, *args]
            result = await sandbox.run_argv(argv, timeout=timeout, env=prepared.env)
            output = (result.stdout or '').strip()
            if result.exit_code != 0:
                err_text = (result.stderr or output or f'exit code {result.exit_code}')[:500]
                return False, err_text, 'script_nonzero_exit'
            return True, output, ''
        finally:
            close = getattr(sandbox, 'close', None)
            if close is not None:
                res = close()
                if asyncio.iscoroutine(res):
                    await res

    try:
        return asyncio.run(_exec())
    except Exception as exc:
        logger.warning("Automation pre_script execution failed", extra={"job_id": str(job.id)}, exc_info=True)
        return False, str(exc)[:500], 'script_execution_failed'


def schedule_tick(factory) -> bool:
    """Fire due jobs (including script modes and queued overlap runs). Never raises."""
    try:
        runner = lambda job, job_run, cfg: run_automation_script(factory, job, job_run, cfg)  # noqa: E731
        return service.fire_due(factory, script_runner=runner) > 0
    except Exception:
        logger.warning("Scheduled task tick failed", exc_info=True)
        return False


# ---------------------------------------------------------------- Phase 2 proactive deliveries

def _truncate_utf8(text: str, limit_bytes: int = MAX_IM_BYTES) -> str:
    encoded = text.encode('utf-8')
    if len(encoded) <= limit_bytes:
        return text
    suffix = '\n...(内容过长，请前往工作台查看完整结果)'
    budget = max(64, limit_bytes - len(suffix.encode('utf-8')))
    clipped = encoded[:budget].decode('utf-8', errors='ignore').rstrip()
    return clipped + suffix


def _format_im_text(payload: dict[str, Any]) -> str:
    name = payload.get('job_name') or '自动任务'
    event = payload.get('event_kind') or 'completed'
    header = {
        'completed': f'【自动任务完成】{name}',
        'failed': f'【自动任务失败】{name}',
        'paused': f'【自动任务已暂停】{name}',
    }.get(event, f'【自动任务通知】{name}')
    body = (payload.get('summary') or payload.get('paused_reason') or payload.get('error_code') or '').strip()
    return _truncate_utf8(f'{header}\n{body}' if body else header)


def _resolve_im_recipient(db, channel: AgentChannelRecord, target_ref: dict[str, Any], owner_user_id: UUID) -> str | None:
    if target_ref.get('recipient_mode') == 'explicit':
        return str(target_ref.get('recipient') or '').strip() or None
    if channel.personal_binding and channel.bound_external_id:
        return channel.bound_external_id
    if channel.kind == 'wecom_app':
        member = db.scalar(select(WeComMemberRecord).where(
            WeComMemberRecord.tenant_id == channel.tenant_id,
            WeComMemberRecord.user_id == owner_user_id,
        ).limit(1))
        if member and getattr(member, 'wecom_userid', None):
            return member.wecom_userid
        corp = db.get(WeComCorpRecord, channel.tenant_id)
        if corp is not None and corp.corp_id:
            identity = db.scalar(select(UserIdentityRecord).where(
                UserIdentityRecord.user_id == owner_user_id,
                UserIdentityRecord.provider == 'wecom',
                UserIdentityRecord.scope == corp.corp_id,
            ).limit(1))
            if identity and getattr(identity, 'external_id', None):
                return identity.external_id
    binding = db.scalar(select(ChannelMemberBindingRecord).where(
        ChannelMemberBindingRecord.channel_id == channel.id,
        ChannelMemberBindingRecord.user_id == owner_user_id,
        ChannelMemberBindingRecord.disabled.is_(False),
    ).limit(1))
    if binding and getattr(binding, 'external_user_id', None):
        return binding.external_user_id
    return None


def _latest_channel_reply_context(db, channel_id: UUID, recipient: str) -> str:
    ctx = db.scalar(select(ChannelDeliveryRecord.reply_context).where(
        ChannelDeliveryRecord.channel_id == channel_id,
        ChannelDeliveryRecord.recipient == recipient,
        ChannelDeliveryRecord.reply_context.is_not(None),
        ChannelDeliveryRecord.reply_context != '',
    ).order_by(ChannelDeliveryRecord.updated_at.desc()).limit(1))
    return str(ctx or '')


def _ilink_client(credentials: dict[str, Any]):
    from nexus_connectors.wechat.ilink import ILinkClient
    return ILinkClient(str(credentials.get('bot_token') or ''), credentials.get('base_url'))


def _deliver_im(
    factory,
    row: AutomationDeliveryRecord,
    *,
    wecom=None,
    ilink=None,
    artifacts_root=None,
) -> tuple[str, str | None, str, bool]:
    from nexus_platform.artifacts.service import read_run_artifacts_for_delivery
    from nexus_platform.channels import service as channel_svc

    target = row.target_ref or {}
    payload = row.payload or {}
    channel_id = UUID(str(target['channel_id']))
    owner_user_id = UUID(str(payload['owner_user_id']))
    send_attachments = bool(target.get('send_attachments')) and row.event_kind == 'completed'
    raw_run_id = payload.get('run_id')
    reply_context = ''
    attachments: list[tuple[str, bytes, str]] = []
    skipped_files: list[str] = []

    with factory() as db, db.begin():
        channel = db.get(AgentChannelRecord, channel_id)
        if channel is None or channel.tenant_id != row.tenant_id or channel.status != 'active':
            return 'failed', None, 'channel_unavailable', False
        if channel.kind not in delivery_svc.PROACTIVE_IM_KINDS:
            return 'suppressed', None, f'proactive_unsupported:{channel.kind}', False
        recipient = _resolve_im_recipient(db, channel, target, owner_user_id)
        if not recipient:
            return 'suppressed', None, 'recipient_not_bound', False
        kind = channel.kind
        if kind == 'wecom_app':
            wecom_target = channel_svc.wecom_app_target(db, channel_id)
            credentials = None
        else:
            wecom_target = None
            credentials = channel_svc.channel_config(channel)
            if kind == 'wechat':
                reply_context = _latest_channel_reply_context(db, channel_id, recipient)
        if send_attachments and raw_run_id and kind in delivery_svc.ATTACHMENT_IM_KINDS:
            try:
                max_bytes = IM_ATTACHMENT_LIMITS.get(kind, 20 * 1024 * 1024)
                attachments, skipped_files = read_run_artifacts_for_delivery(
                    db,
                    row.tenant_id,
                    UUID(str(raw_run_id)),
                    owner_user_id,
                    max_files=5,
                    max_file_bytes=max_bytes,
                    root=artifacts_root,
                )
            except Exception:
                logger.warning("Failed to load automation run artifacts for IM delivery",
                               extra={"delivery_id": str(row.id)}, exc_info=True)

    text = _format_im_text(payload)
    if skipped_files:
        note = f"\n（另有 {len(skipped_files)} 个附件超出平台限制未直发：{', '.join(skipped_files[:3])}，请前往工作台下载）"
        text = _truncate_utf8(text + note)

    try:
        if kind == 'wecom_app':
            from nexus_connectors.wecom.client import HttpWeComApi
            api = wecom or HttpWeComApi()
            api.send_text(*wecom_target, recipient, text)
            for filename, data, mime in attachments:
                api.send_file(*wecom_target, recipient, filename, data, mime)
            return 'sent', None, '', False
        if kind == 'wechat':
            client = (ilink or _ilink_client)(credentials)
            async def _send_wechat() -> None:
                await client.send_text(recipient, text, reply_context)
                for filename, data, mime in attachments:
                    await client.send_file(recipient, filename, data, mime, reply_context)
            asyncio.run(_send_wechat())
            return 'sent', None, '', False
        from nexus_connectors.common.extended import Bot
        bot = Bot(kind, credentials)
        async def _send_bot() -> None:
            await bot.send_text(recipient, text, '', delivery_id=row.id.hex, message_sequence=1)
            for idx, (filename, data, mime) in enumerate(attachments, start=2):
                await bot.send_file(
                    recipient,
                    filename,
                    data,
                    mime,
                    '',
                    delivery_id=f'{row.id.hex}-{idx}',
                    message_sequence=idx,
                )
        asyncio.run(_send_bot())
        return 'sent', None, '', False
    except Exception as exc:
        retryable = isinstance(exc, (httpx.TransportError, TimeoutError, ConnectionError, OSError)) or bool(
            getattr(exc, 'retry', False)
        )
        return 'failed', None, f'{type(exc).__name__}: {exc}'[:300], retryable


def _deliver_webhook(factory, row: AutomationDeliveryRecord, *, http_client=None) -> tuple[str, str | None, str, bool]:
    target = row.target_ref or {}
    url = str(target.get('url') or '').strip()
    try:
        scheme, host, port = check_url(url)
        asyncio.run(validate_destination(host, port))
    except EgressError as exc:
        return 'failed', None, f'egress_blocked:{exc.code}', False
    except Exception as exc:
        return 'failed', None, f'egress_error:{type(exc).__name__}', False

    body = json.dumps(row.payload or {}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    headers = {
        'Content-Type': 'application/json',
        'X-Nexus-Event': str(row.event_kind),
        'X-Nexus-Delivery-Id': str(row.id),
    }
    secret_ref = target.get('secret_ref')
    if secret_ref:
        try:
            from nexus_platform.persistence.models.credential import ProviderCredentialRecord
            from nexus_platform.models.crypto import decrypt_secret
            with factory() as db:
                cred = db.get(ProviderCredentialRecord, UUID(str(secret_ref)))
                if cred is not None and cred.tenant_id == row.tenant_id and cred.ciphertext:
                    secret = decrypt_secret(cred.ciphertext)
                    sig = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()
                    headers['X-Nexus-Signature'] = f'sha256={sig}'
        except Exception:
            logger.debug("Webhook secret_ref unavailable; sending unsigned", extra={"delivery_id": str(row.id)})

    try:
        if http_client is not None:
            resp = http_client.post(url, content=body, headers=headers, timeout=15.0)
        else:
            with httpx.Client(follow_redirects=False, trust_env=False, timeout=15.0) as client:
                resp = client.post(url, content=body, headers=headers)
        if 200 <= resp.status_code < 300:
            return 'sent', str(resp.status_code), '', False
        retryable = resp.status_code in (408, 429) or resp.status_code >= 500
        return 'failed', str(resp.status_code), f'http_{resp.status_code}', retryable
    except (httpx.TransportError, TimeoutError, OSError) as exc:
        return 'failed', None, f'{type(exc).__name__}: {exc}'[:300], True
    except Exception as exc:
        return 'failed', None, f'{type(exc).__name__}: {exc}'[:300], False


def automation_delivery_tick(
    factory,
    *,
    wecom=None,
    ilink=None,
    http_client=None,
    artifacts_root=None,
) -> bool:
    """Send due proactive automation deliveries (IM & Webhook). Never raises."""
    try:
        with factory() as db, db.begin():
            claimed = delivery_svc.claim_due_deliveries(db)
            snapshot = [(row.id, row.target_kind, row.tenant_id, row.event_kind, dict(row.target_ref or {}), dict(row.payload or {}))
                        for row in claimed]
        if not snapshot:
            return False
        for delivery_id, target_kind, tenant_id, event_kind, target_ref, payload in snapshot:
            stub = AutomationDeliveryRecord(
                id=delivery_id, tenant_id=tenant_id, event_kind=event_kind,
                target_kind=target_kind, target_ref=target_ref, payload=payload,
            )
            if target_kind == 'im_channel':
                status, remote_id, err, retryable = _deliver_im(
                    factory, stub, wecom=wecom, ilink=ilink, artifacts_root=artifacts_root
                )
            else:
                status, remote_id, err, retryable = _deliver_webhook(factory, stub, http_client=http_client)
            with factory() as db, db.begin():
                delivery_svc.finish_delivery(db, delivery_id, status=status, remote_id=remote_id, error=err, retryable=retryable)
        return True
    except Exception:
        logger.warning("Automation delivery tick failed", exc_info=True)
        return False
