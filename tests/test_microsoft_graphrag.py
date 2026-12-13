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


def test_graphrag_language_defaults_to_chinese_and_rejects_unknown_values():
    from uuid import uuid4

    settings = {'graph': {'mode': microsoft.MODE, 'model_id': str(uuid4())}}
    assert graph_config.parse(settings, require_available=False).language == 'Chinese'
    settings['graph']['language'] = 'English'
    assert graph_config.parse(settings, require_available=False).language == 'English'
    settings['graph']['language'] = 'French'
    with pytest.raises(ValueError, match='language must be Chinese or English'):
        graph_config.parse(settings, require_available=False)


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
