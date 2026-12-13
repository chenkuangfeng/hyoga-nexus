"""Microsoft GraphRAG's native index and local context over a versioned Nexus corpus."""
from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from shutil import rmtree
from typing import Any
from uuid import UUID

from nexus_core.runtime import RuntimeFault
from nexus_platform.configuration import knowledge_settings
from nexus_platform.errors import InvalidConfiguration, PlatformError
from .store import CommunityOut, EntityOut, RelationOut, WrittenGraph

MODE = 'microsoft_graphrag'
TABLES = ('entities', 'relationships', 'communities', 'community_reports', 'text_units')
MISSING_ARTIFACTS = 'GraphRAG 构建产物缺失。请确认 API 与 worker 共用数据目录后重新构建。'
_models: ContextVar[tuple] = ContextVar('nexus_graphrag_models')
#: Mutable per-build state shared by GraphRAG's child tasks. Any completion or embedding failure is terminal for the
#: build, so later calls fail immediately instead of repeating the same error for every text unit.
_fatal: ContextVar[dict | None] = ContextVar('nexus_graphrag_fatal', default=None)
logger = logging.getLogger(__name__)


def _failure_reason(exc: BaseException) -> str:
    """Keep a stable, sanitized reason when GraphRAG swallows a completion failure."""
    if isinstance(exc, RuntimeFault):
        return exc.code
    if isinstance(exc, PlatformError):
        message = ' '.join(str(exc).split())[:200]
        return f'{exc.code}: {message}' if message else exc.code
    return type(exc).__name__


def available() -> bool:
    return find_spec('graphrag') is not None


def root() -> Path:
    """Directory containing every tenant/knowledge-base/build snapshot."""
    return knowledge_settings().data_dir.resolve() / 'graphrag'


def directory(tenant_id, kb_id, build_id) -> Path:
    """Immutable output namespace, with credentials managed by Nexus model clients."""
    return root() / str(tenant_id) / str(kb_id) / str(build_id)


def remove(path: Path) -> None:
    try:
        rmtree(path)
    except FileNotFoundError:
        pass
    _table.cache_clear()


def prune(root_path: Path, keep: set[str]) -> int:
    """Delete snapshot directories whose build is no longer pending, running or ready.

    The native cache is scoped by build id, so a terminal build can never become visible again. Only the known
    UUID directory shape is touched; malformed entries and symlinks are left alone.
    """
    if not root_path.is_dir() or root_path.is_symlink():
        return 0
    removed = 0
    try:
        tenants = list(root_path.iterdir())
    except OSError:
        return 0
    for tenant in tenants:
        if not _uuid_dir(tenant):
            continue
        try:
            bases = list(tenant.iterdir())
        except OSError:
            continue
        for base in bases:
            if not _uuid_dir(base):
                continue
            try:
                builds = list(base.iterdir())
            except OSError:
                continue
            for build in builds:
                if not _uuid_dir(build) or build.name in keep:
                    continue
                try:
                    remove(build)
                except OSError:
                    logger.warning('GraphRAG snapshot cleanup failed', extra={'build_id': build.name})
                else:
                    removed += 1
            _remove_empty(base)
        _remove_empty(tenant)
    return removed


def _uuid_dir(path: Path) -> bool:
    if not path.is_dir() or path.is_symlink():
        return False
    try:
        UUID(path.name)
    except ValueError:
        return False
    return True


def _remove_empty(path: Path) -> None:
    try:
        next(path.iterdir())
    except StopIteration:
        try:
            path.rmdir()
        except OSError:
            pass
    except OSError:
        pass


class Completion:
    def __init__(self, *, tokenizer, cache=None, cache_key_creator=None, **kwargs):
        self.tokenizer = tokenizer
        self.cache = cache
        self.cache_key_creator = cache_key_creator
        self.complete = _models.get()[0]
        self.errors = _models.get()[3]

    async def completion_async(self, *, messages, response_format=None, **kwargs):
        from graphrag_llm.utils.create_completion_response import create_completion_response
        fatal = _fatal.get()
        if fatal and fatal.get('reason'):
            raise RuntimeFault(fatal['reason'])
        try:
            prompt = messages if isinstance(messages, str) else '\n\n'.join(
                f'{item["role"]}: {item["content"]}' for item in messages)
            system = 'Follow the supplied GraphRAG instructions.'
            if response_format is not None:
                import json
                system += '\nReturn only JSON matching this schema: ' + json.dumps(response_format.model_json_schema())
            key = self.cache_key_creator({'system': system, 'prompt': prompt}) if self.cache is not None else None
            response = await self.cache.get(key) if key is not None else None
            if response is None:
                response = await self.complete(system, prompt)
            if not isinstance(response, str) or not response.strip():
                raise RuntimeFault('model_empty_response')
            result = create_completion_response(response)
            if response_format is not None:
                from json_repair import loads
                try:
                    result.formatted_response = response_format.model_validate(loads(response))
                except Exception as exc:
                    raise RuntimeFault('model_response_invalid') from exc
            if key is not None:
                await self.cache.set(key, response)
            return result
        except Exception as exc:
            reason = _failure_reason(exc)
            self.errors.append(reason)
            if fatal is not None:
                fatal['reason'] = reason
            logger.warning('GraphRAG completion failed (%s)', reason, exc_info=True)
            raise


