"""Tests for three-layer model_rate_limited resilience: retry/routing, shared cooldown/concurrency, durable deferral."""
from __future__ import annotations

import asyncio
from datetime import timedelta, timezone
import pytest
from sqlalchemy import select

from nexus_core.platform import RunStatus, utc_now
from nexus_core.runtime import (
    ExecutionBudget, ModelChunk, ModelMessage, ModelRequest, RunContext, RunRequest,
    RuntimeFault, RuntimeProgress, ToolCall, ToolResult,
)
from nexus_platform.persistence.models import (
    NativeRunStateRecord, OutboxRecord, RunEventRecord, RunRecord, SessionAdmissionRecord,
)
from nexus_platform.runs.cancellation import request_cancel
from nexus_platform.runs.session_ledger import begin_process
from nexus_runtimes.native.engine import CancellationToken, RunOrchestrator
from nexus_runtimes.native.engine.orchestrator import AttemptCounter
from nexus_runtimes.native.engine.turn import collect_response
from nexus_runtimes.native.models.cooldown import CooldownRegistry
from nexus_runtimes.native.models.embedding_retry import RetryEmbedder
from nexus_runtimes.native.models.errors import ModelFault
from nexus_runtimes.native.models.retry import RetryModel, compute_retry_delay
from nexus_runtimes.native.models.routing import RoutedModel
from nexus_worker.__main__ import run_once

from runtime_test_policy import budget as make_budget, policy as make_policy
from test_native_runtime import FakeModel, database, registry, stack  # noqa: F401


REQUEST = ModelRequest((ModelMessage('user', 'hello'),), (), 64)


class _SimpleStore:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []
        self.messages: list[ModelMessage] = []

    async def emit(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))

    async def message(self, message: ModelMessage):
        self.messages.append(message)
        return None

    async def save_progress(self, progress) -> None:
        return None


class _EmptyTools:
    async def definitions(self):
        return ()

    async def execute(self, call, token):
        raise AssertionError('unexpected tool call')


def test_routed_model_fails_over_immediately_on_oversized_retry_after():
    async def scenario():
        clock = [100.0]
        counts = [0, 0]
        observed: list[tuple[str, dict]] = []

        class SlowLimit:
            async def stream(self, request):
                counts[0] += 1
                raise ModelFault('model_rate_limited', retry_after=180)
                yield
            async def close(self): pass

        class HealthyFallback:
            async def stream(self, request):
                counts[1] += 1
                yield ModelChunk('text', text='from-fallback')
                yield ModelChunk('done', finish_reason='stop')
            async def close(self): pass

        routed = RoutedModel(
            [SlowLimit, HealthyFallback],
            max_retry_delay_seconds=5,
            clock=lambda: clock[0],
            keys=('profile:primary', 'profile:backup'),
        )
        model = RetryModel(routed, make_policy(max_retry_delay_seconds=5, retry_delay_seconds=0))
        async def obs(kind, payload):
            observed.append((kind, payload))
        model.bind_observer(obs)

        chunks = [c async for c in model.stream(REQUEST)]
        assert ''.join(c.text for c in chunks if c.kind == 'text') == 'from-fallback'
        assert counts == [1, 1]
        assert any(k == 'model.routed' and p['to_index'] == 1 and p['reason'] == 'model_rate_limited'
                   for k, p in observed)

        # Primary stays cooled down; spring-back must wait until cooldown expires.
        clock[0] += 50.0  # past nothing yet, still < 180
        chunks2 = [c async for c in model.stream(REQUEST)]
        assert ''.join(c.text for c in chunks2 if c.kind == 'text') == 'from-fallback'
        assert counts == [1, 2]

        # Even if spring_back window expires while primary is still cooling, do not probe cooled primary.
        routed.spring = 10
        clock[0] += 20.0  # total 70 < 180
        _ = [c async for c in model.stream(REQUEST)]
        assert counts == [1, 3]

        # Once primary cooldown expires, spring_back probes primary again.
        clock[0] += 120.0  # total 190 > 180
        _ = [c async for c in model.stream(REQUEST)]
        assert counts == [2, 4]
        await model.close()

    asyncio.run(scenario())


