"""Explain terminal failures without guessing budget sources or leaking provider text."""
import asyncio
import pytest
from sqlalchemy import select
from test_platform import database  # noqa: F401
from test_native_runtime import stack, FakeModel, call, registry, run_row
from nexus_core.runtime import ExecutionBudget, ModelChunk, RuntimeFault, RuntimeOutcome, RuntimeProgress, ToolResult
from nexus_core.runtime.failures import failure_message, safe_failure_details
from nexus_platform.persistence.models import RunEventRecord, RunRecord
from nexus_platform.runs.runtime_policy import baseline, resolve
from nexus_platform.runs.completion import _finish
from nexus_runtimes.native.engine.orchestrator import AttemptCounter
from nexus_api.schemas.platform import RunView
from nexus_worker.__main__ import run_once


def test_default_is_ten_minutes_and_explicit_legacy_values_still_win():
    assert ExecutionBudget().max_seconds == baseline()['budgets']['max_seconds'] == 600
    policy = {'defaults': baseline(), 'hard_limits': {}}
    assert resolve({}, policy)['max_seconds'] == 600
    assert resolve({'max_seconds': 120}, policy)['max_seconds'] == 120


def test_only_controlled_diagnostics_cross_boundaries():
    secret = 'sk-private-provider-error'
    fault = RuntimeFault('budget_exhausted', details={'reason': 'max_errors', 'used': 4, 'limit': 4,
                                                    'raw_exception': secret, 'provider_key': secret})
    assert fault.details == {'reason': 'max_errors', 'used': 4, 'limit': 4}
    assert safe_failure_details({'reason': secret, 'used': float('inf'), 'limit': True}) == {}
    assert safe_failure_details({'used': 10 ** 1000}) == {}
    assert secret not in failure_message('budget_exhausted', fault.details)
    assert '没有保存具体预算项' in failure_message('budget_exhausted')
    assert '没有保存具体中断来源' in failure_message('interrupted')


def test_round_failure_is_persisted_in_api_and_terminal_event(database):
    _, _, _, run, _ = stack(database, budgets={'max_rounds': 1, 'max_tokens': 0})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[call('todo')]]))
    row = run_row(database, run.id)
    assert row.error_code == 'budget_exhausted'
    assert row.error_details == {'reason': 'max_rounds', 'used': 1, 'limit': 1}
    assert '模型回合数' in row.error_message
    view = RunView.model_validate(row, from_attributes=True)
    assert view.error_details == row.error_details
    with database() as db:
        event = db.scalar(select(RunEventRecord).where(RunEventRecord.run_id == run.id,
                                                       RunEventRecord.event_type == 'run.failed'))
        assert event.payload['error_details'] == row.error_details
        assert event.payload['error_message'] == row.error_message


def test_cumulative_tool_errors_explain_actual_limit(database):
    _, _, _, run, _ = stack(database, ['echo'], budgets={'max_tokens': 0})
    async def flaky(args, context):
        if args['text'].startswith('ok-'):
            return ToolResult('ok')
        return ToolResult('private provider body', error_code='tool_timeout')
    # Intersperse successes so per-tool consecutive failure guard (5) does not fire before cumulative max_errors (10).
    turns = [
        [call('echo', f'{{"text":"fail-{i}"}}') for i in range(4)] + [call('echo', '{"text":"ok-1"}')],
        [call('echo', f'{{"text":"fail-{i}"}}') for i in range(4, 8)] + [call('echo', '{"text":"ok-2"}')],
        [call('echo', f'{{"text":"fail-{i}"}}') for i in range(8, 10)],
    ]
    run_once(database, 'worker', model_factory=lambda _: FakeModel(turns), registry_factory=lambda _: registry(flaky))
    row = run_row(database, run.id)
    assert row.error_details == {'reason': 'max_errors', 'used': 10, 'limit': 10}
    assert '累计工具错误数' in row.error_message
    assert 'private provider body' not in row.error_message


