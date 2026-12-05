"""Application-level authorized fallback resolution; Native transport never imports platform."""
from dataclasses import replace
from uuid import UUID
from nexus_core.native import NativePolicy
from nexus_core.platform import CredentialRef
from nexus_platform.models.provider_settings import authorize_model
from nexus_platform.persistence.models import CredentialReferenceRecord, ModelProfileRecord
from nexus_platform.identity.service import require_membership, require_tenant
from nexus_runtimes.native.models.retry import RetryModel
from nexus_runtimes.native.models.routing import RoutedModel


def routed_context(context, factory, identifier: str, *, agent_generation: bool = True):
    """Authorize a model version now and return the Run context rebuilt for that version.

    Called at construction time, so a grant revoked mid-Run stops the next use of the version.
    Raises PlatformError when the version, its credential, or the caller's membership is unavailable.
    ``agent_generation`` applies the agent's temperature and reasoning settings (fallback models);
    the compaction summarizer passes False and keeps the model profile's own options.
    """
    with factory() as db, db.begin():
        require_tenant(db, context.tenant_id)
        require_membership(db, context.tenant_id, context.principal_id)
        version = authorize_model(db, context.tenant_id, context.principal_id, UUID(identifier))
        profile = db.get(ModelProfileRecord, version.profile_id)
        ref = db.get(CredentialReferenceRecord, version.credential_reference_id) if version.credential_reference_id else None
        credential = CredentialRef(ref.id, ref.backend, ref.handle, str(context.tenant_id)) if ref else None
        # Agent generation settings apply to fallback models too, so a failover keeps the agent's temperature.
        from nexus_platform.agents.generation import merged_model_options
        options = merged_model_options(version.options, context.budgets) if agent_generation else version.options
        return replace(context, options=options, model_version_id=identifier,
                       model_name=version.model_name, provider=profile.provider, credential=credential)


def compaction_model(context, factory, resolver, identifier: str):
    """Build the configured summarizer for context compaction through the same authorized path (P3)."""
    from .native import configured_model
    from nexus_core.runtime.compaction import SummaryModelLimits
    from nexus_runtimes.native.models.summary import SummaryModel
    resolved = routed_context(context, factory, identifier, agent_generation=False)
    window = resolved.options.get('context_window_k', 0) * 1000
    return SummaryModel(configured_model(resolved, resolver), SummaryModelLimits(context_tokens=window, model_key=identifier))


def configured_routing(context, factory, resolver):
    """Recheck each fallback version and credential immediately before constructing its client."""
    from .native import configured_model
    policy = NativePolicy(**context.budgets.get('behavior', {}))
    initial = [configured_model(context, resolver)]
    def primary():
        return initial.pop() if initial else configured_model(context, resolver)
    factories = [primary]
    for identifier in policy.fallback_models:
        def fallback(identifier=identifier):
            return configured_model(routed_context(context, factory, identifier), resolver)
        factories.append(fallback)
    return RetryModel(RoutedModel(factories, spring_back_seconds=policy.routing_spring_seconds,
                                         max_retry_delay_seconds=policy.max_retry_delay_seconds), policy)