def test_embedding_rate_limit_retries_and_clears_shared_cooldown():
    async def scenario():
        cooldowns = CooldownRegistry()
        calls: list[list[str]] = []

        class RateLimitedEmbedder:
            async def embed(self, texts):
                calls.append(list(texts))
                if len(calls) == 1:
                    raise ModelFault('model_rate_limited', retry_after=0.01)
                return [[1.0] for _ in texts]

            async def close(self):
                pass

        embedder = RetryEmbedder(
            RateLimitedEmbedder(),
            make_policy(model_retries=2, retry_delay_seconds=0,
                        rate_limit_retry_delay_seconds=0, rate_limit_jitter_ratio=0),
            cooldowns=cooldowns,
            key='profile:embedding',
        )
        assert await embedder.embed(['hello']) == [[1.0]]
        assert len(calls) == 2
        assert cooldowns.remaining('profile:embedding') == 0
        await embedder.close()

    asyncio.run(scenario())


def test_embedding_skips_route_still_in_shared_cooldown():
    async def scenario():
        cooldowns = CooldownRegistry()
        cooldowns.record_rate_limit('profile:embedding', retry_after=30)
        calls = 0

        class CountingEmbedder:
            async def embed(self, texts):
                nonlocal calls
                calls += 1
                return [[1.0] for _ in texts]

            async def close(self):
                pass

        embedder = RetryEmbedder(
            CountingEmbedder(), make_policy(model_retries=0, retry_delay_seconds=0),
            cooldowns=cooldowns, key='profile:embedding',
        )
        with pytest.raises(RuntimeFault, match='model_rate_limited'):
            await embedder.embed(['hello'])
        assert calls == 0

    asyncio.run(scenario())


def test_all_routes_oversized_retry_after_blocks_recovery_without_shortening():
    async def scenario():
        counts = [0, 0]

        class SlowA:
            async def stream(self, request):
                counts[0] += 1
                raise ModelFault('model_rate_limited', retry_after=90)
                yield
            async def close(self): pass

        class SlowB:
            async def stream(self, request):
                counts[1] += 1
                raise ModelFault('model_rate_limited', retry_after=80)
                yield
            async def close(self): pass

        routed = RoutedModel([SlowA, SlowB], max_retry_delay_seconds=5)
        model = RetryModel(routed, make_policy(max_retry_delay_seconds=5, retry_delay_seconds=0))
        with pytest.raises(RuntimeFault) as fault:
            _ = [c async for c in model.stream(REQUEST)]
        assert fault.value.code == 'model_rate_limited'
        assert fault.value.recovery_blocked is True
        assert counts == [1, 1]
        await model.close()

    asyncio.run(scenario())


def test_rate_limit_dedicated_retries_jitter_and_explicit_zero_disable(monkeypatch):
    from nexus_runtimes.native.models import retry as retry_mod

    # 1. Local backoff applies symmetric jitter, while explicit Retry-After is never shortened.
    low = compute_retry_delay(ModelFault('model_rate_limited'), 10.0, 60.0, jitter_ratio=0.25, rng=lambda a, b: a)
    high = compute_retry_delay(ModelFault('model_rate_limited'), 10.0, 60.0, jitter_ratio=0.25, rng=lambda a, b: b)
    exact = compute_retry_delay(ModelFault('model_rate_limited', retry_after=7.5), 10.0, 60.0, jitter_ratio=0.25, rng=lambda a, b: a)
    assert low == pytest.approx(7.5)
    assert high == pytest.approx(12.5)
    assert exact == pytest.approx(7.5)

    waits: list[float] = []
    async def fake_sleep(delay):
        waits.append(delay)
    monkeypatch.setattr(retry_mod.asyncio, 'sleep', fake_sleep)

    async def scenario():
        # 2. Default model_retries=2 recovers from 4 consecutive 429s using dedicated rate_limit_retries=6.
        calls = 0
        class Flaky429:
            async def stream(self, request):
                nonlocal calls
                calls += 1
                if calls <= 4:
                    raise ModelFault('model_rate_limited')
                yield ModelChunk('text', text='recovered')
                yield ModelChunk('done', finish_reason='stop')
            async def close(self): pass

        observed = []
        model = RetryModel(Flaky429(), make_policy(model_retries=2), rng=lambda a, b: (a + b) / 2)
        async def obs(kind, payload):
            observed.append((kind, payload))
        model.bind_observer(obs)
        chunks = [c async for c in model.stream(REQUEST)]
        assert ''.join(c.text for c in chunks if c.kind == 'text') == 'recovered'
        assert calls == 5
        assert waits == [2.0, 4.0, 8.0, 16.0]
        assert len([1 for k, p in observed if k == 'model.retrying' and p['reason'] == 'model_rate_limited']) == 4

        # 3. Explicit model_retries=0 disables rate-limit retries too.
        calls = 0
        disabled = RetryModel(Flaky429(), make_policy(model_retries=0, retry_delay_seconds=0))
        with pytest.raises(RuntimeFault) as fault:
            _ = [c async for c in disabled.stream(REQUEST)]
        assert fault.value.code == 'model_rate_limited' and calls == 1

    asyncio.run(scenario())


