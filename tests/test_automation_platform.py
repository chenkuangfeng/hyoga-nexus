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


def test_automation_session_readonly_and_conversation_metadata(stack):
    from nexus_api.dependencies.platform import get_database_session, get_principal
    from nexus_api.main import app
    from nexus_platform.errors import Conflict
    from nexus_platform.sessions import actions as session_actions

    factory, principal, tenant, agent = stack
    with factory() as db:
        job = service.create_job(
            db, principal, tenant.id, agent_id=agent.id,
            name='Readonly Check', prompt='Hello', rule={'kind': 'interval', 'every_minutes': 15},
            timezone_name='UTC', session_mode='persistent',
        )
        run_res = service.run_now(db, principal, tenant.id, job['id'])
        session_id = UUID(run_res['session_id'])

    def _db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_database_session] = _db
    app.dependency_overrides[get_principal] = lambda: principal
    try:
        client = TestClient(app)
        # Normal session listing omits automation sessions.
        listed = client.get(f'/api/v1/tenants/{tenant.id}/sessions')
        assert listed.status_code == 200
        assert all(item['id'] != str(session_id) for item in listed.json())

        # Conversation history directly returns session metadata including agent_id and kind.
        conv = client.get(f'/api/v1/tenants/{tenant.id}/sessions/{session_id}/messages')
        assert conv.status_code == 200, conv.text
        body = conv.json()
        assert body['session']['id'] == str(session_id)
        assert body['session']['agent_id'] == str(agent.id)
        assert body['session']['kind'] == 'automation'

        # Interactive Run submission to an automation session is rejected as read-only.
        post_run = client.post(
            f'/api/v1/tenants/{tenant.id}/sessions/{session_id}/runs',
            json={'message': 'Try to reply'},
            headers={'Idempotency-Key': 'interactive-on-automation'},
        )
        assert post_run.status_code == 409, post_run.text
    finally:
        app.dependency_overrides.clear()

    # Fork and rewind are also rejected on automation sessions.
    with factory() as db:
        msg_id = db.scalar(select(MessageRecord.id).where(MessageRecord.session_id == session_id).limit(1))
        assert msg_id is not None
    with factory() as db:
        with pytest.raises(Conflict):
            session_actions.fork_at_message(db, principal, tenant.id, session_id, msg_id)
    with factory() as db:
        with pytest.raises(Conflict):
            session_actions.rewind_to_message(db, principal, tenant.id, session_id, msg_id)