class Embedding:
    def __init__(self, *, tokenizer, **kwargs):
        self.tokenizer = tokenizer
        _, self.embed, self.query_vector, self.errors = _models.get()

    async def embedding_async(self, *, input, **kwargs):
        fatal = _fatal.get()
        if fatal and fatal.get('reason'):
            raise RuntimeFault(fatal['reason'])
        try:
            from types import SimpleNamespace
            return SimpleNamespace(embeddings=await self.embed([input] if isinstance(input, str) else input))
        except Exception as exc:
            reason = _failure_reason(exc)
            self.errors.append(reason)
            if fatal is not None:
                fatal['reason'] = reason
            logger.warning('GraphRAG embedding failed (%s)', reason, exc_info=True)
            raise

    def embedding(self, *, input, **kwargs):
        from types import SimpleNamespace
        return SimpleNamespace(first_embedding=self.query_vector)


def _language_prompts(path: Path, language: str) -> dict[str, str]:
    """Write prompt overrides for the GraphRAG stages that produce human-readable text."""
    if language == 'English':
        return {}
    from graphrag.prompts.index.community_report import COMMUNITY_REPORT_PROMPT
    from graphrag.prompts.index.community_report_text_units import COMMUNITY_REPORT_TEXT_PROMPT
    from graphrag.prompts.index.extract_graph import GRAPH_EXTRACTION_PROMPT
    from graphrag.prompts.index.summarize_descriptions import SUMMARIZE_PROMPT

    target = 'Simplified Chinese'
    prompts = path / 'prompts'
    prompts.mkdir(parents=True, exist_ok=True, mode=0o700)
    extraction = GRAPH_EXTRACTION_PROMPT.replace('Return output in English', f'Return output in {target}')
    extraction += (
        f'\n\n-Language requirement-\nReturn output in {target}. The examples above are format-only; '
        'do not copy their language. Write every entity_description and relationship_description in '
        f'{target}. Preserve entity names exactly as they appear in the source text; do not translate names. '
        'Keep the "entity"/"relationship" tags, delimiters, numeric scores and <|COMPLETE|> marker unchanged.\n'
    )
    summarize = SUMMARIZE_PROMPT + (
        f'\n\n-Language requirement-\nWrite the final description in {target}. '
        'Preserve entity names exactly as they appear in the source text. Return only the description.\n'
    )
    report_rules = (
        f'\n\n-Language requirement-\nWrite every human-readable field in {target}: title, summary, '
        'rating_explanation, and the summary and explanation of every finding. Keep JSON object keys and '
        'the [Data: ...] citation syntax unchanged. The English examples above are format-only; '
        'do not copy their language. Preserve entity names exactly as they appear in the source text.\n'
    )
    community = COMMUNITY_REPORT_PROMPT + report_rules
    community_text = COMMUNITY_REPORT_TEXT_PROMPT + report_rules
    files = {
        'extract_graph': extraction,
        'summarize_descriptions': summarize,
        'community_report': community,
        'community_report_text': community_text,
    }
    paths = {}
    for name, content in files.items():
        target_path = prompts / f'{name}.txt'
        target_path.write_text(content, encoding='utf-8')
        paths[name] = str(target_path)
    return paths


