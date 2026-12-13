"""``[background]`` lane concurrency and lease settings."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from nexus_core.deployment import CONFIG_RELATIVE_PATH, DeploymentConfigError, section

_FILE = CONFIG_RELATIVE_PATH.as_posix()

LANES = ('knowledge', 'wiki', 'graph', 'memory', 'maintenance', 'delivery', 'automation')


@dataclass(frozen=True)
class BackgroundSettings:
    """Concurrency per lane plus lease and polling timings for one background worker."""

    knowledge_concurrency: int = 2
    wiki_concurrency: int = 1
    graph_concurrency: int = 1
    memory_concurrency: int = 1
    maintenance_concurrency: int = 1
    delivery_concurrency: int = 2
    automation_concurrency: int = 1
    lease_seconds: int = 60
    heartbeat_seconds: int = 20
    poll_interval_seconds: float = 1.0
    producer_interval_seconds: float = 2.0
    stop_timeout_seconds: float = 30.0

    @property
    def lanes(self) -> dict[str, int]:
        return {
            'knowledge': self.knowledge_concurrency,
            'wiki': self.wiki_concurrency,
            'graph': self.graph_concurrency,
            'memory': self.memory_concurrency,
            'maintenance': self.maintenance_concurrency,
            'delivery': self.delivery_concurrency,
            'automation': self.automation_concurrency,
        }

    @property
    def total_concurrency(self) -> int:
        return sum(self.lanes.values())


def _int(table: dict, key: str, default: int, minimum: int = 1, maximum: int = 64) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise DeploymentConfigError(f"{_FILE} [background].{key} must be an integer in [{minimum}, {maximum}]")
    return value


def _number(table: dict, key: str, default: float, minimum: float, maximum: float) -> float:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
        raise DeploymentConfigError(f"{_FILE} [background].{key} must be a number in [{minimum}, {maximum}]")
    return float(value)


def background_settings(path: Path | None = None) -> BackgroundSettings:
    """Read ``[background]``; legacy ``[knowledge].index_concurrency`` is a fallback only."""
    table = section('background', path)
    knowledge_default = 2
    if 'knowledge_concurrency' not in table:
        legacy = section('knowledge', path).get('index_concurrency')
        if legacy is not None:
            if isinstance(legacy, bool) or not isinstance(legacy, int) or not 1 <= legacy <= 8:
                raise DeploymentConfigError(f"{_FILE} [knowledge].index_concurrency must be an integer in [1, 8]")
            knowledge_default = legacy
    heartbeat = _int(table, 'heartbeat_seconds', 20, 5, 300)
    lease = _int(table, 'lease_seconds', 60, 15, 3600)
    if heartbeat >= lease:
        raise DeploymentConfigError(f"{_FILE} [background].heartbeat_seconds must be less than lease_seconds")
    return BackgroundSettings(
        knowledge_concurrency=_int(table, 'knowledge_concurrency', knowledge_default),
        wiki_concurrency=_int(table, 'wiki_concurrency', 1),
        graph_concurrency=_int(table, 'graph_concurrency', 1),
        memory_concurrency=_int(table, 'memory_concurrency', 1),
        maintenance_concurrency=_int(table, 'maintenance_concurrency', 1),
        delivery_concurrency=_int(table, 'delivery_concurrency', 2),
        automation_concurrency=_int(table, 'automation_concurrency', 1),
        lease_seconds=lease,
        heartbeat_seconds=heartbeat,
        poll_interval_seconds=_number(table, 'poll_interval_seconds', 1.0, 0.1, 60.0),
        producer_interval_seconds=_number(table, 'producer_interval_seconds', 2.0, 0.2, 300.0),
        stop_timeout_seconds=_number(table, 'stop_timeout_seconds', 30.0, 1.0, 3600.0),
    )
