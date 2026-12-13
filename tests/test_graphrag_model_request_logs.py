"""GraphRAG completion tracing remains visible in the worker's default log format."""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from nexus_core.runtime import ModelChunk, RuntimeFault
from nexus_runtimes.native.models.errors import ModelFault
from nexus_worker import knowledge_index
from runtime_test_policy import policy


class _Lease:
    def reveal_for_call(self):
        return 'test-key'


def _install_model(monkeypatch, model, *, model_name='graph-model'):
    call = SimpleNamespace(
        model_name=model_name,
        options={'protocol': 'openai_chat_completions'},
        lease=_Lease(),
    )
    monkeypatch.setattr('nexus_platform.models.provider_settings.owner_model_call',
                        lambda *args, **kwargs: call)
    monkeypatch.setattr('nexus_runtimes.native.models.factory.create_model', lambda **kwargs: model)


def _complete():
    return asyncio.run(knowledge_index.knowledge_completer(
        None, uuid4(), uuid4(), uuid4(), 'knowledge.graphrag', 'system-secret', 'user-secret', 64))


def test_completion_logs_started_and_completed_without_prompt_content(monkeypatch, caplog):
    class Model:
        async def stream(self, request):
            yield ModelChunk('reasoning', text='plan')
            yield ModelChunk('text', text='answer')
            yield ModelChunk('done', finish_reason='stop')

        async def close(self):
            pass

    _install_model(monkeypatch, Model())

    with caplog.at_level('INFO', logger='nexus_worker.knowledge_index'):
        assert _complete() == 'answer'

    started = next(record for record in caplog.records
                   if record.getMessage().startswith('GraphRAG model request started '))
    completed = next(record for record in caplog.records
                     if record.getMessage().startswith('GraphRAG model request completed '))
    assert started.request_id == completed.request_id
    assert len(started.request_id) == 12
    assert started.model == completed.model == 'graph-model'
    assert started.purpose == completed.purpose == 'knowledge.graphrag'
    assert completed.finish_reason == 'stop'
    assert completed.text_chars == len('answer')
    assert completed.reasoning_chars == len('plan')
    assert completed.retries == 0
    assert completed.elapsed_ms >= 0
    assert f'request_id={started.request_id}' in started.getMessage()
    assert 'model=graph-model' in started.getMessage()
    assert 'elapsed_ms=' in completed.getMessage()
    assert 'system-secret' not in started.getMessage() + completed.getMessage()
    assert 'user-secret' not in started.getMessage() + completed.getMessage()


def test_completion_logs_retry_attempts_and_links_them(monkeypatch, caplog):
    calls = []

    class Model:
        async def stream(self, request):
            calls.append(request)
            if len(calls) == 1:
                raise ModelFault('model_rate_limited')
            yield ModelChunk('text', text='ok')
            yield ModelChunk('done', finish_reason='stop')

        async def close(self):
            pass

    _install_model(monkeypatch, Model())
    monkeypatch.setattr(knowledge_index, '_background_policy',
                        lambda: policy(model_retries=1, rate_limit_retries=1, retry_delay_seconds=0))

    with caplog.at_level('INFO', logger='nexus_worker.knowledge_index'):
        assert _complete() == 'ok'

    retrying = next(record for record in caplog.records
                    if record.getMessage().startswith('GraphRAG model retrying '))
    completed = next(record for record in caplog.records
                     if record.getMessage().startswith('GraphRAG model request completed '))
    assert len(calls) == 2
    assert retrying.request_id == completed.request_id
    assert retrying.reason == 'model_rate_limited'
    assert retrying.attempt == 1
    assert retrying.max_retries == 1
    assert completed.retries == 1
    assert 'reason=model_rate_limited' in retrying.getMessage()
    assert 'attempt=1/1' in retrying.getMessage()


def test_completion_logs_failed_request(monkeypatch, caplog):
    class Model:
        async def stream(self, request):
            raise ModelFault('model_provider_unavailable')
            yield

        async def close(self):
            pass

    _install_model(monkeypatch, Model())
    monkeypatch.setattr(knowledge_index, '_background_policy',
                        lambda: policy(model_retries=0, retry_delay_seconds=0))

    with caplog.at_level('INFO', logger='nexus_worker.knowledge_index'):
        with pytest.raises(RuntimeFault, match='model_provider_unavailable'):
            _complete()

    failed = next(record for record in caplog.records
                  if record.getMessage().startswith('GraphRAG model request failed '))
    assert failed.error == 'ModelFault'
    assert failed.retries == 0
    assert failed.elapsed_ms >= 0
    assert 'error=ModelFault' in failed.getMessage()
    assert 'retries=0' in failed.getMessage()