def _config(path: Path, dimension: int, entity_types=(), cache_type: str = 'none', language: str | None = None,
            concurrent_requests: int = 1):
    from graphrag.config.models.graph_rag_config import GraphRagConfig
    from graphrag_llm.completion.completion_factory import register_completion
    from graphrag_llm.embedding.embedding_factory import register_embedding

    register_completion('nexus', Completion)
    register_embedding('nexus', Embedding)
    model = {'type': 'nexus', 'model_provider': 'openai', 'model': 'gpt-4o-mini'}
    prompts = _language_prompts(path, language) if language else {}
    extraction = {'entity_types': list(entity_types)} if entity_types else {}
    if prompts:
        extraction['prompt'] = prompts['extract_graph']
    return GraphRagConfig(
        completion_models={'default_completion_model': model},
        embedding_models={'default_embedding_model': model},
        concurrent_requests=concurrent_requests,
        output_storage={'base_dir': str(path / 'output')},
        reporting={'base_dir': str(path / 'logs')},
        cache={'type': cache_type, 'storage': {'base_dir': str(path / 'cache')}},
        extract_graph=extraction,
        summarize_descriptions={'prompt': prompts['summarize_descriptions']} if prompts else {},
        community_reports={'graph_prompt': prompts['community_report'],
                           'text_prompt': prompts['community_report_text']} if prompts else {},
        vector_store={'db_uri': str(path / 'lancedb'), 'index_schema': {
            name: {'index_name': name, 'vector_size': dimension} for name in
            ('entity_description', 'community_full_content', 'text_unit_text')}},
    )


def has_artifacts(path: Path) -> bool:
    """Check required native output tables without loading them into memory."""
    return all((path / 'output' / f'{name}.parquet').is_file() for name in TABLES)


def _tables(path: Path):
    return {name: _table(path, name) for name in TABLES}


@lru_cache(maxsize=20)
def _table(path: Path, name: str):
    from pandas import read_parquet
    return read_parquet(path / 'output' / f'{name}.parquet')


def _scalar(value: Any) -> Any:
    if hasattr(value, 'item') and not isinstance(value, (str, bytes, list, tuple, dict)):
        try:
            return value.item()
        except ValueError:
            pass
    return value


def _text(value: Any) -> str:
    value = _scalar(value)
    if value is None:
        return ''
    if isinstance(value, float) and value != value:
        return ''
    return str(value)


def _identifier(value: Any) -> str:
    value = _scalar(value)
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _integer(value: Any, default: int = 0) -> int:
    try:
        return int(_scalar(value))
    except (TypeError, ValueError):
        return default


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(_scalar(value))
    except (TypeError, ValueError):
        return default


def _items(value: Any) -> list[str]:
    value = _scalar(value)
    if value is None:
        return []
    if hasattr(value, 'tolist') and not isinstance(value, (str, bytes)):
        value = value.tolist()
    if isinstance(value, (list, tuple, set)):
        return [_identifier(item) for item in value if _identifier(item)]
    if isinstance(value, float) and value != value:
        return []
    text = str(value).strip()
    return [text] if text else []


def _matches(query: str, *values: Any) -> bool:
    wanted = query.strip().casefold()
    return not wanted or any(wanted in _text(value).casefold() for value in values)