def test_backoff_wait_is_decoupled_from_per_attempt_model_timeout():
    async def scenario():
        calls = 0

        class SlowAfterBackoff:
            async def stream(self, request):
                nonlocal calls
                calls += 1
                if calls == 1:
                    # Wait exceeds per-attempt timeout (0.08s), but each real attempt is fast (0.03s).
                    raise ModelFault('model_rate_limited', retry_after=0.12)
                await asyncio.sleep(0.03)
                yield ModelChunk('text', text='ok-after-wait')
                yield ModelChunk('done', finish_reason='stop')
            async def close(self): pass

        store = _SimpleStore()
        token = CancellationToken()
        model = RetryModel(SlowAfterBackoff(), make_policy(max_retry_delay_seconds=5))
        response = await collect_response(model, REQUEST, token, store, turn=1, timeout=0.08)
        assert response.text == 'ok-after-wait' and calls == 2

        # Cancellation still interrupts an in-flight backoff sleep immediately.
        class LongWait:
            async def stream(self, request):
                raise ModelFault('model_rate_limited', retry_after=30)
                yield
            async def close(self): pass

        cancel_token = CancellationToken()
        waiting = RetryModel(LongWait(), make_policy(max_retry_delay_seconds=60))
        async def stopper():
            await asyncio.sleep(0.02)
            cancel_token.cancel()
        stop_task = asyncio.create_task(stopper())
        with pytest.raises(RuntimeFault) as cancelled:
            await collect_response(waiting, REQUEST, cancel_token, store, turn=1, timeout=1.0)
        await stop_task
        assert cancelled.value.code == 'cancelled'

    asyncio.run(scenario())


def test_attempt_counter_grants_bounded_rate_limit_allowance():
    async def scenario():
        store = _SimpleStore()
        calls = 0

        class FourLimitThenOk:
            async def stream(self, request):
                nonlocal calls
                calls += 1
                if calls <= 4:
                    raise ModelFault('model_rate_limited')
                yield ModelChunk('text', text='done')
                yield ModelChunk('done', finish_reason='stop')
            async def close(self): pass

        # max_rounds=1, model_retries=1 => base limit=2, but bounded rate_limit_extra allows recovering 4 x 429.
        policy = make_policy(model_retries=1, retry_delay_seconds=0)
        model = RetryModel(FourLimitThenOk(), policy)
        orchestrator = RunOrchestrator(model, _EmptyTools(), store, policy=policy)
        outcome = await orchestrator.run(
            RunRequest('run-1', (ModelMessage('user', 'hi'),), ExecutionBudget(max_rounds=1)),
            RunContext(token=CancellationToken(), progress=RuntimeProgress()),
        )
        assert outcome.status == 'completed'
        assert calls == 5
        attempt_events = [p for k, p in store.events if k == 'model.attempt']
        assert len(attempt_events) == 5

        # Explicit max_model_attempts is never exceeded even on 429.
        calls = 0
        store2 = _SimpleStore()
        model2 = RetryModel(FourLimitThenOk(), policy)
        orchestrator2 = RunOrchestrator(model2, _EmptyTools(), store2, policy=policy)
        outcome2 = await orchestrator2.run(
            RunRequest('run-2', (ModelMessage('user', 'hi'),), make_budget(max_rounds=1, max_model_attempts=2)),
            RunContext(token=CancellationToken(), progress=RuntimeProgress()),
        )
        assert outcome2.status == 'failed' and outcome2.error_code == 'budget_exhausted'
        assert outcome2.error_details == {'reason': 'max_model_attempts', 'used': 2, 'limit': 2}
        assert calls == 2

    asyncio.run(scenario())


