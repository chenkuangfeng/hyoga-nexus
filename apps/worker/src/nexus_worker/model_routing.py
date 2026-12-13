"""Process-level model route identity and shared cooldown state for worker-scheduled work.

Interactive Runs, delegated tasks, compaction summaries and GraphRAG builds all live in the same worker process.
They must observe the same rate-limit cooldown for a model profile; otherwise a background build can keep hitting a
route that an interactive Run already found rate-limited (or vice versa). The registry contains no credentials and is
safe to share across the scheduler threads used by background jobs.
"""
from __future__ import annotations

from typing import Any

from nexus_runtimes.native.models.cooldown import CooldownRegistry

def _new_registry() -> CooldownRegistry:
    """Build a process registry with the deployment's optional static concurrency default."""
    from nexus_platform.configuration import model_concurrency_settings
    return CooldownRegistry(default_max_concurrency=model_concurrency_settings().max_concurrency)


_PROCESS_COOLDOWNS = _new_registry()


def process_cooldowns() -> CooldownRegistry:
    """Return the worker process's shared route cooldown/concurrency registry."""
    return _PROCESS_COOLDOWNS


def reset_process_cooldowns() -> None:
    """Replace the process registry (tests and explicit worker lifecycle resets)."""
    global _PROCESS_COOLDOWNS
    _PROCESS_COOLDOWNS = _new_registry()


def profile_route_key(model_profile_id: Any) -> str:
    """Stable, secret-free key shared by every caller of the same model profile."""
    return f'profile:{model_profile_id}'


def route_key(context) -> str:
    """Route key for a Native Run context, matching background GraphRAG calls for the same profile."""
    profile_id = getattr(context, 'model_profile_id', None)
    if profile_id:
        return profile_route_key(profile_id)
    credential = getattr(context, 'credential', None)
    model_name = getattr(context, 'model_name', '') or ''
    if credential is not None and getattr(credential, 'id', None):
        return f'cred:{credential.id}:model:{model_name}'
    return f'model:{model_name}'


def route_limit(options: dict | None) -> tuple[int, float]:
    """Extract optional positive concurrency and minimum request interval hints from profile options."""
    if not isinstance(options, dict):
        return (0, 0.0)
    raw_concurrency = options.get('max_concurrency', 0)
    concurrency = raw_concurrency if type(raw_concurrency) is int and raw_concurrency > 0 else 0
    raw_interval = options.get('min_request_interval_ms', 0)
    interval = float(raw_interval) / 1000.0 if type(raw_interval) in (int, float) and raw_interval > 0 else 0.0
    return (concurrency, interval)
