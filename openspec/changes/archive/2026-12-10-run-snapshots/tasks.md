# Tasks: Run Snapshots (`run_snapshots`)

- [x] 1. Data model & Alembic migration
  - [x] 1.1 Add `RunSnapshotRecord` in `nexus_platform.persistence.models.run` and export in `models/__init__.py`
  - [x] 1.2 Add Alembic migration creating `run_snapshots` table and index
- [x] 2. Snapshot codec & lifecycle integration
  - [x] 2.1 Implement `nexus_platform.runs.snapshots` (`validate`, `decode`, `record_waiting_approval`, `latest_for_run`, `to_runtime_progress`)
  - [x] 2.2 Record `run_snapshots` in `runs.completion._finish` when `outcome.status == 'waiting_approval'`
  - [x] 2.3 Validate and restore from `run_snapshots` in `runs.preparation` (refusing unknown versions and binding hash mismatches)
- [x] 3. Tests & verification
  - [x] 3.1 Add unit & integration tests covering snapshot creation on `waiting_approval`, resume restoration, unknown version rejection, and binding hash mismatch rejection
  - [x] 3.2 Run Alembic upgrade/downgrade and targeted pytest suites
- [x] 4. Documentation & OpenSpec sync
  - [x] 4.1 Update `docs/roadmap.md` (2.8, 3.14) and `packages/platform/docs/design.md`
  - [x] 4.2 Sync OpenSpec specs and archive change