def test_followup_message_continues_cleanly_after_max_errors_stop(database):
    from nexus_platform.persistence.models import SessionAdmissionRecord
    from nexus_platform.runs.service import create_run

    principal, tenant, session, run1, _ = stack(database, ['echo'], budgets={'max_tokens': 0})

    async def flaky(args, context):
        if args['text'].startswith('ok-'):
            return ToolResult('ok')
        return ToolResult('err', error_code='tool_timeout')

    turns1 = [
        [call('echo', f'{{"text":"fail-{i}"}}') for i in range(4)] + [call('echo', '{"text":"ok-1"}')],
        [call('echo', f'{{"text":"fail-{i}"}}') for i in range(4, 8)] + [call('echo', '{"text":"ok-2"}')],
        [call('echo', '{"text":"fail-8"}'), call('echo', '{"text":"fail-9"}'), call('echo', '{"text":"unrun"}')],
    ]
    run_once(database, 'worker', model_factory=lambda _: FakeModel(turns1), registry_factory=lambda _: registry(flaky))
    first = run_row(database, run1.id)
    assert first.status == 'failed' and first.error_details == {'reason': 'max_errors', 'used': 10, 'limit': 10}
    with database() as db:
        admission = db.scalar(select(SessionAdmissionRecord).where(SessionAdmissionRecord.run_id == run1.id))
        assert admission is None or admission.status == 'terminal'
    with database() as db:
        run2, _ = create_run(db, principal, tenant.id, session.id, message='继续处理', idempotency_key='after-max-errors')

    seen = []

    class RecordingModel(FakeModel):
        async def stream(self, request):
            seen.append(request)
            async for chunk in super().stream(request):
                yield chunk

    run_once(database, 'worker',
             model_factory=lambda _: RecordingModel([[ModelChunk('text', text='好的，已继续处理。')]]),
             registry_factory=lambda _: registry(flaky))
    second = run_row(database, run2.id)
    assert second.status == 'completed' and second.error_code is None
    assert seen and any(m.role == 'tool' and m.content.startswith('Not executed:') for m in seen[0].messages)
    assert not any('interrupted: outcome unknown' in m.content for m in seen[0].messages)


def test_active_time_exhaustion_is_not_reported_as_model_timeout(database):
    _, _, _, run, _ = stack(database, budgets={'max_seconds': 1, 'max_tokens': 0})
    async def hanging():
        await asyncio.sleep(5)
        yield ModelChunk('text', text='late')
    run_once(database, 'worker', model_factory=lambda _: FakeModel([hanging]))
    row = run_row(database, run.id)
    assert row.error_code == 'budget_exhausted'
    assert row.error_details['reason'] == 'max_seconds'
    assert row.error_details['used'] >= row.error_details['limit'] == 1
    assert '活跃执行时长' in row.error_message and '分钟' in row.error_message


def test_model_timeout_preserves_its_independent_seconds_limit(database):
    _, _, _, run, _ = stack(database, budgets={'model_timeout_seconds': 1, 'max_tokens': 0})
    async def hanging():
        await asyncio.sleep(5)
        yield ModelChunk('text', text='late')
    run_once(database, 'worker', model_factory=lambda _: FakeModel([hanging]))
    row = run_row(database, run.id)
    assert row.error_code == 'model_timeout'
    assert row.error_details == {'reason': 'model_timeout', 'limit': 1}
    assert '1 秒' in row.error_message


def test_total_token_overshoot_is_recorded_as_tokens(database):
    _, _, _, run, _ = stack(database, budgets={'max_tokens': 10000})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[
        ModelChunk('text', text='done'), ModelChunk('usage', total_tokens=20000)]]))
    row = run_row(database, run.id)
    assert row.error_details == {'reason': 'max_tokens', 'used': 20000, 'limit': 10000}


def test_insufficient_request_allowance_is_not_invented_as_token_overshoot(database):
    _, _, _, run, _ = stack(database, budgets={'max_tokens': 1})
    model = FakeModel([])
    run_once(database, 'worker', model_factory=lambda _: model)
    row = run_row(database, run.id)
    assert row.error_details['reason'] in ('request_tokens', 'input_tokens')
    assert row.error_details['used'] > row.error_details['limit']
    assert model.requests == []


def test_request_attempt_limit_has_precise_counters():
    class Store:
        async def emit(self, *args):
            raise AssertionError('no extra request may be issued')
    counter = AttemptCounter(RuntimeProgress(model_attempts=2), Store(), 2)
    with pytest.raises(RuntimeFault) as caught:
        asyncio.run(counter.begin_attempt())
    assert caught.value.code == 'budget_exhausted'
    assert caught.value.details == {'reason': 'max_model_attempts', 'used': 2, 'limit': 2}


