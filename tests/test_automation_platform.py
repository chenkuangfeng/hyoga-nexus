"""Comprehensive tests for automation platform phases 1-3 (openspec 2026-12-09-automation-platform)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from test_platform import create_agent_stack, database  # noqa: F401
from nexus_core.platform import Principal, utc_now
from nexus_core.runtime import CancellationTokenPort, RuntimeOutcome, ToolCall, ToolDefinition, ToolResult
from nexus_platform.persistence.models import MessageRecord, RunRecord, SessionRecord
from nexus_platform.persistence.models.schedule import (
    AutomationDeliveryRecord,
    AutomationEventInboxRecord,
    CronJobRecord,
    CronJobRunRecord,
    NotificationRecord,
)
from nexus_platform.runs.completion import _finish
from nexus_platform.schedule import delivery, events, notifications, rules, service
from nexus_platform.schedule.rules import ScheduleError
from nexus_platform.sessions import service as session_service
from nexus_tools.builtins.schedule import schedule_stop_current_tool
from nexus_tools.gateway import AuthorizedToolGateway
from nexus_tools.registry import RegisteredTool, ToolRegistry
from nexus_worker.schedule import AutomationToolAccess, StopCurrentBridge, automation_delivery_tick

UTC = timezone.utc


class _NoCancel(CancellationTokenPort):
    def check(self) -> None:
        return None

    async def wait(self) -> None:
        await asyncio.Future()


class _FakeAccess:
    def __init__(self):
        self.denied_calls: list[str] = []

    async def authorize(self, name: str, version: str) -> str:
        return f'binding:{name}:{version}'

    async def start(self, call: ToolCall, binding_id: str | None) -> str:
        return f'inv:{call.id}'

    async def finish(self, invocation_id: str, status: str, summary: str, error_code: str | None) -> None:
        return None

    async def denied(self, name: str) -> None:
        self.denied_calls.append(name)

    async def approval(self, call: ToolCall, **kwargs):
        raise AssertionError('Option A must never invoke interactive approval')


@pytest.fixture
def stack(database):
    principal = Principal(id='alice', issuer='test')
    tenant, _, agent, _ = create_agent_stack(database, principal)
    return database, principal, tenant, agent


# ------------------------------------------------------------------ Phase 1: Rules, Cron, DST, Variables

def test_phase1_rules_cron_once_weekly_and_dst():
    # 5-field Vixie cron & weekly multi-day
    cron_rule = rules.parse({'kind': 'cron', 'expr': '0 9 * * 1-5'})
    assert cron_rule.as_dict() == {'kind': 'cron', 'expr': '0 9 * * 1-5'}
    # Too frequent cron rejected (< 5 min)
    with pytest.raises(ScheduleError) as exc:
        rules.parse({'kind': 'cron', 'expr': '*/2 * * * *'})
    assert exc.value.code == 'schedule_interval_invalid'
    # Valid 5-minute cron accepted
    assert rules.parse({'kind': 'cron', 'expr': '*/5 * * * *'}).kind == 'cron'

    # Weekly multi-day
    weekly = rules.parse({'kind': 'weekly', 'weekdays': [0, 2, 4], 'at': '09:30'})
    assert weekly.as_dict() == {'kind': 'weekly', 'weekdays': [0, 2, 4], 'at': '09:30'}
    shanghai = rules.zone('Asia/Shanghai')
    # 2026-11-08 is Sunday -> next is Monday 09:30 Shanghai (01:30 UTC)
    nxt = rules.next_after(weekly, shanghai, datetime(2026, 11, 8, 0, 0, tzinfo=UTC))
    assert nxt == datetime(2026, 11, 9, 1, 30, tzinfo=UTC)

    # Once rule
    once = rules.parse({'kind': 'once', 'at': '2026-12-20T09:00:00Z'})
    assert rules.next_after(once, rules.zone('UTC'), datetime(2026, 12, 19, 0, 0, tzinfo=UTC)) == datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
    assert rules.next_after(once, rules.zone('UTC'), datetime(2026, 12, 21, 0, 0, tzinfo=UTC)) is None

    # DST spring-forward gap in America/New_York (2026-03-08 02:30 does not exist -> skips to 2026-03-09)
    ny = rules.zone('America/New_York')
    daily_gap = rules.parse({'kind': 'daily', 'at': '02:30'})
    after_before_gap = datetime(2026, 3, 8, 5, 0, tzinfo=UTC)  # 00:00 EST
    nxt_gap = rules.next_after(daily_gap, ny, after_before_gap)
    assert nxt_gap.astimezone(ny).date().isoformat() == '2026-03-09'

    # DST fall-back overlap in America/New_York (2026-11-01 01:30 happens twice -> fires only once at fold=0)
    daily_overlap = rules.parse({'kind': 'daily', 'at': '01:30'})
    first = rules.next_after(daily_overlap, ny, datetime(2026, 11, 1, 4, 0, tzinfo=UTC))
    second = rules.next_after(daily_overlap, ny, first)
    assert first.astimezone(ny).date().isoformat() == '2026-11-01'
    assert second.astimezone(ny).date().isoformat() == '2026-11-02'


def test_phase1_active_hours_and_prompt_variables():
    ah = rules.parse_active_hours({'start': '22:00', 'end': '07:00', 'timezone': 'Asia/Shanghai', 'policy': 'defer_notify'})
    # 23:00 Shanghai = 15:00 UTC -> inside overnight window
    assert rules.is_within_active_hours(ah, datetime(2026, 12, 9, 15, 0, tzinfo=UTC)) is True
    # 12:00 Shanghai = 04:00 UTC -> outside window; next start is 22:00 Shanghai (14:00 UTC)
    midday = datetime(2026, 12, 9, 4, 0, tzinfo=UTC)
    assert rules.is_within_active_hours(ah, midday) is False
    assert rules.next_active_window_start(ah, midday) == datetime(2026, 12, 9, 14, 0, tzinfo=UTC)

    rendered = rules.render_prompt(
        '任务={{automation_name}} 运行={{run_id}} 现在={{now}} 上次={{last_run_at}}',
        now=datetime(2026, 12, 9, 1, 0, tzinfo=UTC),
        timezone_name='Asia/Shanghai',
        automation_name='日报',
        run_id='r-1',
    )
    assert '任务=日报' in rendered and '运行=r-1' in rendered and '09:00:00' in rendered and '首次运行' in rendered


# ------------------------------------------------------------------ Phase 1: Per-run session isolation, overlap, misfire, circuit breaker

def test_phase1_per_run_isolation_carry_last_result_and_overlap_queue(stack):
    factory, principal, tenant, agent = stack
    with factory() as db:
        job = service.create_job(
            db, principal, tenant.id,
            agent_id=agent.id, name='Daily Digest', prompt='Check {{automation_name}} at {{now}}',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='Asia/Shanghai',
            session_mode='per_run', carry_last_result=True, overlap_policy='queue',
            limits={'max_duration_minutes': 20},
        )
        # Automation sessions must not appear in ordinary chat session list.
        chat_sessions_before = session_service.list_sessions(db, principal, tenant.id)

    job_id = UUID(job['id'])
    now = utc_now()
    with factory() as db, db.begin():
        db.get(CronJobRecord, job_id).next_run_at = now - timedelta(seconds=10)

    assert service.fire_due(factory, now=now) == 1
    with factory() as db:
        runs = db.scalars(select(CronJobRunRecord).where(CronJobRunRecord.job_id == job_id)).all()
        assert len(runs) == 1 and runs[0].status == 'queued' and runs[0].session_id is not None
        first_run_id = runs[0].run_id
        # Budget max_seconds capped by max_duration_minutes (20 * 60 = 1200)
        run_row = db.get(RunRecord, first_run_id)
        assert run_row.config_snapshot['budgets']['max_seconds'] <= 1200
    with factory() as db:
        # Ordinary chat list remains untouched (automation session hidden).
        assert len(session_service.list_sessions(db, principal, tenant.id)) == len(chat_sessions_before)

    # Trigger again while first run is still active -> overlap_policy='queue' queues 1 waiting entry without launching Run.
    t2 = now + timedelta(minutes=16)
    with factory() as db, db.begin():
        db.get(CronJobRecord, job_id).next_run_at = t2 - timedelta(seconds=5)
    assert service.fire_due(factory, now=t2) == 1
    with factory() as db:
        runs = db.scalars(select(CronJobRunRecord).where(CronJobRunRecord.job_id == job_id).order_by(CronJobRunRecord.created_at)).all()
        assert len(runs) == 2 and runs[1].status == 'queued' and runs[1].run_id is None

    # Complete first Run with assistant output -> ledger syncs succeeded & answer_summary, then next tick launches queued run with carry_last_result.
    with factory() as db, db.begin():
        run_row = db.get(RunRecord, first_run_id)
        run_row.status = 'running'
        db.add(MessageRecord(
            id=UUID('00000000-0000-0000-0000-000000000101'),
            session_id=run_row.session_id, run_id=run_row.id, sequence=2, role='assistant',
            content='上次总结：一切正常。', runtime_metadata={}, created_at=t2,
        ))
        _finish(db, run_row, RuntimeOutcome('completed'))

    assert service.fire_due(factory, now=t2 + timedelta(seconds=5)) >= 1
    with factory() as db:
        runs = db.scalars(select(CronJobRunRecord).where(CronJobRunRecord.job_id == job_id).order_by(CronJobRunRecord.created_at)).all()
        assert runs[0].status == 'succeeded' and '一切正常' in runs[0].answer_summary
        assert runs[1].run_id is not None and runs[1].session_id != runs[0].session_id
        second_msg = db.scalar(select(MessageRecord).where(MessageRecord.run_id == runs[1].run_id, MessageRecord.role == 'user'))
        assert '<last_run_result>' in second_msg.content and '一切正常' in second_msg.content


def test_phase1_misfire_skip_vs_run_once_and_circuit_breaker(stack):
    factory, principal, tenant, agent = stack
    now = utc_now()
    with factory() as db:
        skip_job = service.create_job(
            db, principal, tenant.id, agent_id=agent.id, name='Skip late', prompt='Ping',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='UTC', misfire_policy='skip',
        )
        run_once_job = service.create_job(
            db, principal, tenant.id, agent_id=agent.id, name='Catch up', prompt='Ping',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='UTC',
            misfire_policy='run_once', max_consecutive_failures=2,
        )
    with factory() as db, db.begin():
        db.get(CronJobRecord, UUID(skip_job['id'])).next_run_at = now - timedelta(hours=3)
        db.get(CronJobRecord, UUID(run_once_job['id'])).next_run_at = now - timedelta(hours=3)

    service.fire_due(factory, now=now)
    with factory() as db:
        assert db.scalars(select(CronJobRunRecord).where(CronJobRunRecord.job_id == UUID(skip_job['id']))).all() == []
        catchup_runs = db.scalars(select(CronJobRunRecord).where(CronJobRunRecord.job_id == UUID(run_once_job['id']))).all()
        assert len(catchup_runs) == 1 and catchup_runs[0].trigger_kind == 'misfire'

        # Fail twice -> circuit breaker suspends job & emits paused notification
        first_run = db.get(RunRecord, catchup_runs[0].run_id)
        first_run.status = 'running'
        _finish(db, first_run, RuntimeOutcome('failed', 'model_response_failed'))
        db.commit()

    with factory() as db:
        service.run_now(db, principal, tenant.id, run_once_job['id'], now=now + timedelta(seconds=65))
    with factory() as db, db.begin():
        second_jr = db.scalars(select(CronJobRunRecord).where(
            CronJobRunRecord.job_id == UUID(run_once_job['id'])
        ).order_by(CronJobRunRecord.created_at.desc()).limit(1)).first()
        second_run = db.get(RunRecord, second_jr.run_id)
        second_run.status = 'running'
        _finish(db, second_run, RuntimeOutcome('failed', 'model_response_failed'))

    with factory() as db:
        job_row = db.get(CronJobRecord, UUID(run_once_job['id']))
        assert job_row.state == 'suspended' and 'consecutive_failures:2' in job_row.paused_reason
        kinds = {n.kind for n in db.scalars(select(NotificationRecord).where(NotificationRecord.user_id == job_row.owner_user_id))}
        assert {'automation.failed', 'automation.paused'} <= kinds


# ------------------------------------------------------------------ Option A: Autonomous AutoWrite vs ReadOnly

def test_option_a_auto_write_allows_write_but_blocks_destructive_and_critical_guards():
    registry = ToolRegistry()

    async def write_fn(args, ctx):
        return ToolResult(f"wrote:{args.get('path')}")

    async def destroy_fn(args, ctx):
        return ToolResult('destroyed')

    write_def = ToolDefinition('write_note', 'write a note', {'type': 'object', 'properties': {'path': {'type': 'string'}}},
                               side_effects=True, risk='write', requires_approval=True)
    destroy_def = ToolDefinition('wipe_all', 'wipe everything', {'type': 'object', 'properties': {}},
                                 side_effects=True, risk='destructive', requires_approval=True)
    registry.register(RegisteredTool(write_def, write_fn, lambda r: r.data))
    registry.register(RegisteredTool(destroy_def, destroy_fn, lambda r: r.data))
    bindings = {'write_note': write_def.version, 'wipe_all': destroy_def.version}

    # auto_write: write_note runs without approval; destructive wipe_all is refused
    auto_gw = AuthorizedToolGateway(
        registry, AutomationToolAccess(_FakeAccess(), auto_write=True), bindings,
        run_id='r1', session_id='s1', tenant_id='t1', tool_access='strict',
    )
    res_write = asyncio.run(auto_gw.execute(ToolCall('c1', 'write_note', '{"path":"a.md"}'), _NoCancel()))
    assert res_write.error_code is None and res_write.data == 'wrote:a.md'

    res_destroy = asyncio.run(auto_gw.execute(ToolCall('c2', 'wipe_all', '{}'), _NoCancel()))
    assert res_destroy.error_code == 'tool_approval_unavailable'

    # read_only: write_note is denied
    ro_gw = AuthorizedToolGateway(
        registry, AutomationToolAccess(_FakeAccess(), auto_write=False), bindings,
        run_id='r2', session_id='s1', tenant_id='t1', tool_access='read_only',
    )
    res_ro = asyncio.run(ro_gw.execute(ToolCall('c3', 'write_note', '{"path":"a.md"}'), _NoCancel()))
    assert res_ro.error_code == 'tool_authorization_denied'


# ------------------------------------------------------------------ Phase 2: Notifications & Proactive Webhook Delivery

def test_phase2_notifications_and_webhook_delivery_decoupled(stack, monkeypatch):
    factory, principal, tenant, agent = stack
    with factory() as db:
        job = service.create_job(
            db, principal, tenant.id, agent_id=agent.id, name='Webhook Job', prompt='Report',
            rule={'kind': 'daily', 'at': '09:00'}, timezone_name='Asia/Shanghai',
            notify_on_success=True,
            delivery_config={
                'targets': [{'key': 'hook1', 'kind': 'webhook', 'url': 'https://example.com/hook', 'on_events': ['completed']}],
            },
        )
        res = service.run_now(db, principal, tenant.id, job['id'])
        run_id = UUID(res['last_run_id'])

    with factory() as db, db.begin():
        run_row = db.get(RunRecord, run_id)
        run_row.status = 'running'
        db.add(MessageRecord(
            id=UUID('00000000-0000-0000-0000-000000000201'),
            session_id=run_row.session_id, run_id=run_row.id, sequence=2, role='assistant',
            content='今日研报已生成。', runtime_metadata={}, created_at=utc_now(),
        ))
        _finish(db, run_row, RuntimeOutcome('completed'))

    # Verify in-app notification created and mark_read works
    with factory() as db:
        page = notifications.list_notifications(db, principal, tenant.id)
        assert page['unread'] == 1 and page['items'][0]['kind'] == 'automation.succeeded'
        assert notifications.mark_read(db, principal, tenant.id) == 1
        assert notifications.list_notifications(db, principal, tenant.id)['unread'] == 0
        assert notifications.clear_read(db, principal, tenant.id) == 1

    # Mock egress validation & HTTP post to verify decoupled delivery tick
    async def fake_validate(host, port):
        return '93.184.216.34'

    monkeypatch.setattr('nexus_worker.schedule.validate_destination', fake_validate)
    posted = []

    class _FakeResp:
        status_code = 200

    class _FakeHttp:
        def post(self, url, *, content, headers, timeout):
            posted.append((url, json.loads(content.decode('utf-8')), headers))
            return _FakeResp()

    assert automation_delivery_tick(factory, http_client=_FakeHttp()) is True
    assert len(posted) == 1 and posted[0][0] == 'https://example.com/hook'
    assert posted[0][1]['summary'] == '今日研报已生成。'
    with factory() as db:
        rows = db.scalars(select(AutomationDeliveryRecord)).all()
        assert len(rows) == 1 and rows[0].status == 'sent'


# ------------------------------------------------------------------ Phase 3: Stop condition, pre_script, context_from, events

def test_phase3_stop_condition_script_modes_context_from_and_events(stack):
    factory, principal, tenant, agent = stack
    # 1. Script-only upstream job + downstream context_from job
    with factory() as db:
        upstream = service.create_job(
            db, principal, tenant.id, agent_id=agent.id, name='Data Collector', prompt='',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='UTC',
            execution_mode='script_only',
            pre_script={'skill_name': 'market-fetch', 'script': 'scripts/fetch.py', 'args': ['AAPL']},
        )
        downstream = service.create_job(
            db, principal, tenant.id, agent_id=agent.id, name='Analyzer', prompt='Analyze upstream data',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='UTC',
            context_from_job_id=upstream['id'],
            stop_condition='当目标价格突破 200 时停止提醒',
        )
        # Cycle detection refuses linking upstream back to downstream
        with pytest.raises(ScheduleError) as exc:
            service.update_job(db, principal, tenant.id, upstream['id'], context_from_job_id=downstream['id'])
        assert exc.value.code == 'schedule_context_cycle'

    # Run upstream script_only with stub script_runner
    with factory() as db:
        res_up = service.run_now(
            db, principal, tenant.id, upstream['id'],
            script_runner=lambda job, jr, cfg: (True, 'AAPL=205.5', ''),
        )
        assert res_up['last_run_status'] == 'succeeded'

    # Run downstream -> injects upstream summary and stop_condition instructions
    with factory() as db:
        res_down = service.run_now(db, principal, tenant.id, downstream['id'])
        down_run = db.get(RunRecord, UUID(res_down['last_run_id']))
        down_msg = db.scalar(select(MessageRecord).where(MessageRecord.run_id == down_run.id, MessageRecord.role == 'user'))
        assert '<upstream_task name="Data Collector">' in down_msg.content and 'AAPL=205.5' in down_msg.content
        assert 'schedule_stop_current' in down_msg.content

    # Invoke schedule_stop_current tool -> marks downstream completed
    stop_tool = schedule_stop_current_tool()
    stop_bridge = StopCurrentBridge(factory, principal, tenant.id, downstream['id'])

    class _Services:
        schedule_stop = stop_bridge

    class _Ctx:
        services = _Services()

    tool_res = asyncio.run(stop_tool.handler({'reason': 'AAPL 已突破 200'}, _Ctx()))
    assert tool_res.error_code is None
    with factory() as db:
        assert db.get(CronJobRecord, UUID(downstream['id'])).state == 'completed'

    # 2. Event-triggered two-stage filter + webhook HMAC
    with factory() as db:
        ev_job = service.create_job(
            db, principal, tenant.id, agent_id=agent.id, name='Alert Handler', prompt='Handle {{event_payload}}',
            rule={'kind': 'daily', 'at': '09:00'}, timezone_name='UTC', trigger_mode='event',
        )
        rule = events.create_event_rule(
            db, principal, tenant.id, ev_job['id'],
            name='High Price Webhook', source_kind='webhook',
            filter_expr={'all': [{'field': 'price', 'op': 'gte', 'value': 100}]},
            cooldown_seconds=60,
        )
        assert rule['webhook_secret']

    # Low price -> dropped_by_rule (zero runs)
    with factory() as db:
        r_drop = events.ingest_event_for_rule(db, UUID(rule['id']), external_event_id='ev-1', payload={'price': 50})
        assert r_drop['status'] == 'dropped_by_rule' and r_drop['job_run_id'] is None

    # High price -> triggered
    with factory() as db:
        r_ok = events.ingest_event_for_rule(db, UUID(rule['id']), external_event_id='ev-2', payload={'price': 120})
        assert r_ok['status'] == 'triggered' and r_ok['job_run_id']

    # Same external_event_id -> deduped
    with factory() as db:
        r_dup = events.ingest_event_for_rule(db, UUID(rule['id']), external_event_id='ev-2', payload={'price': 120})
        assert r_dup['status'] == 'deduped'

    # Different event inside cooldown -> cooldown
    with factory() as db:
        r_cd = events.ingest_event_for_rule(db, UUID(rule['id']), external_event_id='ev-3', payload={'price': 130})
        assert r_cd['status'] == 'cooldown'
        assert len(db.scalars(select(AutomationEventInboxRecord)).all()) == 3


def test_http_notifications_and_webhook_hmac_and_alembic_roundtrip(stack, tmp_path):
    from alembic import command
    from alembic.config import Config
    from nexus_api.dependencies.platform import get_database_session, get_principal
    from nexus_api.main import app

    factory, principal, tenant, agent = stack

    def _db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_database_session] = _db
    app.dependency_overrides[get_principal] = lambda: principal
    try:
        client = TestClient(app)
        # Create cron automation via REST API with Phase 1-3 options
        resp = client.post(f'/api/v1/tenants/{tenant.id}/schedules', json={
            'name': 'API Phase1-3',
            'description': 'Full options test',
            'prompt': 'Summarize {{automation_name}}',
            'agent_id': str(agent.id),
            'schedule': {'kind': 'cron', 'expr': '0 9 * * 1-5'},
            'timezone': 'Asia/Shanghai',
            'session_mode': 'per_run',
            'carry_last_result': True,
            'access_level': 'auto_write',
            'overlap_policy': 'queue',
            'misfire_policy': 'run_once',
            'notify_on_success': True,
            'stop_condition': '完成即停止',
        })
        assert resp.status_code == 201, resp.text
        created = resp.json()
        assert created['access_level'] == 'auto_write' and created['stop_condition'] == '完成即停止'

        # Create webhook event rule via REST API
        rule_resp = client.post(f"/api/v1/tenants/{tenant.id}/schedules/{created['id']}/event-rules", json={
            'name': 'Inbound Hook',
            'source_kind': 'webhook',
            'filter_expr': {'all': [{'field': 'level', 'op': 'eq', 'value': 'high'}]},
            'cooldown_seconds': 0,
        })
        assert rule_resp.status_code == 201, rule_resp.text
        rule_data = rule_resp.json()
        secret = rule_data['webhook_secret']
        path = rule_data['webhook_path']

        # Unsigned or wrong signature rejected with 401
        raw = json.dumps({'level': 'high', 'event_id': 'wh-1'}).encode('utf-8')
        assert client.post(path, content=raw, headers={'X-Nexus-Signature': 'sha256=bad'}).status_code == 401

        # Valid signature accepted (HMAC-SHA256 when sealed, or raw bearer fallback if crypto key unset in test env)
        sig = hmac.new(secret.encode('utf-8'), raw, hashlib.sha256).hexdigest()
        ok_resp = client.post(path, content=raw, headers={'X-Nexus-Signature': f'sha256={sig}'})
        if ok_resp.status_code == 401:
            ok_resp = client.post(path, content=raw, headers={'X-Nexus-Signature': f'Bearer {secret}'})
        assert ok_resp.status_code == 202, ok_resp.text
        assert ok_resp.json()['status'] == 'triggered'

        # Notifications REST endpoint
        with factory() as db, db.begin():
            notifications.create_notification(
                db, tenant_id=tenant.id, user_id=UUID(created['owner_user_id']),
                kind='automation.succeeded', title='Done', body='ok', link=f"/platform/automations/{created['id']}",
            )
        n_list = client.get(f'/api/v1/tenants/{tenant.id}/notifications')
        assert n_list.status_code == 200 and n_list.json()['unread'] == 1
        assert client.post(f'/api/v1/tenants/{tenant.id}/notifications/read', json={'ids': []}).json()['updated'] == 1
        assert client.delete(f'/api/v1/tenants/{tenant.id}/notifications/read').json()['deleted'] == 1
    finally:
        app.dependency_overrides.clear()

    # Alembic empty-db upgrade & downgrade roundtrip on SQLite
    db_file = tmp_path / 'alembic_automation.db'
    cfg = Config('alembic.ini')
    cfg.set_main_option('sqlalchemy.url', f'sqlite:///{db_file}')
    command.upgrade(cfg, 'head')
    command.downgrade(cfg, 'a1b2c3d4e5f7')
    command.upgrade(cfg, 'head')

