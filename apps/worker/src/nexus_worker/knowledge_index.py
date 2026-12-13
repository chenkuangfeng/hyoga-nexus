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
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, sessionmaker

from nexus_core.native import NativePolicy
from nexus_core.runtime import ModelChunk, RuntimeFault
from nexus_platform.configuration import knowledge_settings
from .model_routing import process_cooldowns, profile_route_key, route_limit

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
    call = owner_model_call(factory, tenant_id=tenant_id, owner_id=user_id, model_profile_id=model_profile_id,
                            purpose=purpose, model_type='embedding')
    return call, model_profile_id, purpose


def _build_embedder(prepared):
    """Construct the client; must run on the event loop that will use it (shared connection pool)."""
    from nexus_runtimes.native.models.embedding_retry import RetryEmbedder
    from nexus_runtimes.native.models.embeddings import create_embedder
    call, model_profile_id, purpose = prepared
    kwargs = {}
    if purpose == 'knowledge.graphrag':
        kwargs['timeout'] = knowledge_settings().graph_model_timeout_seconds
    embedder = create_embedder(model=call.model_name, api_key=call.lease.reveal_for_call(), options=call.options,
                               share_connections=True, **kwargs)
    # Interactive search must degrade quickly; only background indexing/build calls use the long retry budgets.
    if purpose not in ('knowledge.embedding', 'knowledge.graphrag'):
        return embedder
    concurrency, interval = route_limit(call.options)
    return RetryEmbedder(
        embedder, _background_policy(), cooldowns=process_cooldowns(),
        key=profile_route_key(model_profile_id), max_concurrency=concurrency,
        min_interval_seconds=interval,
    )


def knowledge_embedder(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str):
    return _build_embedder(_prepare_embedder(factory, tenant_id, user_id, model_profile_id, purpose))


# A coroutine on a Run's loop calls `prepare` on the database pool and then `build` on the loop.
knowledge_embedder.prepare, knowledge_embedder.build = _prepare_embedder, _build_embedder


def _graph_model_options(options: dict, reasoning_effort: str) -> dict:
    """Merge the GraphRAG-only reasoning override without changing the model profile."""
    merged = dict(options)
    if reasoning_effort == 'off':
        merged.pop('reasoning_effort', None)
    elif reasoning_effort and reasoning_effort != 'auto':
        merged['reasoning_effort'] = reasoning_effort
    return merged


async def knowledge_completer(factory, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str,
                               system: str, user_text: str, max_tokens: int, reasoning_effort: str = 'auto') -> str:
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
    options = _graph_model_options(call.options, reasoning_effort)
    if options.get('protocol') not in SUPPORTED_PROTOCOLS:
        raise NotFound('Model unavailable')
    from nexus_runtimes.native.models.routing import RoutedModel
    policy = _background_policy()
    timeout = knowledge_settings().graph_model_timeout_seconds
    routed = RoutedModel(
        [lambda: create_model(model=call.model_name, api_key=call.lease.reveal_for_call(), options=options,
                              timeout=timeout, share_connections=True)],
        spring_back_seconds=policy.routing_spring_seconds,
        max_retry_delay_seconds=max(policy.max_retry_delay_seconds, policy.rate_limit_max_retry_delay_seconds),
        keys=(profile_route_key(model_profile_id),),
        cooldowns=process_cooldowns(),
        default_rate_limit_cooldown=1.0 if policy.retry_delay_seconds > 0 else 0.0,
        route_limits=(route_limit(options),),
    )
    model = RetryModel(routed, policy)
    request_id = uuid4().hex[:12]
    model_name = call.model_name
    profile_id = str(model_profile_id)
    protocol = options.get('protocol')
    effective_effort = options.get('reasoning_effort')
    retries = 0

    async def observe(kind: str, payload: dict) -> None:
        nonlocal retries
        if kind != 'model.retrying':
            return
        retries += 1
        logger.info(
            'GraphRAG model retrying request_id=%s model=%s profile_id=%s purpose=%s reason=%s '
            'attempt=%s/%s delay_seconds=%s',
            request_id, model_name, profile_id, purpose, payload.get('reason'), payload.get('attempt'),
            payload.get('max_retries'), payload.get('delay_seconds'),
            extra={
                'request_id': request_id,
                'model': model_name,
                'model_profile_id': profile_id,
                'purpose': purpose,
                'reason': payload.get('reason'),
                'attempt': payload.get('attempt'),
                'max_retries': payload.get('max_retries'),
                'delay_seconds': payload.get('delay_seconds'),
            },
        )

    model.bind_observer(observe)
    request = ModelRequest(messages=(ModelMessage(role='system', content=system),
                                     ModelMessage(role='user', content=user_text)),
                           tools=(), max_output_tokens=max_tokens)
    from nexus_platform.runs.model_limits import background_limiter
    async with background_limiter().aslot(call.model_name):  # model_limits: background calls share a provider's limit
        started = time.monotonic()
        logger.info(
            'GraphRAG model request started request_id=%s model=%s profile_id=%s protocol=%s purpose=%s '
            'max_tokens=%s reasoning_effort=%s',
            request_id, model_name, profile_id, protocol, purpose, max_tokens, effective_effort,
            extra={
                'request_id': request_id,
                'model': model_name,
                'model_profile_id': profile_id,
                'protocol': protocol,
                'purpose': purpose,
                'max_tokens': max_tokens,
                'reasoning_effort': effective_effort,
            },
        )
        try:
            text, finish_reason, reasoning_chars = await _collect_graph(model, request)
        except Exception as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            logger.warning(
                'GraphRAG model request failed request_id=%s model=%s profile_id=%s purpose=%s error=%s '
                'retries=%s elapsed_ms=%s',
                request_id, model_name, profile_id, purpose, type(exc).__name__, retries, elapsed_ms,
                extra={
                    'request_id': request_id,
                    'model': model_name,
                    'model_profile_id': profile_id,
                    'purpose': purpose,
                    'error': type(exc).__name__,
                    'retries': retries,
                    'elapsed_ms': elapsed_ms,
                },
            )
            raise
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
        logger.info(
            'GraphRAG model request completed request_id=%s model=%s profile_id=%s purpose=%s finish_reason=%s '
            'text_chars=%s reasoning_chars=%s retries=%s elapsed_ms=%s',
            request_id, model_name, profile_id, purpose, finish_reason, len(text), reasoning_chars, retries,
            elapsed_ms,
            extra={
                'request_id': request_id,
                'model': model_name,
                'model_profile_id': profile_id,
                'purpose': purpose,
                'finish_reason': finish_reason,
                'text_chars': len(text),
                'reasoning_chars': reasoning_chars,
                'retries': retries,
                'elapsed_ms': elapsed_ms,
            },
        )
        if not text.strip():
            exhausted = finish_reason in ('length', 'max_tokens')
            logger.warning('GraphRAG model returned empty text', extra={
                'request_id': request_id,
                'model': call.model_name,
                'protocol': options.get('protocol'),
                'purpose': purpose,
                'finish_reason': finish_reason,
                'reasoning_chars': reasoning_chars,
                'reasoning_effort': effective_effort,
                'max_tokens': max_tokens,
                'diagnosis': 'output_budget_exhausted' if exhausted else 'empty_response',
            })
            if exhausted:
                logger.warning(
                    'GraphRAG model exhausted its output budget before returning visible text; '
                    'choose a non-reasoning extraction model or set reasoning_effort to none/minimal')
                raise RuntimeFault('model_output_exhausted')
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
