# Delta Spec: Run Snapshots

## ADDED Requirements

### Requirement: Versioned Run Snapshot Persistence on Approval Suspension
When a Run transitions to `waiting_approval`, the platform MUST persist an immutable `run_snapshots` record containing:
- `run_id` and optional `approval_id` (the pending approval that triggered suspension, if present)
- `snapshot_version` (integer, currently `1`)
- `binding_hash` (SHA-256 of `run.config_snapshot`, matching `approvals.binding_hash`)
- `progress` (plain JSON object representing `RuntimeProgress`, bounded by `MAX_RUN_SNAPSHOT_BYTES`)
- `created_at`

#### Scenario: Run suspends for approval
- **WHEN** a Run finishes a worker execution with `outcome.status == 'waiting_approval'`
- **THEN** a `run_snapshots` row is written in the same completion transaction with `snapshot_version = 1`, `binding_hash = binding_hash(run)`, and the Run's current `RuntimeProgress` payload.

### Requirement: Strict Version and Binding Validation on Resume
When preparing a Run for execution, if a `run_snapshots` record exists for that Run, the platform MUST decode and validate the latest snapshot before constructing `RuntimeProgress`.

#### Scenario: Valid snapshot resumes cleanly
- **WHEN** the latest `run_snapshots` row has a supported `snapshot_version` and `binding_hash` matching `run.config_snapshot`
- **THEN** `RuntimeProgress` is restored from the decoded snapshot payload.

#### Scenario: Unknown snapshot version is refused
- **WHEN** the latest `run_snapshots` row has an unsupported `snapshot_version`
- **THEN** decoding raises `UnknownRunSnapshotVersion` and preparation fails the Run cleanly (`unknown_run_snapshot_version`) without guessing or executing tools.

#### Scenario: Configuration mismatch is refused
- **WHEN** the latest `run_snapshots` row has a `binding_hash` different from `binding_hash(run)`
- **THEN** preparation fails the Run cleanly (`run_snapshot_config_changed`) without executing tools.
