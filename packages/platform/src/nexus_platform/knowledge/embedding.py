"""Embedding clients for knowledge indexing and queries (openspec 2026-11-06-knowledge-base, decision 6).

The composition roots (API and worker) install a factory with :func:`set_embedder_factory`, so this module
does not depend on a provider SDK. Indexing embeds with the knowledge base creator's key; a query embeds
with the searching user's own key. Without a factory, or when the user cannot use the model, the vector
channel is unavailable and search degrades to keywords.
"""
from __future__ import annotations

from typing import Any, Callable, Protocol
from uuid import UUID


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...
    async def close(self) -> None: ...


#: ``(session_factory, tenant_id, user_id, model_profile_id, purpose) -> Embedder``; raises when not allowed.
EmbedderFactory = Callable[[Any, UUID, UUID, UUID, str], Embedder]
_FACTORY: list[EmbedderFactory] = []


def set_embedder_factory(factory: EmbedderFactory | None) -> None:
    _FACTORY[:] = [factory] if factory else []


def embedder(session_factory: Any, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str) -> Embedder:
    """An embedding client, or ``LookupError`` when no factory is installed."""
    if not _FACTORY:
        raise LookupError('no embedding client is configured')
    return _FACTORY[0](session_factory, tenant_id, user_id, model_profile_id, purpose)


async def aembedder(session_factory: Any, tenant_id: UUID, user_id: UUID, model_profile_id: UUID, purpose: str) -> Embedder:
    """Like :func:`embedder` for a coroutine running on a Run's event loop.

    A factory that offers ``prepare`` (database: authorization and key lookup) and ``build`` (client construction,
    which must happen on the loop that will use it) gets its database step on the database pool. Plain factories
    are called directly, as before.
    """
    if not _FACTORY:
        raise LookupError('no embedding client is configured')
    factory = _FACTORY[0]
    prepare = getattr(factory, 'prepare', None)
    if prepare is None:
        return factory(session_factory, tenant_id, user_id, model_profile_id, purpose)
    from nexus_platform.runs.dbexec import run_db
    return factory.build(await run_db(prepare, session_factory, tenant_id, user_id, model_profile_id, purpose))