@pytest.mark.parametrize('reason,word', [('worker_shutdown', '正在关闭'), ('worker_lease_lost', '执行租约'),
                                        ('worker_monitor_failed', '监测失败')])
def test_interruptions_persist_specific_causes(database, reason, word):
    _, _, _, run, _ = stack(database)
    with database() as db, db.begin():
        row = db.get(RunRecord, run.id)
        row.status = 'running'
        _finish(db, row, RuntimeOutcome('interrupted', 'interrupted', error_details={'reason': reason}))
    row = run_row(database, run.id)
    assert row.status == 'interrupted'
    assert word in row.error_message
    assert row.error_details == {'reason': reason}


def test_worker_shutdown_is_not_misreported_as_user_cancel(database):
    import threading
    stopped = threading.Event()
    _, _, _, run, _ = stack(database, budgets={'max_tokens': 0})
    async def pending():
        stopped.set()
        await asyncio.sleep(5)
        yield ModelChunk('text', text='late')
    run_once(database, 'worker', stopped=stopped, model_factory=lambda _: FakeModel([pending]))
    row = run_row(database, run.id)
    assert row.status == 'interrupted'
    assert row.error_details == {'reason': 'worker_shutdown'}


def test_unrelated_operation_timeout_does_not_claim_run_budget_exhaustion(database, monkeypatch):
    from nexus_runtimes.native.context.assembler import ContextAssembler
    async def timed_out(self, *args, **kwargs):
        raise TimeoutError('private database message')
    monkeypatch.setattr(ContextAssembler, 'compact', timed_out)
    _, _, _, run, _ = stack(database, budgets={'max_seconds': 600, 'max_tokens': 0})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([]))
    row = run_row(database, run.id)
    assert row.error_code == 'runtime_timeout'
    assert '未触发 Run 活跃时长上限' in row.error_message
    assert 'private database message' not in row.error_message


def test_provider_timeout_does_not_invent_waiting_the_full_configured_model_timeout(database):
    async def provider_timeout():
        raise TimeoutError('private provider message')
        yield ModelChunk('text', text='unreachable')
    _, _, _, run, _ = stack(database, budgets={'model_timeout_seconds': 60, 'max_tokens': 0})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([provider_timeout]))
    row = run_row(database, run.id)
    assert row.error_code == 'model_timeout'
    assert row.error_details == {}
    assert '超过 60 秒' not in row.error_message


def test_internal_failure_logs_locations_without_leaking_exception_text(database, caplog):
    async def broken():
        raise ValueError('secret-provider-body-sk-private')
        yield ModelChunk('text', text='unreachable')
    _, _, _, run, _ = stack(database, budgets={'max_tokens': 0})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([broken]))
    row = run_row(database, run.id)
    assert row.error_code == 'runtime_error'
    assert '内部错误' in row.error_message
    assert str(run.id) in caplog.text and 'ValueError' in caplog.text
    assert 'secret-provider-body-sk-private' not in caplog.text


def test_codex_disconnect_preserves_only_fixed_diagnostics():
    details = {'reason': 'codex_process_exited', 'phase': 'initialize', 'exit_code': -9, 'diagnostic': 'permission'}
    assert safe_failure_details({**details, 'stderr': 'private'}) == details
    assert safe_failure_details({**details, 'reason': 'worker_shutdown'}) == {'reason': 'worker_shutdown'}
    for invalid in (True, 1.2, -(2**31) - 1, 2**32, 'secret'):
        assert safe_failure_details({
            **details, 'phase': 'private', 'exit_code': invalid, 'diagnostic': 'unknown'
        }) == {'reason': 'codex_process_exited'}
    assert '退出码 -9' in failure_message('interrupted', details)


def test_codex_capability_reasons_are_diagnosable():
    """部署声明缺失或 CLI 配置被拒绝时保留原因并给出可操作文案。"""
    expected = {
        'codex_custom_mode_disabled': 'custom_mode',
        'codex_skills_not_verified': 'isolated_skills',
        'codex_prompt_profile': 'prompt_profile',
        'codex_prompt_resource': 'prompt_profile',
        'codex_global_agents': 'AGENTS.md',
        'codex_skill_isolation': '技能',
    }
    for reason, hint in expected.items():
        details = {'reason': reason}
        assert safe_failure_details(details) == details
        message = failure_message('runtime_capability_unavailable', details)
        assert hint in message
