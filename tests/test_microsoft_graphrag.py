"""Exercise the actual Microsoft index, LanceDB lookup and source table mappings."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from nexus_platform.knowledge.graph import config as graph_config
from nexus_platform.knowledge.graph import microsoft


def test_snapshot_requires_full_source_authorization():
    build = SimpleNamespace(version_ids=['a', 'b'])
    kb = SimpleNamespace(indexing={'graph': True}, settings={'graph': {'mode': microsoft.MODE}})
    assert microsoft.authorized(build, {'a', 'b', 'c'}, kb)
    assert not microsoft.authorized(build, {'a'}, kb)
    kb.indexing.clear()
    assert not microsoft.authorized(build, {'a', 'b'}, kb)


def test_overview_reads_only_required_native_tables(tmp_path, monkeypatch):
    from pandas import DataFrame

    frames = {
        'entities': DataFrame([
            {'id': 'e1', 'title': 'A', 'type': 'organization', 'description': 'A', 'degree': 1},
            {'id': 'e2', 'title': 'B', 'type': 'organization', 'description': 'B', 'degree': 1},
        ]),
        'relationships': DataFrame([
            {'id': 'r1', 'source': 'A', 'target': 'B', 'description': 'A depends on B', 'weight': 9},
        ]),
        'community_reports': DataFrame([
            {'id': 'c1', 'level': 0, 'title': 'AB', 'summary': 'A and B'},
        ]),
    }
    reads: list[str] = []

    def table(path, name):
        reads.append(name)
        return frames[name]

    monkeypatch.setattr(microsoft, '_table', table)
    graph = microsoft.browse(tmp_path, [], 1, 10)
    assert {entity.name for entity in graph.entities} == {'A', 'B'}
    assert set(reads) == {'entities', 'relationships', 'community_reports'}

    reads.clear()
    microsoft.browse(tmp_path, ['A'], 1, 10)
    assert set(reads) == {'entities', 'relationships'}


def test_graphrag_language_comes_from_deployment_config(deployment_config):
    from uuid import uuid4

    settings = {'graph': {'mode': microsoft.MODE, 'model_id': str(uuid4())}}
    assert graph_config.parse(settings, require_available=False).language == 'Chinese'

    deployment_config("[knowledge]\ngraph_language = 'English'\n")
    settings['graph']['language'] = 'Chinese'
    assert graph_config.parse(settings, require_available=False).language == 'English'


def test_completion_failure_keeps_sanitized_reason():
    from nexus_core.runtime import RuntimeFault
    from nexus_platform.errors import NotFound

    assert microsoft._failure_reason(RuntimeFault('model_rate_limited')) == 'model_rate_limited'
    assert microsoft._failure_reason(NotFound('Model credential unavailable')) == (
        'not_found: Model credential unavailable'
    )
    assert microsoft._failure_reason(ValueError('bad output')) == 'ValueError'


def test_completion_records_empty_structured_response():
    from pydantic import BaseModel

    from nexus_core.runtime import RuntimeFault

    class Report(BaseModel):
        title: str

    async def empty(*_):
        return ''

    async def run():
        errors: list[str] = []
        token = microsoft._models.set((empty, None, None, errors))
        try:
            completion = microsoft.Completion(tokenizer=None, cache=None, cache_key_creator=None)
            with pytest.raises(RuntimeFault, match='model_empty_response'):
                await completion.completion_async(messages='prompt', response_format=Report)
            assert errors == ['model_empty_response']
        finally:
            microsoft._models.reset(token)

    asyncio.run(run())


def test_completion_latches_the_first_failure():
    from nexus_core.runtime import RuntimeFault

    calls = []

    async def failing(*_):
        calls.append('call')
        raise RuntimeFault('model_output_exhausted')

    async def run():
        errors: list[str] = []
        fatal = {'reason': None}
        models_token = microsoft._models.set((failing, None, None, errors))
        fatal_token = microsoft._fatal.set(fatal)
        try:
            completion = microsoft.Completion(tokenizer=None, cache=None, cache_key_creator=None)
            with pytest.raises(RuntimeFault, match='model_output_exhausted'):
                await completion.completion_async(messages='first')
            with pytest.raises(RuntimeFault, match='model_output_exhausted'):
                await completion.completion_async(messages='second')
            assert calls == ['call']
            assert errors == ['model_output_exhausted']
        finally:
            microsoft._fatal.reset(fatal_token)
            microsoft._models.reset(models_token)

    asyncio.run(run())


def test_output_exhaustion_is_a_permanent_build_configuration_error():
    from nexus_platform.errors import InvalidConfiguration

    with pytest.raises(InvalidConfiguration, match='非推理模型'):
        microsoft._raise_build_errors(['model_output_exhausted'])
    with pytest.raises(RuntimeError, match=r'\(model_rate_limited\)'):
        microsoft._raise_build_errors(['model_rate_limited'])


@pytest.mark.skipif(not microsoft.available(), reason='install the graphrag extra to inspect native prompts')
def test_chinese_prompts_override_native_english_output(tmp_path):
    config = microsoft._config(tmp_path, 3, ['organization'], 'json', 'Chinese')
    extraction = Path(config.extract_graph.prompt).read_text(encoding='utf-8')
    summary = Path(config.summarize_descriptions.prompt).read_text(encoding='utf-8')
    graph_report = Path(config.community_reports.graph_prompt).read_text(encoding='utf-8')
    text_report = Path(config.community_reports.text_prompt).read_text(encoding='utf-8')
    assert 'Return output in Simplified Chinese' in extraction
    assert 'Write every entity_description and relationship_description' in extraction
    assert 'Write the final description in Simplified Chinese' in summary
    assert 'Write every human-readable field in Simplified Chinese' in graph_report
    assert 'Write every human-readable field in Simplified Chinese' in text_report

    english = microsoft._config(tmp_path / 'english', 3, ['organization'], 'json', 'English')
    assert english.extract_graph.prompt is None
    assert english.summarize_descriptions.prompt is None
    assert english.community_reports.graph_prompt is None


@pytest.mark.skipif(not microsoft.available(), reason='install the graphrag extra to run the native pipeline')
def test_native_build_local_context_and_browse(tmp_path):
    async def complete(system, prompt):
        if 'schema' in system:
            return json.dumps({
                'title': 'Authentication', 'summary': 'A depends on B', 'rating': 5,
                'rating_explanation': 'Explains the dependency',
                'findings': [{'summary': 'Dependency', 'explanation': 'A depends on B.'}],
            })
        if 'MANY entities' in prompt:
            return '<|COMPLETE|>'
        if '("entity"' in prompt.lower() or 'entity_types' in prompt:
            return ('("entity"<|>A<|>ORGANIZATION<|>A consumes B)##'
                    '("entity"<|>B<|>ORGANIZATION<|>B authenticates A)##'
                    '("relationship"<|>A<|>B<|>A depends on B<|>9)<|COMPLETE|>')
        return 'A depends on B.'

    async def embed(texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    text = 'A depends on B for authentication.'
    counts = asyncio.run(microsoft.build(tmp_path / 'index', [('chunk', 'version', text)], complete, embed,
                                         ['organization']))
    assert counts == {'entities': 2, 'relationships': 1, 'communities': 1, 'dimension': 3}
    result, passages = microsoft.context(tmp_path / 'index', 'Who depends on B?', [0.1, 0.2, 0.3], 3)
    assert 'A depends on B' in result
    assert [(p['document_id'], p['text']) for p in passages] == [('version', text)]
    graph = microsoft.browse(tmp_path / 'index', ['B'], 1, 10)
    assert {entity.name for entity in graph.entities} == {'A', 'B'}
    assert len(graph.relations) == 1
    documents = {'version': {'document_id': 'doc', 'document_name': 'A.md'}}
    entities = microsoft.browse_table(tmp_path / 'index', 'entities', '', 0, 10, documents)
    assert entities['total'] == 2
    relations = microsoft.browse_table(tmp_path / 'index', 'relations', '', 0, 10, documents)
    assert relations['total'] == 1 and relations['items'][0]['source_count'] >= 1
    segments = microsoft.browse_table(tmp_path / 'index', 'segments', '', 0, 10, documents)
    assert segments['total'] == 1 and segments['items'][0]['document_name'] == 'A.md'
    communities = microsoft.browse_table(tmp_path / 'index', 'communities', '', 0, 10, documents)
    assert communities['total'] == 1 and communities['items'][0]['size'] >= 1


def test_document_mode_rejects_mixed_strategies(monkeypatch):
    from uuid import uuid4

    from nexus_platform.knowledge import service

    monkeypatch.setattr(service.graph_config.capabilities, 'require_available', lambda *_: None)
    with pytest.raises(ValueError, match='exclusive with RAG and Wiki'):
        service._check_settings(
            None, uuid4(), kb_type='document', indexing={'graph': True, 'keyword': True},
            vector_store_id=None, storage_backend_id=None, embedding_model_id=uuid4(), chunk_size=512,
            chunk_overlap=64, settings={'graph': {'mode': microsoft.MODE, 'model_id': str(uuid4())}},
        )



@pytest.mark.skipif(not microsoft.available(), reason='Microsoft GraphRAG is unavailable on this Python version')
def test_rate_limit_is_retained_as_build_diagnostic(tmp_path):
    from nexus_core.runtime import RuntimeFault

    async def rejected(*_):
        raise RuntimeFault('model_rate_limited')

    async def embed(texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    with pytest.raises(RuntimeError, match='model_rate_limited'):
        asyncio.run(microsoft.build(tmp_path / 'rate-limited', [('c', 'v', 'A depends on B.')], rejected, embed,
                                     [], 'none'))


class _MemoryBatchCache:
    """Content cache stand-in; the file/DB implementation is covered by test_graph_batches."""

    def __init__(self):
        self.payloads: dict[str, dict] = {}
        self.saves = 0

    async def load(self, key):
        return self.payloads.get(key)

    async def save(self, key, items, **_kwargs):
        self.saves += 1
        self.payloads[key] = {'items': items}


def _batch_fixture(text: str):
    from uuid import uuid4

    from nexus_platform.knowledge.graph import batches
    from nexus_platform.knowledge.hashing import text_hash

    settings = {'graph': {'mode': microsoft.MODE, 'model_id': str(uuid4()), 'entity_types': ['organization']}}
    config = graph_config.parse(settings, require_available=False)
    digest = text_hash(text)
    key = batches.batch_key([digest], batches.extraction_fingerprint(config))
    return digest, key


@pytest.mark.skipif(not microsoft.available(), reason='install the graphrag extra to run the native pipeline')
def test_batched_build_reuses_extraction_cache_across_chunk_ids(tmp_path):
    from uuid import uuid4

    from types import SimpleNamespace

    from nexus_platform.knowledge.graph import batches

    text = 'A depends on B for authentication.'
    digest, key = _batch_fixture(text)
    extraction_calls: list[str] = []

    async def complete(system, prompt):
        if 'schema' in system:
            return json.dumps({
                'title': 'Authentication', 'summary': 'A depends on B', 'rating': 5,
                'rating_explanation': 'Explains the dependency',
                'findings': [{'summary': 'Dependency', 'explanation': 'A depends on B.'}],
            })
        if 'MANY entities' in prompt:
            return '<|COMPLETE|>'
        if '("entity"' in prompt.lower() or 'entity_types' in prompt:
            extraction_calls.append(prompt)
            return ('("entity"<|>A<|>ORGANIZATION<|>A consumes B)##'
                    '("entity"<|>B<|>ORGANIZATION<|>B authenticates A)##'
                    '("relationship"<|>A<|>B<|>A depends on B<|>9)<|COMPLETE|>')
        return 'A depends on B.'

    async def embed(texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    cache = _MemoryBatchCache()

    def extractor(chunk_id: str, states: list[str], progress_events: list[dict]):
        plan = SimpleNamespace(record_id=uuid4(), batch_no=0, batch_key=key, chunk_ids=(chunk_id,),
                               content_hashes=(digest,), state='pending')
        return microsoft.BatchExtractor(
            plans=[plan], cache=cache,
            mark_batch=lambda record_id, state, **_kwargs: states.append(state),
            progress=lambda **fields: progress_events.append(fields),
        )

    first_states: list[str] = []
    first_progress: list[dict] = []
    first = asyncio.run(microsoft.build(
        tmp_path / 'one', [('chunk-a', 'version', text)], complete, embed, ['organization'],
        batch_extractor=extractor('chunk-a', first_states, first_progress)))
    assert first == {'entities': 2, 'relationships': 1, 'communities': 1, 'dimension': 3}
    assert first_states == ['running', 'done']
    assert first_progress[-1]['model_calls'] >= 1 and first_progress[-1]['cache_hits'] == 0
    assert cache.saves == 1 and len(extraction_calls) == 1

    second_states: list[str] = []
    second_progress: list[dict] = []
    second = asyncio.run(microsoft.build(
        tmp_path / 'two', [('chunk-b', 'version', text)], complete, embed, ['organization'],
        batch_extractor=extractor('chunk-b', second_states, second_progress)))
    assert second == first
    assert second_states == ['done']
    assert second_progress[-1]['model_calls'] == 0 and second_progress[-1]['cache_hits'] == 1
    assert cache.saves == 1 and len(extraction_calls) == 1


@pytest.mark.skipif(not microsoft.available(), reason='install the graphrag extra to run the native pipeline')
def test_batched_extraction_failure_marks_batch_and_skips_cache(tmp_path):
    from nexus_core.runtime import RuntimeFault

    text = 'A depends on B for authentication.'
    digest, key = _batch_fixture(text)

    async def complete(system, prompt):
        if 'schema' in system:
            return json.dumps({'title': 'Authentication', 'summary': 'A depends on B', 'rating': 5,
                               'rating_explanation': 'Explains the dependency',
                               'findings': [{'summary': 'Dependency', 'explanation': 'A depends on B.'}]})
        if 'MANY entities' in prompt:
            return '<|COMPLETE|>'
        if '("entity"' in prompt.lower() or 'entity_types' in prompt:
            raise RuntimeFault('model_empty_response')
        return 'A depends on B.'

    async def embed(texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    from uuid import uuid4

    from types import SimpleNamespace

    from nexus_platform.knowledge.graph import batches

    cache = _MemoryBatchCache()
    states: list[str] = []
    plan = SimpleNamespace(record_id=uuid4(), batch_no=0, batch_key=key, chunk_ids=('chunk-a',),
                           content_hashes=(digest,), state='pending')
    extractor = microsoft.BatchExtractor(plans=[plan], cache=cache,
                                         mark_batch=lambda record_id, state, **_kwargs: states.append(state),
                                         progress=lambda **_fields: None)
    with pytest.raises(RuntimeError, match='model_empty_response'):
        asyncio.run(microsoft.build(tmp_path / 'failed', [('chunk-a', 'version', text)], complete, embed,
                                    ['organization'], batch_extractor=extractor))
    assert states == ['running', 'failed']
    assert cache.saves == 0


def test_cached_batch_items_match_by_content_hash_when_order_changes():
    from types import SimpleNamespace

    plan = SimpleNamespace(chunk_ids=('chunk-2', 'chunk-1'), content_hashes=('b' * 64, 'a' * 64))
    payload = {'items': [
        {'slot': 0, 'content_hash': 'a' * 64,
         'entities': [{'title': 'A', 'type': 'ORG', 'description': 'A'}], 'relationships': []},
        {'slot': 1, 'content_hash': 'b' * 64,
         'entities': [{'title': 'B', 'type': 'ORG', 'description': 'B'}], 'relationships': []},
    ]}
    items = microsoft.BatchExtractor()._cached_items(payload, plan)
    assert items is not None
    assert [(item['entities'][0]['title'], item['entities'][0]['source_id']) for item in items] == [
        ('B', 'chunk-2'), ('A', 'chunk-1'),
    ]
    payload['items'][0]['entities'] = 'broken'
    assert microsoft.BatchExtractor()._cached_items(payload, plan) is None


def test_graphrag_extraction_controls_come_from_deployment_config(deployment_config):
    from uuid import uuid4

    deployment_config("[knowledge]\ngraph_batch_size = 25\ngraph_max_tokens = 16384\n"
                      "graph_reasoning_effort = 'minimal'\n")
    settings = {'graph': {'mode': microsoft.MODE, 'model_id': str(uuid4())}}
    parsed = graph_config.parse(settings, require_available=False)
    assert parsed.batch_size == 25
    assert parsed.max_tokens == 16384
    assert parsed.reasoning_effort == 'minimal'

    settings['graph'].update(batch_size=1, max_tokens=256, reasoning_effort='max')
    parsed = graph_config.parse(settings, require_available=False)
    assert (parsed.batch_size, parsed.max_tokens, parsed.reasoning_effort) == (25, 16384, 'minimal')


def test_extraction_fingerprint_includes_language_max_tokens_and_reasoning_effort(deployment_config):
    from uuid import uuid4

    from nexus_platform.knowledge.graph import batches

    deployment_config("[knowledge]\ngraph_max_tokens = 8192\ngraph_reasoning_effort = 'auto'\n")
    settings = {'graph': {'mode': microsoft.MODE, 'model_id': str(uuid4())}}
    first = graph_config.parse(settings, require_available=False)

    deployment_config("[knowledge]\ngraph_max_tokens = 16384\ngraph_reasoning_effort = 'auto'\n")
    second = graph_config.parse(settings, require_available=False)
    assert batches.extraction_fingerprint(first) != batches.extraction_fingerprint(second)

    deployment_config("[knowledge]\ngraph_max_tokens = 16384\ngraph_reasoning_effort = 'none'\n")
    third = graph_config.parse(settings, require_available=False)
    assert batches.extraction_fingerprint(second) != batches.extraction_fingerprint(third)

    deployment_config("[knowledge]\ngraph_language = 'English'\ngraph_max_tokens = 16384\n"
                      "graph_reasoning_effort = 'none'\n")
    fourth = graph_config.parse(settings, require_available=False)
    assert batches.extraction_fingerprint(third) != batches.extraction_fingerprint(fourth)
