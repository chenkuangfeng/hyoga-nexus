# Delta Specification: Model Management

### MODIFIED Requirements

#### Requirement: Direct Model Profile Configuration Without Versioning
Model profiles SHALL store their active configuration (`model_name`, `options`, `credential_reference_id`, `updated_at`) directly on `model_profiles`, and updates SHALL modify the profile in place instead of appending version records.

- **Scenario**: Creating or updating a model profile via model settings or platform API
  - **WHEN** an authorized user creates or edits a model
  - **THEN** the platform persists the configuration directly on `model_profiles` and returns the profile `id` without `version_id` or `version`.
- **Scenario**: Configuring default models or referencing models from agents, knowledge bases, memory, and usage
  - **WHEN** a model is selected as default or referenced by another domain
  - **THEN** the system stores and authorizes `model_profile_id` (`model_profiles.id`).

### REMOVED Requirements

#### Requirement: Immutable Model Profile Version History
The `model_profile_versions` table, `ModelProfileVersionRecord`, `PUT /tenants/{tenant_id}/model-profiles/{profile_id}/versions`, and versioned model references (`version_id`, `model_profile_version_id`) are removed.