def test_shared_cooldown_and_aimd_adaptive_concurrency_across_runs():
    async def scenario():
        clock = [100.0]
        registry_cd = CooldownRegistry(clock=lambda: clock[0])
        counts = {'primary': 0, 'backup': 0}

        class RateLimitedPrimary:
            async def stream(self, request):
                counts['primary'] += 1
                raise ModelFault('model_rate_limited', retry_after=30)
                yield
            async def close(self): pass

        class BackupModel:
            async def stream(self, request):
                counts['backup'] += 1
                yield ModelChunk('text', text='backup-ok')
                yield ModelChunk('done', finish_reason='stop')
            async def close(self): pass

        # Run A hits primary 429 and falls back; Run B shares the registry and skips primary completely.
        run_a = RetryModel(
            RoutedModel([RateLimitedPrimary, BackupModel], keys=('profile:p1', 'profile:p2'),
                        cooldowns=registry_cd, clock=lambda: clock[0]),
            make_policy(retry_delay_seconds=0),
        )
        run_b = RetryModel(
            RoutedModel([RateLimitedPrimary, BackupModel], keys=('profile:p1', 'profile:p2'),
                        cooldowns=registry_cd, clock=lambda: clock[0]),
            make_policy(retry_delay_seconds=0),
        )
        assert [c async for c in run_a.stream(REQUEST)][0].text == 'backup-ok'
        assert [c async for c in run_b.stream(REQUEST)][0].text == 'backup-ok'
        assert counts == {'primary': 1, 'backup': 2}

        # AIMD: after 429, adaptive_limit is clamped to 1 and relaxes 1 -> 2 -> 4 -> 0 on successes.
        assert registry_cd.adaptive_limit('profile:p1') == 1
        registry_cd.clear('profile:p1')
        assert registry_cd.adaptive_limit('profile:p1') == 2
        registry_cd.clear('profile:p1')
        assert registry_cd.adaptive_limit('profile:p1') == 4
        registry_cd.clear('profile:p1')
        assert registry_cd.adaptive_limit('profile:p1') == 0

    asyncio.run(scenario())


def test_concurrency_saturation_routes_second_request_to_idle_fallback():
    async def scenario():
        registry_cd = CooldownRegistry()
        primary_started = asyncio.Event()
        release_primary = asyncio.Event()
        seen: list[str] = []

        class SlowPrimary:
            async def stream(self, request):
                seen.append('primary')
                primary_started.set()
                await release_primary.wait()
                yield ModelChunk('text', text='p')
                yield ModelChunk('done', finish_reason='stop')
            async def close(self): pass

        class FastFallback:
            async def stream(self, request):
                seen.append('fallback')
                yield ModelChunk('text', text='f')
                yield ModelChunk('done', finish_reason='stop')
            async def close(self): pass

        def make_route():
            return RoutedModel(
                [SlowPrimary, FastFallback],
                keys=('profile:primary', 'profile:backup'),
                cooldowns=registry_cd,
                route_limits=((1, 0.0), (0, 0.0)),
            )

        r1, r2 = make_route(), make_route()
        async def run_one(m):
            return ''.join([c.text async for c in m.stream(REQUEST) if c.kind == 'text'])

        t1 = asyncio.create_task(run_one(r1))
        await primary_started.wait()
        # While primary holds its single concurrency slot, r2 routes immediately to fallback.
        t2 = asyncio.create_task(run_one(r2))
        assert await asyncio.wait_for(t2, timeout=1.0) == 'f'
        release_primary.set()
        assert await asyncio.wait_for(t1, timeout=1.0) == 'p'
        assert seen == ['primary', 'fallback']

    asyncio.run(scenario())


