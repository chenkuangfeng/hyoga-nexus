# Delta Specification: Enterprise and Workspace Agent Administration

### MODIFIED Requirements

#### Requirement: Direct Agent Configuration Without Draft/Publish Versioning
Agents SHALL store their active configuration (`runtime_type`, `instructions`, `model_profile_id`, `budgets`) directly on `agents` and their resource bindings directly on `agent_resource_bindings(agent_id, ...)`. Agent status SHALL be `active` or `archived`.

- **Scenario**: Creating or updating an agent
  - **WHEN** a maintainer creates or updates an agent
  - **THEN** the platform validates runtime policy, model authorization, credentials, resource bindings, skill/knowledge dependencies, ownership, and binding scope in the same transaction and persists the agent as `active` immediately usable for sessions, runs, channels, and schedules.
- **Scenario**: Creating sessions, preparing context, granting tool approvals, and scheduling jobs
  - **WHEN** a user starts a session, warms conversation preparation, remembers a tool approval, or creates a scheduled job
  - **THEN** the platform references `agent_id` directly instead of `agent_version_id`.

### REMOVED Requirements

#### Requirement: Agent Draft/Publish Lifecycle and Version Snapshots
The `agent_versions` and `agent_draft_bindings` tables, `AgentVersionRecord`, `AgentDraftBindingRecord`, `POST /tenants/{tenant_id}/agents/{agent_id}/publish`, `agents:publish` API permission, `publish` agent permission, and `POST /tenants/{tenant_id}/agent-versions/{agent_version_id}/prepare` are removed.