def browse_table(path: Path, resource: str, query: str, offset: int, limit: int,
                 documents: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Paginated native GraphRAG tables for the management UI (entities, relations, text units and communities)."""
    documents = documents or {}
    if resource == 'entities':
        rows = _table(path, 'entities').to_dict('records')
        found = []
        for row in rows:
            name = _text(row.get('title') or row.get('name'))
            if not _matches(query, name, row.get('type'), row.get('description')):
                continue
            units = _items(row.get('text_unit_ids'))
            found.append({'id': _identifier(row.get('id')), 'name': name, 'type': _text(row.get('type')),
                          'description': _text(row.get('description')), 'degree': _integer(row.get('degree')),
                          'source_count': len(units)})
        found.sort(key=lambda item: (-item['degree'], item['name'].casefold()))
        return {'items': found[offset:offset + limit], 'total': len(found)}

    if resource == 'relations':
        entity_rows = _table(path, 'entities').to_dict('records')
        ids: dict[str, str] = {}
        names: dict[str, str] = {}
        for row in entity_rows:
            entity_id = _identifier(row.get('id'))
            title = _text(row.get('title') or row.get('name'))
            if entity_id:
                ids[entity_id] = entity_id
                names[entity_id] = title
            if title:
                ids[title] = entity_id
        found = []
        for row in _table(path, 'relationships').to_dict('records'):
            source_key, target_key = _text(row.get('source') or row.get('source_id')), _text(
                row.get('target') or row.get('target_id'))
            source_id, target_id = ids.get(source_key, source_key), ids.get(target_key, target_key)
            source, target = names.get(source_id, source_key), names.get(target_id, target_key)
            if not _matches(query, source, target, row.get('description'), ' '.join(_items(row.get('keywords')))):
                continue
            found.append({'id': _identifier(row.get('id')), 'source_id': source_id, 'source': source,
                          'target_id': target_id, 'target': target, 'description': _text(row.get('description')),
                          'keywords': _items(row.get('keywords')), 'weight': _number(row.get('weight'), 1.0),
                          'source_count': len(_items(row.get('text_unit_ids')))})
        found.sort(key=lambda item: (-item['weight'], item['id']))
        return {'items': found[offset:offset + limit], 'total': len(found)}

    if resource == 'segments':
        found = []
        for row in _table(path, 'text_units').to_dict('records'):
            version_id = _identifier(row.get('document_id'))
            document = documents.get(version_id, {})
            text = _text(row.get('text') or row.get('content'))
            if not _matches(query, text, document.get('document_name')):
                continue
            found.append({'id': _identifier(row.get('id')), 'document_id': document.get('document_id', ''),
                          'document_name': document.get('document_name', ''), 'version_id': version_id,
                          'ordinal': _integer(row.get('human_readable_id')), 'page': None, 'section': [],
                          'content': text, 'entity_count': len(_items(row.get('entity_ids'))),
                          'relationship_count': len(_items(row.get('relationship_ids')))})
        found.sort(key=lambda item: (item['document_name'].casefold(), item['ordinal'], item['id']))
        return {'items': found[offset:offset + limit], 'total': len(found)}

    if resource == 'communities':
        communities = _table(path, 'communities').to_dict('records')

        def community_keys(row: dict[str, Any]) -> set[str]:
            return {value for value in (_identifier(row.get(key)) for key in ('id', 'human_readable_id', 'community'))
                    if value}

        lookup: dict[str, dict[str, Any]] = {}
        for row in communities:
            for key in (row.get('id'), row.get('human_readable_id'), row.get('community')):
                value = _identifier(key)
                if value:
                    lookup[value] = row
        reports = _table(path, 'community_reports').to_dict('records')
        found, seen = [], set()
        for row in reports:
            key = next((_identifier(row.get(name)) for name in ('community', 'community_id')
                        if row.get(name) is not None), '') or _identifier(row.get('id'))
            community = lookup.get(key, {})
            keys = community_keys(community) | ({key} if key else set())
            if not keys or not keys.isdisjoint(seen):
                continue
            title = _text(row.get('title') or community.get('title'))
            summary = _text(row.get('summary') or row.get('full_content'))
            if not _matches(query, title, summary):
                continue
            seen.update(keys)
            community_id = _identifier(community.get('id') or key or row.get('id'))
            found.append({'id': community_id, 'level': _integer(row.get('level') or community.get('level')),
                          'title': title, 'summary': summary,
                          'size': len(_items(community.get('entity_ids')))})
        for row in communities:
            keys = community_keys(row)
            if not keys or not keys.isdisjoint(seen):
                continue
            community_id = _identifier(row.get('id') or row.get('human_readable_id') or row.get('community'))
            title, summary = _text(row.get('title')), _text(row.get('summary'))
            if not _matches(query, title, summary):
                continue
            seen.update(keys)
            found.append({'id': community_id, 'level': _integer(row.get('level')), 'title': title,
                          'summary': summary, 'size': len(_items(row.get('entity_ids')))})
        found.sort(key=lambda item: (item['level'], item['title'].casefold(), item['id']))
        return {'items': found[offset:offset + limit], 'total': len(found)}

    raise ValueError('unsupported graph resource')


async def build(path: Path, chunks: list[tuple[str, str, str]], complete, embed, entity_types,
                cache_type: str = 'json', language: str = 'Chinese', concurrent_requests: int = 1) -> dict[str, int]:
    """Run Microsoft's standard index, keeping its chunking, output tables and vector stores."""
    from graphrag.api import build_index
    from pandas import DataFrame

    by_version: dict[str, list[str]] = {}
    for _, version, text in chunks:
        if text.strip():
            by_version.setdefault(version, []).append(text)
    if not by_version:
        return {'entities': 0, 'relationships': 0, 'communities': 0, 'dimension': 0}
    dimension = len((await embed(['GraphRAG']))[0])
    for folder in ('output', 'lancedb'):
        await asyncio.to_thread(remove, path / folder)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    errors: list[str] = []
    fatal: dict = {'reason': None}
    token = _models.set((complete, embed, None, errors))
    fatal_token = _fatal.set(fatal)
    try:
        config = _config(path, dimension, entity_types, cache_type, language, concurrent_requests)
        documents = DataFrame([
            {'id': version, 'title': version, 'text': '\n\n'.join(parts), 'human_readable_id': index,
             'creation_date': '', 'raw_data': None}
            for index, (version, parts) in enumerate(by_version.items())
        ])
        results = await build_index(config, input_documents=documents)
        _raise_build_errors(errors)
        if any(result.error is not None for result in results):
            raise RuntimeError('Microsoft GraphRAG indexing failed')
        counts = await asyncio.to_thread(_counts, path)
        return {**counts, 'dimension': dimension}
    finally:
        _fatal.reset(fatal_token)
        _models.reset(token)


def _raise_build_errors(errors: list[str]) -> None:
    """Translate the first native model failure into the build's stable error.

    GraphRAG catches per-document completion errors and keeps going, but this platform fails the whole build if any
    error was recorded. Output exhaustion is a deterministic mismatch between the extraction model and the output
    budget, so retrying the corpus with the same model cannot succeed.
    """
    if not errors:
        return
    if 'model_output_exhausted' in errors:
        raise InvalidConfiguration(
            'GraphRAG 抽取模型在推理阶段耗尽输出预算，未生成正文。请为该知识库选择非推理模型，'
            '或在模型配置中将思考强度设为 none/minimal 后重新构建。')
    reason = 'model_rate_limited' if 'model_rate_limited' in errors else errors[0]
    raise RuntimeError(f'Microsoft GraphRAG indexing failed ({reason})')


def _counts(path: Path) -> dict[str, int]:
    from pyarrow.parquet import ParquetFile

    counts = {name: ParquetFile(path / 'output' / f'{name}.parquet').metadata.num_rows for name in TABLES}
    return {name: counts[name] for name in ('entities', 'relationships', 'communities')}


def authorized(build, allowed: set[str], kb) -> bool:
    """A generated description can contain material from any version in its snapshot."""
    return (bool(kb.indexing.get('graph')) and (kb.settings or {}).get('graph', {}).get('mode') == MODE
            and bool(build.version_ids) and set(build.version_ids).issubset(allowed))


def context(path: Path, query: str, vector: list[float], dimension: int) -> tuple[str, list[dict[str, Any]]]:
    """Use native Local Search context with Nexus performing the final completion."""
    from graphrag.query.factory import get_local_search_engine
    from graphrag.query import indexer_adapters as adapters
    from graphrag.utils.api import get_embedding_store

    if len(vector) != dimension:
        raise ValueError('GraphRAG query embedding dimension differs from the index')
    tables = _tables(path)
    config = _config(path, dimension)
    token = _models.set((None, None, vector, []))
    try:
        engine = get_local_search_engine(
            config=config, reports=adapters.read_indexer_reports(tables['community_reports'], tables['communities'], 2),
            entities=adapters.read_indexer_entities(tables['entities'], tables['communities'], 2),
            text_units=adapters.read_indexer_text_units(tables['text_units']),
            relationships=adapters.read_indexer_relationships(tables['relationships']),
            covariates={}, response_type='Paragraphs',
            description_embedding_store=get_embedding_store(config.vector_store, 'entity_description'),
        )
        result = engine.context_builder.build_context(query, **engine.context_builder_params)
        sources = result.context_records.get('sources')
        ids = sources['id'].astype(str).tolist() if sources is not None and 'id' in sources else []
        units = tables['text_units']
        by_source = units.set_index(units['human_readable_id'].astype(str))
        selected = by_source.loc[[source for source in ids if source in by_source.index]]
        context_text = str(result.context_chunks).split('-----Sources-----', 1)[0].rstrip()
        return context_text, selected[['id', 'document_id', 'text']].head(4).to_dict('records')
    finally:
        _models.reset(token)


def browse(path: Path, names: list[str], hops: int, limit: int) -> WrittenGraph:
    """Read bounded named neighbourhoods or the most connected entities from native tables."""
    rows = _table(path, 'entities').sort_values(['degree', 'title'], ascending=[False, True]).to_dict('records')
    edges = _table(path, 'relationships').to_dict('records')
    normalized = {name.strip().casefold() for name in names}
    selected = {row['title'] for row in rows if row['title'].casefold() in normalized} if names else {
        row['title'] for row in rows[:limit]}
    if names:
        for _ in range(hops):
            selected |= {other for edge in edges for title, other in (
                (edge['source'], edge['target']), (edge['target'], edge['source'])) if title in selected}
    nodes = [row for row in rows if row['title'] in selected][:limit]
    ids = {row['title']: str(row['id']) for row in nodes}
    communities = _table(path, 'community_reports').head(3).to_dict('records') if nodes and not names else []
    return WrittenGraph(
        entities=[EntityOut(ids[row['title']], row['title'], row['type'], row['description'], (), int(row['degree']))
                  for row in nodes],
        relations=[RelationOut(str(row['id']), ids[row['source']], ids[row['target']], row['description'], (),
                               float(row['weight']), ()) for row in edges
                   if row['source'] in ids and row['target'] in ids][:limit * 2],
        communities=[CommunityOut(str(row['id']), int(row['level']), (), row['title'], row['summary'])
                     for row in communities],
    )
