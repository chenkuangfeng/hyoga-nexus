# Design: Versioned Run Snapshots (`run_snapshots`)

## Data Model

Table `run_snapshots`:
- `id`: UUID PK
- `run_id`: UUID FK -> `runs.id` (`ON DELETE CASCADE`), not null
- `approval_id`: UUID nullable FK -> `action_approvals.id` (`ON DELETE SET NULL`)
- `snapshot_version`: Integer, not null
- `binding_hash`: String(64), not null
- `progress`: JSON, not null
- `created_at`: DateTime(timezone=True), not null
- Index `ix_run_snapshots_run_created` on `(run_id, created_at)`

## Snapshot Codec (`nexus_platform.runs.snapshots`)

Follows the same pattern as `nexus_platform.sessions.snapshot`:
- `RUN_SNAPSHOT_VERSION = 1`
- `MAX_RUN_SNAPSHOT_BYTES = 1024 * 1024`
- `MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}`
- `validate(payload)`: ensures plain JSON dict (no NaN, serializable) within size limit.
- `decode(version, payload)`: accepts `RUN_SNAPSHOT_VERSION` or versions in `MIGRATIONS`; raises `UnknownRunSnapshotVersion` for any other version.
- `record_waiting_approval(db, run, progress=...)`: creates and flushes a `RunSnapshotRecord`.
- `latest_for_run(db, run_id)`: returns the most recent `RunSnapshotRecord` ordered by `created_at DESC, id DESC`.

## Integration Points

1. **`runs/completion.py` (`_finish`)**:
   When `outcome.status == 'waiting_approval'`, read `NativeRunStateRecord.progress` (fallback `{}`), find the latest pending `ActionApprovalRecord` for `run.id` if any, and call `snapshots.record_waiting_approval(...)`.
2. **`runs/preparation.py`**:
   Load `snapshots.latest_for_run(db, run.id)`. If present:
   - Verify `snap.binding_hash == approvals.binding_hash(run)` -> else raise `RuntimeFault('run_snapshot_config_changed')`.
   - Decode `snap.progress` with `snapshots.decode(snap.snapshot_version, snap.progress)` -> if `UnknownRunSnapshotVersion`, raise `RuntimeFault('unknown_run_snapshot_version')`.
   - Use the decoded progress dict to build `RuntimeProgress` and extract `pending_call_ids`.
   If absent (initial run, `waiting_input`, or pre-migration rows), fall back to `NativeRunStateRecord.progress`.