def test_im_connectors_send_file_all_five_platforms(monkeypatch):
    import asyncio
    import httpx
    from nexus_connectors.common.extended import Bot
    from nexus_connectors.wechat.ilink import ILinkClient
    from nexus_connectors.wecom.client import HttpWeComApi

    # 1. WeCom self-built app (wecom_app): upload_media + message/send
    wecom_calls: list[tuple[str, str, dict | None]] = []

    def wecom_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == '/cgi-bin/gettoken':
            return httpx.Response(200, json={'errcode': 0, 'access_token': 'tok-1', 'expires_in': 7200})
        if path == '/cgi-bin/media/upload':
            wecom_calls.append(('upload', request.url.params.get('type', ''), None))
            return httpx.Response(200, json={'errcode': 0, 'media_id': 'MEDIA-123'})
        if path == '/cgi-bin/message/send':
            wecom_calls.append(('send', '', json.loads(request.content.decode('utf-8'))))
            return httpx.Response(200, json={'errcode': 0})
        return httpx.Response(404)

    api = HttpWeComApi(transport=httpx.MockTransport(wecom_handler))
    api.send_file('corp', 'sec', '10001', 'alice', 'chart.png', b'\x89PNG\r\n', 'image/png')
    api.send_file('corp', 'sec', '10001', 'alice', 'report.pdf', b'%PDF-1.4', 'application/pdf')
    assert wecom_calls[0] == ('upload', 'image', None)
    assert wecom_calls[1][2]['msgtype'] == 'image' and wecom_calls[1][2]['image']['media_id'] == 'MEDIA-123'
    assert wecom_calls[2] == ('upload', 'file', None)
    assert wecom_calls[3][2]['msgtype'] == 'file' and wecom_calls[3][2]['file']['media_id'] == 'MEDIA-123'

    # 2. WeChat iLink (wechat): getuploadurl + CDN AES upload + sendmessage
    ilink_calls: list[tuple[str, dict | None]] = []

    async def ilink_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith('/ilink/bot/getuploadurl'):
            payload = json.loads(request.content.decode('utf-8'))
            ilink_calls.append(('getuploadurl', payload))
            return httpx.Response(200, json={'ret': 0, 'upload_param': 'UP-PARAM'})
        if 'novac2c.cdn.weixin.qq.com/c2c/upload' in url:
            ilink_calls.append(('cdn_upload', {'len': len(request.content)}))
            return httpx.Response(200, headers={'x-encrypted-param': 'DL-PARAM'})
        if url.endswith('/ilink/bot/sendmessage'):
            payload = json.loads(request.content.decode('utf-8'))
            ilink_calls.append(('sendmessage', payload))
            return httpx.Response(200, json={'ret': 0})
        return httpx.Response(404)

    ilink = ILinkClient('bot-tok', transport=httpx.MockTransport(ilink_handler))
    asyncio.run(ilink.send_file('wx-u1', 'summary.pdf', b'hello-pdf', 'application/pdf', 'ctx-tok'))
    asyncio.run(ilink.send_file('wx-u1', 'pic.png', b'png-bytes', 'image/png', ''))
    assert ilink_calls[0][0] == 'getuploadurl' and ilink_calls[0][1]['media_type'] == 3
    assert ilink_calls[2][1]['msg']['item_list'][0]['type'] == 4
    assert ilink_calls[2][1]['msg']['item_list'][0]['file_item']['file_name'] == 'summary.pdf'
    assert ilink_calls[3][1]['media_type'] == 1
    assert ilink_calls[5][1]['msg']['item_list'][0]['type'] == 2

    # 3-5. QQ, Feishu, DingTalk via Bot.send_file (mock safe_request)
    bot_calls: list[tuple[str, str, dict]] = []

    async def fake_safe_request(_client, method, url, **kwargs):
        bot_calls.append((method, url, kwargs))
        if url.endswith('/app/getAppAccessToken'):
            return {'access_token': 'qq-tok'}
        if url.endswith('/files') and 'api.bot.qq.com' in url:
            return {'file_info': 'qq-file-info'}
        if url.endswith('/oauth2/accessToken'):
            return {'accessToken': 'dt-tok'}
        if 'oapi.dingtalk.com/media/upload' in url:
            return {'media_id': 'dt-media-1'}
        if url.endswith('/tenant_access_token/internal'):
            return {'tenant_access_token': 'fs-tok'}
        if url.endswith('/open-apis/im/v1/images'):
            return {'data': {'image_key': 'fs-img-1'}}
        if url.endswith('/open-apis/im/v1/files'):
            return {'data': {'file_key': 'fs-file-1'}}
        return {'code': 0}

    monkeypatch.setattr('nexus_connectors.common.extended.safe_request', fake_safe_request)
    monkeypatch.setattr('nexus_connectors.common.bots.request', fake_safe_request)

    # QQ proactive text omits msg_id when context is empty, and send_file sends msg_type=7
    qq_bot = Bot('qq', {'app_id': 'qq-app', 'app_secret': 'qq-sec'})
    asyncio.run(qq_bot.send_text('openid-1', 'hello', ''))
    qq_text_call = [c for c in bot_calls if '/v2/users/openid-1/messages' in c[1]][-1]
    assert 'msg_id' not in qq_text_call[2]['json']
    asyncio.run(qq_bot.send_file('openid-1', 'chart.png', b'png', 'image/png'))
    qq_upload = [c for c in bot_calls if '/v2/users/openid-1/files' in c[1]][-1]
    qq_media_msg = [c for c in bot_calls if '/v2/users/openid-1/messages' in c[1]][-1]
    assert qq_upload[2]['json']['file_type'] == 1
    assert qq_media_msg[2]['json']['msg_type'] == 7 and qq_media_msg[2]['json']['media']['file_info'] == 'qq-file-info'

    # Feishu image + pdf file
    fs_bot = Bot('feishu', {'app_id': 'fs-app', 'app_secret': 'fs-sec'})
    asyncio.run(fs_bot.send_file('ou_1', 'chart.png', b'png', 'image/png'))
    asyncio.run(fs_bot.send_file('ou_1', 'brief.pdf', b'%PDF', 'application/pdf'))
    fs_msgs = [c for c in bot_calls if '/open-apis/im/v1/messages' in c[1]]
    assert fs_msgs[-2][2]['json']['msg_type'] == 'image'
    assert fs_msgs[-1][2]['json']['msg_type'] == 'file'

    # DingTalk file + image
    dt_bot = Bot('dingtalk', {'app_id': 'dt-app', 'app_secret': 'dt-sec'})
    asyncio.run(dt_bot.send_file('staff-1', 'data.xlsx', b'xlsx-bytes', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
    dt_msg = [c for c in bot_calls if 'oToMessages/batchSend' in c[1]][-1]
    assert dt_msg[2]['json']['msgKey'] == 'sampleFile'
    assert json.loads(dt_msg[2]['json']['msgParam'])['mediaId'] == 'dt-media-1'


def test_automation_delivery_im_with_artifacts_and_wechat(stack, tmp_path):
    from nexus_core.platform import new_id, utc_now
    from nexus_worker import schedule as worker_schedule
    from nexus_platform.persistence.models import (
        AgentChannelRecord, ArtifactRecord, RunRecord, SessionRecord, UserIdentityRecord,
    )
    from nexus_platform.persistence.models.channel import ChannelDeliveryRecord
    from nexus_platform.persistence.models.wecom import WeComCorpRecord
    from nexus_platform.schedule import delivery

    factory, principal, tenant, agent = stack
    art_root = tmp_path / 'artifacts'
    art_root.mkdir()
    small_file = art_root / 'report.csv'
    small_file.write_bytes(b'col1,col2\n1,2\n')
    big_file = art_root / 'huge.bin'
    big_file.write_bytes(b'x' * (25 * 1024 * 1024))

    with factory() as db, db.begin():
        user_id = db.scalar(select(SessionRecord.owner_user_id).limit(1))
        if user_id is None:
            from nexus_platform.identity.service import resolve_user
            user_id = resolve_user(db, principal).id

        # Configure WeCom corp + identity + wecom_app channel, and personal WeChat channel
        from nexus_platform.channels import service as channel_svc
        db.add(WeComCorpRecord(tenant_id=tenant.id, corp_id='ww-corp-1', updated_at=utc_now()))
        db.add(UserIdentityRecord(
            id=new_id(), user_id=user_id, provider='wecom', scope='ww-corp-1',
            external_id='wecom-u1', created_at=utc_now(),
        ))
        ch_wecom = AgentChannelRecord(
            id=new_id(), tenant_id=tenant.id, agent_id=agent.id, kind='wecom_app',
            name='企业微信', owner_user_id=user_id,
            status='active', personal_binding=False, created_at=utc_now(), updated_at=utc_now(),
        )
        channel_svc.store_config(ch_wecom, {'corp_id': 'ww-corp-1', 'agent_secret': 'sec', 'corp_agent_id': '100001'})
        ch_wechat = AgentChannelRecord(
            id=new_id(), tenant_id=tenant.id, agent_id=agent.id, kind='wechat',
            name='我的微信', owner_user_id=user_id, bound_external_id='wx-owner-1',
            status='active', personal_binding=True, created_at=utc_now(), updated_at=utc_now(),
        )
        channel_svc.store_config(ch_wechat, {'bot_token': 'wx-tok'})
        db.add_all([ch_wecom, ch_wechat])
        db.flush()

        # Seed a prior WeChat ChannelDeliveryRecord so reply_context is resolved
        prev_sess = SessionRecord(
            id=new_id(), tenant_id=tenant.id, owner_user_id=user_id, agent_id=agent.id,
            runtime_type='native', kind='chat', title='prev', status='active',
            created_at=utc_now(), updated_at=utc_now(),
        )
        prev_run = RunRecord(
            id=new_id(), tenant_id=tenant.id, session_id=prev_sess.id, principal_id=user_id,
            status='completed', idempotency_key='prev-wx', request_hash='h1', config_snapshot={},
            created_at=utc_now(),
        )
        db.add(prev_sess)
        db.flush()
        db.add(prev_run)
        db.flush()
        db.add(ChannelDeliveryRecord(
            run_id=prev_run.id, channel_id=ch_wechat.id, conversation='wx-owner-1',
            recipient='wx-owner-1', reply_context='wx-ctx-99', status='sent',
            created_at=utc_now(), updated_at=utc_now(),
        ))

        # Create job + run + artifacts
        job = CronJobRecord(
            id=new_id(), tenant_id=tenant.id, owner_user_id=user_id, agent_id=agent.id,
            name='Daily Report', prompt='make report', rule={'kind': 'interval', 'every_minutes': 30},
            timezone='UTC', state='active', session_mode='per_run',
            delivery_config=delivery.validate_delivery_config({
                'targets': [
                    {'key': 'im-wecom', 'kind': 'im_channel', 'channel_id': str(ch_wecom.id),
                     'recipient_mode': 'owner', 'send_attachments': True, 'on_events': ['completed']},
                    {'key': 'im-wechat', 'kind': 'im_channel', 'channel_id': str(ch_wechat.id),
                     'recipient_mode': 'owner', 'send_attachments': True, 'on_events': ['completed']},
                ]
            }),
            created_at=utc_now(), updated_at=utc_now(),
        )
        run = RunRecord(
            id=new_id(), tenant_id=tenant.id, session_id=prev_sess.id, principal_id=user_id,
            status='completed', idempotency_key='auto-art-run', request_hash='h2', config_snapshot={},
            created_at=utc_now(),
        )
        jr = CronJobRunRecord(
            id=new_id(), job_id=job.id, tenant_id=tenant.id, owner_user_id=user_id,
            scheduled_at=utc_now(), trigger_kind='schedule', status='succeeded',
            session_id=prev_sess.id, run_id=run.id, answer_summary='报表已生成',
            created_at=utc_now(),
        )
        db.add(job)
        db.add(run)
        db.flush()
        db.add(jr)
        db.flush()
        db.add_all([
            ArtifactRecord(
                id=new_id(), tenant_id=tenant.id, session_id=prev_sess.id, run_id=run.id,
                owner_user_id=user_id, name='report.csv', path='report.csv', storage_key='report.csv',
                size=small_file.stat().st_size, sha256='a' * 64, mime='text/csv', created_at=utc_now(),
            ),
            ArtifactRecord(
                id=new_id(), tenant_id=tenant.id, session_id=prev_sess.id, run_id=run.id,
                owner_user_id=user_id, name='huge.bin', path='huge.bin', storage_key='huge.bin',
                size=big_file.stat().st_size, sha256='b' * 64, mime='application/octet-stream', created_at=utc_now(),
            ),
        ])
        db.flush()
        queued = delivery.enqueue_deliveries(db, job, jr, event_kind='completed', summary_text='报表已生成')
        assert len(queued) == 2
        assert len(queued[0].payload['artifacts']) == 2

    wecom_sent: list[tuple[str, str, str]] = []
    wx_sent: list[tuple[str, str, str]] = []

    class FakeWeCom:
        def send_text(self, _c, _s, _a, userid, text):
            wecom_sent.append(('text', userid, text))

        def send_file(self, _c, _s, _a, userid, filename, data, _mime):
            wecom_sent.append(('file', userid, f'{filename}:{len(data)}'))

    class FakeILink:
        async def send_text(self, to_user_id, text, context_token=''):
            wx_sent.append(('text', f'{to_user_id}:{context_token}', text))

        async def send_file(self, to_user_id, filename, data, _mime, context_token=''):
            wx_sent.append(('file', f'{to_user_id}:{context_token}', f'{filename}:{len(data)}'))

    assert worker_schedule.automation_delivery_tick(
        factory,
        wecom=FakeWeCom(),
        ilink=lambda _creds: FakeILink(),
        artifacts_root=art_root,
    ) is True

    assert wecom_sent[0][0] == 'text' and wecom_sent[0][1] == 'wecom-u1' and 'huge.bin' in wecom_sent[0][2]
    assert wecom_sent[1] == ('file', 'wecom-u1', f'report.csv:{small_file.stat().st_size}')
    assert wx_sent[0][0] == 'text' and wx_sent[0][1] == 'wx-owner-1:wx-ctx-99'
    assert wx_sent[1] == ('file', 'wx-owner-1:wx-ctx-99', f'report.csv:{small_file.stat().st_size}')
    with factory() as db:
        statuses = db.scalars(select(AutomationDeliveryRecord.status)).all()
        assert statuses == ['sent', 'sent']


# ------------------------------------------------------------------ Run status sync race & reconciliation

def test_run_now_syncs_when_worker_starts_or_finishes_before_link_commits(stack, monkeypatch):
    """Worker claiming/starting or finishing a Run before _launch_job_run links run_id must not leave it queued."""
    factory, principal, tenant, agent = stack
    import nexus_platform.runs.compatibility as compat

    with factory() as db:
        job_start = service.create_job(
            db, principal, tenant.id,
            agent_id=agent.id, name='Race Start', prompt='Check status',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='UTC',
        )
        job_finish = service.create_job(
            db, principal, tenant.id,
            agent_id=agent.id, name='Race Fast Finish', prompt='Check fast finish',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='UTC',
            max_runs=1, notify_on_success=True,
        )

    orig_create_run = compat.create_run

    # Case 1: worker transitions Run to running & calls sync_run_started BEFORE _launch_job_run links jr.run_id.
    def create_then_worker_starts(*args, **kwargs):
        run, replayed = orig_create_run(*args, **kwargs)
        with factory() as worker_db, worker_db.begin():
            run_row = worker_db.get(RunRecord, run.id)
            run_row.status = 'running'
            run_row.started_at = utc_now()
            service.sync_run_started(worker_db, run_row.id, now=run_row.started_at)
        return run, replayed

    monkeypatch.setattr(compat, 'create_run', create_then_worker_starts)
    with factory() as db:
        detail = service.run_now(db, principal, tenant.id, job_start['id'])
    assert detail['triggered_run']['status'] == 'running'
    assert detail['last_run_status'] == 'running'
    assert detail['active_run_status'] == 'running'

    # Case 2: worker finishes Run completely BEFORE _launch_job_run links jr.run_id (and max_runs=1 still completes).
    def create_then_worker_completes(*args, **kwargs):
        run, replayed = orig_create_run(*args, **kwargs)
        with factory() as worker_db, worker_db.begin():
            run_row = worker_db.get(RunRecord, run.id)
            run_row.status = 'running'
            run_row.started_at = utc_now()
            service.sync_run_started(worker_db, run_row.id, now=run_row.started_at)
            worker_db.add(MessageRecord(
                id=UUID('00000000-0000-0000-0000-000000000202'),
                session_id=run_row.session_id, run_id=run_row.id, sequence=2, role='assistant',
                content='快速完成结论', runtime_metadata={}, created_at=utc_now(),
            ))
            _finish(worker_db, run_row, RuntimeOutcome('completed'))
        return run, replayed

    monkeypatch.setattr(compat, 'create_run', create_then_worker_completes)
    with factory() as db:
        detail = service.run_now(db, principal, tenant.id, job_finish['id'])
    assert detail['triggered_run']['status'] == 'succeeded'
    assert detail['triggered_run']['answer'] == '快速完成结论'
    assert detail['last_run_status'] == 'succeeded'
    assert detail['active_run_status'] == ''
    assert detail['state'] == 'completed'
    # Idempotency: reading list/detail must not emit duplicate notifications.
    with factory() as db:
        items, total = service.list_runs_paged(db, principal, tenant.id, job_finish['id'])
        assert total == 1 and items[0]['status'] == 'succeeded'
        notifs = db.scalars(select(NotificationRecord).where(
            NotificationRecord.source_id == detail['triggered_run']['id']
        )).all()
        assert len(notifs) == 1


def test_read_reconciles_lagging_queued_ledger_and_cancel_syncs_queued_run(stack):
    """Reading job/runs heals lagging queued rows, and cancelling a queued run marks cron_job_runs cancelled."""
    factory, principal, tenant, agent = stack
    with factory() as db:
        job = service.create_job(
            db, principal, tenant.id,
            agent_id=agent.id, name='Reconcile & Cancel', prompt='Ping',
            rule={'kind': 'interval', 'every_minutes': 15}, timezone_name='UTC',
        )
    with factory() as db:
        res = service.run_now(db, principal, tenant.id, job['id'])
    jr_id = UUID(res['triggered_run']['id'])
    run_id = UUID(res['triggered_run']['run_id'])

    # Simulate a lagging row where RunRecord already moved to running while CronJobRunRecord stayed queued.
    with factory() as db, db.begin():
        run_row = db.get(RunRecord, run_id)
        run_row.status = 'running'
        run_row.started_at = utc_now()

    with factory() as db:
        detail = service.get_job(db, principal, tenant.id, job['id'])
        assert detail['active_run_status'] == 'running'
        assert detail['last_run_status'] == 'running'
        items, _ = service.list_runs_paged(db, principal, tenant.id, job['id'])
        assert items[0]['status'] == 'running'

    # Complete it so we can launch a second queued run and test cancelling a queued automation run.
    with factory() as db, db.begin():
        run_row = db.get(RunRecord, run_id)
        _finish(db, run_row, RuntimeOutcome('completed'))
    with factory() as db:
        res2 = service.run_now(db, principal, tenant.id, job['id'], now=utc_now() + timedelta(seconds=65))
    jr2_id = res2['triggered_run']['id']
    assert res2['triggered_run']['status'] == 'queued'

    with factory() as db:
        cancelled = service.cancel_job_run(db, principal, tenant.id, jr2_id)
    assert cancelled['status'] == 'cancelled'
    with factory() as db:
        detail2 = service.get_job(db, principal, tenant.id, job['id'])
        assert detail2['active_run_status'] == ''
        assert detail2['last_run_status'] == 'cancelled'



