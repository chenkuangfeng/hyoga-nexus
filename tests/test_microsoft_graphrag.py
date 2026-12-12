"""Exercise the actual Microsoft index, LanceDB lookup and source table mappings."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from nexus_platform.knowledge.graph import microsoft


def test_snapshot_requires_full_source_authorization():
    build = SimpleNamespace(version_ids=['a', 'b'])
    kb = SimpleNamespace(indexing={'graph': True}, settings={'graph': {'mode': microsoft.MODE}})
    assert microsoft.authorized(build, {'a', 'b', 'c'}, kb)
    assert not microsoft.authorized(build, {'a'}, kb)
    kb.indexing.clear()
    assert not microsoft.authorized(build, {'a', 'b'}, kb)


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
