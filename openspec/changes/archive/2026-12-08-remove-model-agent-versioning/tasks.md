# Tasks: Remove Model and Agent Versioning

- [x] 1. Persistence Models and Alembic Migration
  - [x] 1.1 Update ORM models (`agent.py`, `model.py`, `session.py`, `schedule.py`, `approval.py`, `skill.py`, `knowledge.py`, `memory.py`, `usage.py`, `models/__init__.py`)
  - [x] 1.2 Add Alembic migration to backfill data, rename columns/constraints, and drop `model_profile_versions`, `agent_versions`, `agent_draft_bindings`
- [x] 2. Backend Core, Platform, Runtimes, Tools, API, and Worker
  - [x] 2.1 Update `nexus_core` (`NativePolicy`, `ContextBuildInput`)
  - [x] 2.2 Refactor `nexus_platform` models, agents, authz, runs, sessions, schedule, channels, skills, knowledge, memory, usage, system
  - [x] 2.3 Refactor `nexus_runtimes`, `nexus_tools`, `apps/api`, and `apps/worker`
- [x] 3. Frontend (`apps/web`)
  - [x] 3.1 Refactor API clients, shared types, and form helpers in `apps/web/core`
  - [x] 3.2 Refactor views and components in `apps/web/enterprise` and `apps/web/workspace`, and i18n locales
  - [x] 3.3 Update frontend unit tests and E2E tests
- [x] 4. Verification, Docs, and Specs
  - [x] 4.1 Update and run backend tests including migration tests (empty DB + existing DB upgrade)
  - [x] 4.2 Run frontend unit tests and core `tsc --noEmit` (note: full `vue-tsc` and `vite build` hit SIGKILL due to 1.87 GB container RAM limit)
  - [x] 4.3 Update affected docs and sync/archive OpenSpec specs