def test_durable_rate_limit_deferral_suspends_and_resumes_without_replaying_tools(database):
    _, _, session, run, _ = stack(database, ['echo'])
    with database() as db, db.begin():
        epoch1 = begin_process(db, instance_id='worker-1', now=utc_now())

    tool_calls: list[dict] = []
    def echo(args, context):
        tool_calls.append(args)
        return ToolResult('tool-ran-once')

    # First run: turn 1 runs the tool cleanly; turn 2 exhausts rate limits (oversized retry_after=15 within defer cap).
    class FirstPassModel:
        def __init__(self):
            self.calls = 0
        async def stream(self, request):
            self.calls += 1
            if self.calls == 1:
                yield ModelChunk('tool_call', tool_call=ToolCall('call-1', 'echo', '{"text":"once"}'))
                yield ModelChunk('done', finish_reason='tool_calls')
                return
            raise ModelFault('model_rate_limited', retry_after=15)
        async def close(self): pass

    first_model = RetryModel(FirstPassModel(), make_policy(max_retry_delay_seconds=5, retry_delay_seconds=0))
    run_once(
        database, 'worker-1',
        ledger_epoch=epoch1,
        model_factory=lambda _: first_model,
        registry_factory=lambda _: registry(echo),
    )

    with database() as db:
        row = db.get(RunRecord, run.id)
        native_state = db.get(NativeRunStateRecord, run.id)
        task = db.scalar(select(OutboxRecord).where(OutboxRecord.run_id == run.id, OutboxRecord.message_type == 'run.execute'))
        admission = db.scalar(select(SessionAdmissionRecord).where(SessionAdmissionRecord.run_id == run.id))
        events = list(db.scalars(select(RunEventRecord).where(RunEventRecord.run_id == run.id).order_by(RunEventRecord.sequence)))
        assert row.status == RunStatus.QUEUED.value
        assert row.ended_at is None
        assert row.error_code is None
        assert native_state.progress['turns'] == 1  # turn 2 rolled back cleanly
        assert native_state.progress['state']['rate_limit_deferrals'] == 1
        assert task.completed_at is None and task.lease_owner is None
        available_at = task.available_at if task.available_at.tzinfo else task.available_at.replace(tzinfo=timezone.utc)
        assert available_at > utc_now()
        assert admission.status == 'queued' and admission.owner_epoch is None
        event_types = [e.event_type for e in events]
        assert 'run.rate_limit_deferred' in event_types and 'run.queued' in event_types
        # Make task claimable immediately to simulate cooldown expiration.
        task.available_at = utc_now() - timedelta(seconds=1)
        db.commit()

    assert tool_calls == [{'text': 'once'}]

    # Second run (on a new worker/epoch): resumes from turn 2, sees prior tool output, finishes cleanly.
    with database() as db, db.begin():
        epoch2 = begin_process(db, instance_id='worker-2', now=utc_now())
    resumed_requests: list[ModelRequest] = []
    class ResumedModel:
        async def stream(self, request):
            resumed_requests.append(request)
            yield ModelChunk('text', text='final-answer-after-deferral')
            yield ModelChunk('done', finish_reason='stop')
        async def close(self): pass

    run_once(
        database, 'worker-2',
        ledger_epoch=epoch2,
        model_factory=lambda _: ResumedModel(),
        registry_factory=lambda _: registry(echo),
    )

    with database() as db:
        row = db.get(RunRecord, run.id)
        native_state = db.get(NativeRunStateRecord, run.id)
        assert row.status == RunStatus.COMPLETED.value
        assert row.error_code is None
        assert native_state.progress['turns'] == 2
    # Tool executed strictly once across the pause/resume boundary.
    assert tool_calls == [{'text': 'once'}]
    assert resumed_requests and any(m.role == 'tool' and 'tool-ran-once' in m.content for m in resumed_requests[0].messages)


def test_durable_deferral_respects_max_deferrals_and_allows_cancellation(database):
    principal, tenant, _, run, _ = stack(database)

    class AlwaysLongLimit:
        async def stream(self, request):
            raise ModelFault('model_rate_limited', retry_after=15)
            yield
        async def close(self): pass

    # First pass defers the Run to queued.
    run_once(database, 'worker-1', model_factory=lambda _: RetryModel(
        AlwaysLongLimit(), make_policy(max_retry_delay_seconds=5, retry_delay_seconds=0)))
    with database() as db:
        assert db.get(RunRecord, run.id).status == RunStatus.QUEUED.value

    # User cancels while deferred in queued state -> immediately cancelled, Outbox closed.
    with database() as db:
        cancelled = request_cancel(db, principal, tenant.id, run.id)
        assert cancelled.status == RunStatus.CANCELLED.value
    with database() as db:
        task = db.scalar(select(OutboxRecord).where(OutboxRecord.run_id == run.id, OutboxRecord.message_type == 'run.execute'))
        assert task.completed_at is not None

    # Separate Run where vendor Retry-After exceeds rate_limit_max_defer_seconds (300s) fails explicitly.
    _, _, _, run2, _ = stack(database)
    class HugeLimit:
        async def stream(self, request):
            raise ModelFault('model_rate_limited', retry_after=600)
            yield
        async def close(self): pass

    run_once(database, 'worker-1', model_factory=lambda _: RetryModel(
        HugeLimit(), make_policy(max_retry_delay_seconds=5, retry_delay_seconds=0)))
    with database() as db:
        row2 = db.get(RunRecord, run2.id)
        assert row2.status == RunStatus.FAILED.value
        assert row2.error_code == 'model_rate_limited'
