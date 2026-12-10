# Proposal: Run Snapshots (`run_snapshots`) for Approval Suspension

## Motivation

`docs/roadmap.md` step 2.8 specifies two incremental platform migrations:
1. `action_grants` (separated from `resource_grants`) — already implemented in `2026-11-06-tool-call-hardening`.
2. `run_snapshots` — versioned run state snapshots persisted when a Run suspends for action approval (`waiting_approval`).

Currently, Native Run progress is overwritten in `native_run_states.progress` without a schema version, without immutable suspension snapshots, and without validating the progress format version or configuration binding hash on resume (`docs/roadmap.md` 3.14).

## Scope

- Add `run_snapshots` ORM model (`RunSnapshotRecord`) and Alembic migration (supporting SQLite and PostgreSQL).
- Add `nexus_platform.runs.snapshots` to validate, encode, decode/migrate, and record versioned `RuntimeProgress` snapshots.
- Record a versioned `run_snapshots` entry in `runs.completion._finish` whenever a Run transitions to `waiting_approval`.
- Validate `snapshot_version` and `binding_hash` in `runs.preparation` when resuming a Run that has a `run_snapshots` record; refuse unknown snapshot versions or mismatched config hashes instead of guessing.
- Update `docs/roadmap.md` (2.8, 3.14) and `packages/platform/docs/design.md`.

## Non-Goals

- Changing `action_grants` (already implemented and migrated).
- Replacing `native_run_states` for active/in-flight progress updates.
- Adding backward migration functions for hypothetical older `run_snapshots` versions (no v0 data exists).
