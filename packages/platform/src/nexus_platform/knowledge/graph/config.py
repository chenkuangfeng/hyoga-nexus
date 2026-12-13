"""Graph configuration of a knowledge base (``knowledge_bases.settings['graph']``).

``{"mode": "graphrag_light" | "graphrag_general" | "entity" | "microsoft_graphrag",
"store": "builtin" | <graph store id>, "model_id": <chat model version id>, "entity_types": [...],
"relation_types": [...], "instructions": "...", "language": "Chinese" | "English",
"concurrent_requests": 0 | 1..32, "batch_size": 1..1000, "max_tokens": 256..65536}``.
Validated when a base is created or updated; the capability catalog decides which modes and stores exist.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from nexus_knowledge import capabilities
from nexus_knowledge.graph.extract import Schema
from nexus_platform.configuration import knowledge_settings
from .microsoft import MODE

MODES = ('entity', 'graphrag_light', 'graphrag_general', MODE)
LANGUAGES = ('Chinese', 'English')
MAX_TYPES = 30


@dataclass(frozen=True)
class GraphConfig:
    mode: str
    store: str
    model_id: UUID
    schema: Schema
    cache_type: str = 'json'
    language: str = 'Chinese'
    concurrent_requests: int = 1
    batch_size: int = 100
    max_tokens: int = 8192


def parse(settings: dict[str, Any] | None, *, require_available: bool = True) -> GraphConfig:
    raw = (settings or {}).get('graph') or {}
    if not isinstance(raw, dict):
        raise ValueError('graph settings must be an object')
    mode = str(raw.get('mode') or 'graphrag_light')
    if mode not in MODES:
        raise ValueError(f'graph mode must be one of {", ".join(MODES)}')
    store = str(raw.get('store') or 'builtin')
    try:
        model = UUID(str(raw.get('model_id') or ''))
    except ValueError:
        raise ValueError('graph indexing needs a chat model (graph.model_id)') from None

    def types(key: str) -> tuple[str, ...]:
        value = raw.get(key) or []
        if not isinstance(value, list) or len(value) > MAX_TYPES:
            raise ValueError(f'graph.{key} must be a list of at most {MAX_TYPES} names')
        return tuple(dict.fromkeys(str(item).strip()[:64] for item in value if str(item).strip()))

    schema = Schema(types('entity_types'), types('relation_types'), str(raw.get('instructions') or '')[:4000])
    cache_type = 'json'
    language = 'Chinese'
    concurrent_requests = 1
    batch_size = 100
    max_tokens = 8192
    if mode == MODE:
        store = 'builtin'
        cache_type = str(raw.get('cache_type', 'json'))
        if cache_type not in ('json', 'memory', 'none'):
            raise ValueError('Microsoft GraphRAG cache must be json, memory or none')
        language = str(raw.get('language') or 'Chinese')
        if language not in LANGUAGES:
            raise ValueError('Microsoft GraphRAG language must be Chinese or English')
        value = raw.get('concurrent_requests', 0)
        if type(value) is not int or not 0 <= value <= 32:
            raise ValueError('Microsoft GraphRAG concurrent_requests must be an integer in [0, 32]')
        concurrent_requests = value or knowledge_settings().graph_concurrent_requests
        value = raw.get('batch_size', 100)
        if type(value) is not int or not 1 <= value <= 1000:
            raise ValueError('Microsoft GraphRAG batch_size must be an integer in [1, 1000]')
        batch_size = value
        value = raw.get('max_tokens', 8192)
        if type(value) is not int or not 256 <= value <= 65536:
            raise ValueError('Microsoft GraphRAG max_tokens must be an integer in [256, 65536]')
        max_tokens = value
    if require_available:
        capabilities.require_available('graph_mode', mode)
        capabilities.require_available('graph_store', 'builtin' if store == 'builtin' else 'neo4j')
    return GraphConfig(mode, store, model, schema, cache_type, language, concurrent_requests, batch_size, max_tokens)
