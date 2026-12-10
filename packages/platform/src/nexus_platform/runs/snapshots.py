"""Versioned Run snapshots persisted when a Run suspends for action approval.

Follows the same versioning contract as ``nexus_platform.sessions.snapshot``:
- Snapshots hold plain JSON data only, bounded by ``MAX_RUN_SNAPSHOT_BYTES``.
- ``snapshot_version`` selects the decoder. Only ``RUN_SNAPSHOT_VERSION`` and entries
  in ``MIGRATIONS`` are accepted; unknown versions are refused rather than guessed.
- ``binding_hash`` ties the snapshot to ``run.config_snapshot`` at suspension time.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import fields
from typing import Any
from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from nexus_core.platform import new_id, utc_now
from nexus_core.runtime import RuntimeFault, RuntimeProgress
from nexus_platform.errors import PlatformError
from nexus_platform.persistence.models import (
    ActionApprovalRecord,
    NativeRunStateRecord,
    RunRecord,
    RunSnapshotRecord,
)
from nexus_platform.runs.approvals import binding_hash

RUN_SNAPSHOT_VERSION = 1
MAX_RUN_SNAPSHOT_BYTES = 1024 * 1024

_PROGRESS_FIELDS = frozenset(item.name for item in fields(RuntimeProgress))


class UnknownRunSnapshotVersion(PlatformError):
    """The stored run snapshot version has no decoder; it is refused, never guessed."""
    code = "unknown_run_snapshot_version"


class InvalidRunSnapshot(ValueError):
    """The snapshot payload is not plain JSON data or exceeds the size bound."""


#: Decoders from an older stored version to the current shape.
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def validate(payload: Any) -> dict[str, Any]:
    """Return ``payload`` if it is a plain JSON object within the size bound."""
    if not isinstance(payload, dict):
        raise InvalidRunSnapshot("run snapshot must be a JSON object")
    try:
        encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise InvalidRunSnapshot(f"run snapshot is not plain JSON data: {exc}") from exc
    if len(encoded.encode("utf-8")) > MAX_RUN_SNAPSHOT_BYTES:
        raise InvalidRunSnapshot("run snapshot exceeds the size bound")
    return payload


def decode(version: int | None, payload: dict[str, Any] | None) -> dict[str, Any]:
    """Bring a stored snapshot to the current shape, or refuse an unknown version."""
    if payload is None or version is None:
        raise UnknownRunSnapshotVersion(f"run snapshot version {version!r} is not supported")
    if version == RUN_SNAPSHOT_VERSION:
        return validate(payload)
    migrate = MIGRATIONS.get(version)
    if migrate is None:
        raise UnknownRunSnapshotVersion(f"run snapshot version {version} is not supported")
    return validate(migrate(payload))


def to_runtime_progress(payload: dict[str, Any] | None) -> RuntimeProgress:
    """Construct ``RuntimeProgress`` from a validated snapshot dictionary."""
    data = payload or {}
    filtered = {key: value for key, value in data.items() if key in _PROGRESS_FIELDS}
    return RuntimeProgress(**filtered)


def latest_for_run(db: Session, run_id: UUID) -> RunSnapshotRecord | None:
    """Return the most recent approval snapshot for ``run_id``, if any."""
    return db.scalar(
        select(RunSnapshotRecord)
        .where(RunSnapshotRecord.run_id == run_id)
        .order_by(desc(RunSnapshotRecord.created_at), desc(RunSnapshotRecord.id))
        .limit(1)
    )


def record_waiting_approval(
    db: Session,
    run: RunRecord,
    *,
    progress: dict[str, Any] | None = None,
) -> RunSnapshotRecord:
    """Persist an immutable versioned snapshot when ``run`` suspends for approval."""
    if progress is None:
        state_row = db.get(NativeRunStateRecord, run.id)
        progress = dict(state_row.progress) if state_row and state_row.progress else {}
    pending_approval_id = db.scalar(
        select(ActionApprovalRecord.id)
        .where(ActionApprovalRecord.run_id == run.id, ActionApprovalRecord.status == "pending")
        .order_by(desc(ActionApprovalRecord.created_at))
        .limit(1)
    )
    row = RunSnapshotRecord(
        id=new_id(),
        run_id=run.id,
        approval_id=pending_approval_id,
        snapshot_version=RUN_SNAPSHOT_VERSION,
        binding_hash=binding_hash(run),
        progress=validate(progress),
        created_at=utc_now(),
    )
    db.add(row)
    db.flush()
    return row


def restore_for_resume(
    db: Session,
    run: RunRecord,
    fallback_progress: dict[str, Any] | None,
) -> tuple[dict[str, Any], RuntimeProgress]:
    """Load and validate the latest approval snapshot, or fall back to ``native_run_states``."""
    snap = latest_for_run(db, run.id)
    if snap is not None:
        if snap.binding_hash != binding_hash(run):
            raise RuntimeFault("run_snapshot_config_changed")
        try:
            decoded = decode(snap.snapshot_version, snap.progress)
        except (UnknownRunSnapshotVersion, InvalidRunSnapshot) as exc:
            raise RuntimeFault("unknown_run_snapshot_version") from exc
        return decoded, to_runtime_progress(decoded)
    data = dict(fallback_progress or {})
    return data, to_runtime_progress(data)
