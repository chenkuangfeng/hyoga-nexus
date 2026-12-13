"""Worker side of knowledge bases (openspec 2026-11-06-knowledge-base K1.5).

- :func:`install_embedder` gives platform knowledge indexing and search an embedding client built from the
  caller's own key (``owner_model_call``; purpose ``knowledge.embedding`` for indexing with the creator's
  key, ``knowledge.query`` for a search with the searcher's key).
- :func:`knowledge_tick` runs due index and cleanup jobs, at most ``[knowledge].index_concurrency`` per tick,
  when no Run is waiting.
"""
from __future__ import annotations

import logging
import time
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from nexus_core.native import NativePolicy
from nexus_core.runtime import ModelChunk, RuntimeFault

logger = logging.getLogger(__name__)

#: Native GraphRAG snapshots are large; scan at most hourly and only while the worker is otherwise idle.
GRAPH_SNAPSHOT_CLEANUP_SECONDS = 3600.0
_LAST_GRAPH_SNAPSHOT_CLEANUP: list[float] = []


def _background_policy() -> NativePolicy:
    """Native retry policy for background knowledge model calls."""
    return NativePolicy()


def _prepare_embedder(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str):
    """Database step: authorize the model and resolve the caller's own key (safe to run on the database pool)."""
    from nexus_platform.models.provider_settings import owner_model_call
    return owner_model_call(factory, tenant_id=tenant_id, owner_id=user_id, model_profile_id=model_profile_id,
                            purpose=purpose, model_type='embedding')


def _build_embedder(call):
    """Construct the client; must run on the event loop that will use it (shared connection pool)."""
    from nexus_runtimes.native.models.embeddings import create_embedder
    return create_embedder(model=call.model_name, api_key=call.lease.reveal_for_call(), options=call.options,
                           share_connections=True)


def knowledge_embedder(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str):
    return _build_embedder(_prepare_embedder(factory, tenant_id, user_id, model_profile_id, purpose))


# A coroutine on a Run's loop calls `prepare` on the database pool and then `build` on the loop.
knowledge_embedder.prepare, knowledge_embedder.build = _prepare_embedder, _build_embedder


async def knowledge_completer(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str,
                               system: str, user_text: str, max_tokens: int) -> str:
    """One chat completion with the caller's own key; used for graph extraction and community reports.

    GraphRAG issues many independent completion calls. A transient rate limit must retry this call instead of
    failing the whole build, so the adapter is wrapped in the same pre-output retry policy as a Native Run.
    """
    from nexus_core.runtime import ModelMessage, ModelRequest
    from nexus_platform.errors import NotFound
    from nexus_platform.models.provider_settings import owner_model_call
    from nexus_runtimes.native.models.factory import create_model  # noqa: F401  (same factory memory capture uses)
    from nexus_runtimes.native.models.retry import RetryModel
    from nexus_worker.memory_capture import SUPPORTED_PROTOCOLS
    from nexus_platform.runs.dbexec import run_db
    call = await run_db(owner_model_call, factory, tenant_id=tenant_id, owner_id=user_id,
                        model_profile_id=model_profile_id, purpose=purpose, model_type='chat')
    if call.options.get('protocol') not in SUPPORTED_PROTOCOLS:
        raise NotFound('Model unavailable')
    model = RetryModel(
        create_model(model=call.model_name, api_key=call.lease.reveal_for_call(), options=call.options,
                     share_connections=True),
        _background_policy(),
    )
    request = ModelRequest(messages=(ModelMessage(role='system', content=system),
                                     ModelMessage(role='user', content=user_text)),
                           tools=(), max_output_tokens=max_tokens)
    from nexus_platform.runs.model_limits import background_limiter
    async with background_limiter().aslot(call.model_name):  # model_limits: background calls share a provider's limit
        text, finish_reason, reasoning_chars = await _collect_graph(model, request)
        if not text.strip():
            logger.warning('GraphRAG model returned empty text', extra={
                'model': call.model_name,
                'protocol': call.options.get('protocol'),
                'purpose': purpose,
                'finish_reason': finish_reason,
                'reasoning_chars': reasoning_chars,
                'reasoning_effort': call.options.get('reasoning_effort'),
                'max_tokens': max_tokens,
            })
            raise RuntimeFault('model_empty_response')
        return text


async def _collect_graph(model, request) -> tuple[str, str, int]:
    """Collect visible text plus completion metadata for empty-response diagnostics."""
    parts: list[str] = []
    finish_reason = ''
    reasoning_chars = 0
    try:
        async for chunk in model.stream(request):
            if not isinstance(chunk, ModelChunk):
                continue
            if chunk.kind == 'text':
                parts.append(chunk.text or '')
            elif chunk.kind == 'reasoning':
                reasoning_chars += len(chunk.text or '')
            elif chunk.kind == 'done':
                finish_reason = chunk.finish_reason or ''
    finally:
        await model.close()
    return ''.join(parts), finish_reason, reasoning_chars


def knowledge_vision(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str):
    from nexus_platform.models.provider_settings import owner_model_call
    from nexus_runtimes.native.models.media import create_vision
    call = owner_model_call(factory, tenant_id=tenant_id, owner_id=user_id, model_profile_id=model_profile_id,
                            purpose=purpose, model_type='vision')
    return create_vision(model=call.model_name, api_key=call.lease.reveal_for_call(), options=call.options,
                         share_connections=True)


def knowledge_speech(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str):
    from nexus_platform.models.provider_settings import owner_model_call
    from nexus_runtimes.native.models.media import create_transcriber
    call = owner_model_call(factory, tenant_id=tenant_id, owner_id=user_id, model_profile_id=model_profile_id,
                            purpose=purpose, model_type='speech')
    return create_transcriber(model=call.model_name, api_key=call.lease.reveal_for_call(), options=call.options,
                              share_connections=True)


def _prepare_reranker(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str):
    from nexus_platform.models.provider_settings import owner_model_call
    return owner_model_call(factory, tenant_id=tenant_id, owner_id=user_id, model_profile_id=model_profile_id,
                            purpose=purpose, model_type='rerank')


def _build_reranker(call):
    from nexus_runtimes.native.models.rerank import create_reranker
    return create_reranker(model=call.model_name, api_key=call.lease.reveal_for_call(), options=call.options,
                           share_connections=True)


def knowledge_reranker(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str):
    return _build_reranker(_prepare_reranker(factory, tenant_id, user_id, model_profile_id, purpose))


knowledge_reranker.prepare, knowledge_reranker.build = _prepare_reranker, _build_reranker


def install_embedder() -> None:
    from nexus_platform.knowledge.embedding import set_embedder_factory
    from nexus_platform.knowledge.graph.llm import set_completer
    set_embedder_factory(knowledge_embedder)
    set_completer(knowledge_completer)
    from nexus_platform.knowledge.media import set_media_factory
    set_media_factory(vision=knowledge_vision, speech=knowledge_speech)
    from nexus_platform.knowledge.rerank import set_reranker_factory
    set_reranker_factory(knowledge_reranker)
    from nexus_platform.knowledge.parsers import set_http_client_factory
    from nexus_runtimes.native.models.network import provider_client
    set_http_client_factory(lambda url: provider_client(url, timeout=600))


def knowledge_tick(factory: sessionmaker[Session], loop, concurrency: int) -> bool:
    """Run up to ``concurrency`` due knowledge jobs; True when any ran."""
    import nexus_knowledge.index  # noqa: F401  (registers the vector engines)
    cleanup_graph_snapshots_if_due(factory, loop)
    from nexus_platform.knowledge.graph.build import run_due as run_graph_due
    from nexus_platform.knowledge.jobs import run_due
    from nexus_platform.knowledge.faq import index_tick as faq_tick
    if loop.run_until_complete(run_due(factory, concurrency)) > 0:
        return True
    if loop.run_until_complete(faq_tick(factory)) > 0:
        return True
    from nexus_platform.knowledge.wiki_ingest import index_tick as wiki_tick
    if loop.run_until_complete(wiki_tick(factory)) > 0:
        return True
    return loop.run_until_complete(run_graph_due(factory, 1)) > 0


def cleanup_graph_snapshots_if_due(factory: sessionmaker[Session], loop, *, interval_seconds: float =
                                   GRAPH_SNAPSHOT_CLEANUP_SECONDS) -> int:
    """Reclaim terminal or database-orphaned GraphRAG snapshots, at most once per interval per worker."""
    now = time.monotonic()
    if _LAST_GRAPH_SNAPSHOT_CLEANUP and now - _LAST_GRAPH_SNAPSHOT_CLEANUP[0] < interval_seconds:
        return 0
    _LAST_GRAPH_SNAPSHOT_CLEANUP[:] = [now]
    from nexus_platform.knowledge.graph.build import cleanup_orphans
    try:
        removed = loop.run_until_complete(cleanup_orphans(factory))
    except Exception:
        logger.warning('GraphRAG snapshot cleanup failed', exc_info=True)
        return 0
    if removed:
        logger.info('Removed orphaned GraphRAG snapshots', extra={'count': removed})
    return removed
