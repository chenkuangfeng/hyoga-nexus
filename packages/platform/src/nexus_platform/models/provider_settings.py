"""Scoped model settings and write-only, authenticated credential storage."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker
from nexus_core.platform import Principal, CredentialRef, new_id, utc_now

from nexus_platform.configuration import DatabaseConfigurationError, credential_encryption_key
from nexus_platform.errors import Forbidden, NotFound, ServiceUnavailable, Conflict
from nexus_platform.identity.service import resolve_user, require_tenant, require_membership
from nexus_platform.authz.permissions import require_api_permission
from nexus_platform.models.ports import CredentialLease, CredentialResolver
from nexus_platform.persistence.models import (
    ModelProviderRecord as Provider, ProviderModelRecord as Link, ModelDefaultRecord as Default,
    CredentialReferenceRecord as Credential, ModelProfileRecord as Profile,
    RunRecord, ProviderCredentialRecord as StoredKey,
    UserRecord, MembershipRecord, MemoryCaptureSettingsRecord, MemorySpaceSettingsRecord,
    AgentRecord, KnowledgeBaseRecord,
)
from nexus_platform.tenants.service import ADMIN_ROLES
from nexus_platform.authz.audit import audit
from nexus_platform.tenants.policies import personal_models_allowed


def cipher() -> Fernet:
    """Load the deployment Fernet key; raise ServiceUnavailable rather than generate a fallback.

    API and worker must share this key. Its value never leaves the credential adapter."""
    try:
        key = credential_encryption_key()
        if key is None:
            raise ServiceUnavailable('Credential encryption key is not configured correctly')
        return Fernet(key.encode('ascii'))
    except (DatabaseConfigurationError, ValueError, UnicodeError):
        raise ServiceUnavailable('Credential encryption key is not configured correctly') from None


def encrypt(value: str, credential_id: UUID) -> str:
    """Encrypt a secret bound to its credential ID; return an opaque database-safe token.

    Authentication covers both the reference and secret, so swapping encrypted rows fails closed."""
    return cipher().encrypt((str(credential_id) + '\n' + value).encode()).decode()


def decrypt(provider: StoredKey) -> str:
    """Resolve one authenticated stored secret in memory.

    The caller must first authorize the provider and reference. Invalid tokens or a different
    deployment key raise ServiceUnavailable without including ciphertext or secret values."""
    try:
        text = cipher().decrypt(provider.encrypted_key.encode()).decode()
        identity, secret = text.split('\n', 1)
        if identity != str(provider.credential_id):
            raise InvalidToken
        return secret
    except (InvalidToken, ValueError, UnicodeError):
        raise ServiceUnavailable('Stored credential cannot be decrypted') from None


def context(db: Session, principal: Principal, tenant_id: UUID) -> tuple[UserRecord, MembershipRecord]:
    """Resolve the authenticated user and active Tenant membership in the caller transaction."""
    user = resolve_user(db, principal)
    require_tenant(db, tenant_id)
    membership = require_membership(db, tenant_id, user.id)
    return user, membership


def provider_access(db: Session, tenant_id: UUID, user_id: UUID, provider_id: UUID, *, manage: bool = False) -> Provider:
    """Require an active provider in this Tenant and the caller’s personal scope.

    Reads hide private/disabled resources as NotFound. Management of shared providers
    additionally requires an administrator and locks the row for consistent updates."""
    row = db.scalar(select(Provider).where(Provider.id == provider_id).with_for_update()) if manage else db.get(Provider, provider_id)
    if not row or row.tenant_id != tenant_id or not row.active:
        raise NotFound('Provider unavailable')
    if row.owner_user_id is not None and row.owner_user_id != user_id:
        raise NotFound('Provider unavailable')
    if row.owner_user_id is not None and not personal_models_allowed(db, tenant_id):
        raise Forbidden('Your enterprise does not allow personal models')
    if manage and row.owner_user_id is None:
        require_membership(db, tenant_id, user_id)
        require_api_permission(db, tenant_id, user_id, "models:manage")
    return row


def authorize_model(db: Session, tenant_id: UUID, user_id: UUID, model_profile_id: UUID) -> Profile:
    """Check model profile, current credential, provider ownership and model availability.

    Shared by agent saves, Session/Run creation and execution so an Agent cannot grant personal Key access."""
    profile = db.get(Profile, model_profile_id)
    if not profile or profile.tenant_id != tenant_id:
        raise NotFound('Model unavailable')
    if profile.credential_reference_id:
        ref = db.get(Credential, profile.credential_reference_id)
        if not ref or ref.tenant_id != tenant_id or ref.status != 'active':
            raise NotFound('Model credential unavailable')
        secret = db.get(StoredKey, profile.credential_reference_id)
        if secret:
            provider_access(db, tenant_id, user_id, secret.provider_id)
    link = db.get(Link, profile.id)
    if link:
        if not link.active:
            raise NotFound('Model unavailable')
        provider_access(db, tenant_id, user_id, link.provider_id)
    return profile


@dataclass(frozen=True)
class CaptureModelCall:
    """Everything one memory-capture extraction needs. `lease` holds the owner's key in memory only."""
    model_name: str
    provider: str
    options: dict
    lease: CredentialLease


def owner_model_call(factory: sessionmaker[Session], *, tenant_id: UUID, owner_id: UUID, model_profile_id: UUID,
                     purpose: str, model_type: str | None = None) -> CaptureModelCall:
    """Authorize a model for its owner and resolve the owner's own key for one background call.

    Same checks as `capture_model_call` without the capture settings: active membership, current access
    to the model and its provider, an active encrypted key reference, and, when given, the model type
    (for example `embedding`). Audited as `credential.resolved` with `purpose`. Failures are sanitized NotFound.
    """
    with factory() as db, db.begin():
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, owner_id)
        profile = authorize_model(db, tenant_id, owner_id, model_profile_id)
        if model_type is not None and profile.model_type != model_type:
            raise NotFound('Model unavailable')
        ref = db.get(Credential, profile.credential_reference_id) if profile.credential_reference_id else None
        if not ref or ref.backend != 'encrypted' or ref.status != 'active' or ref.tenant_id != tenant_id:
            raise NotFound('Model credential unavailable')
        secret = db.get(StoredKey, ref.id)
        if not secret:
            raise NotFound('Model credential unavailable')
        provider_access(db, tenant_id, owner_id, secret.provider_id)
        audit(db, tenant_id, owner_id, 'credential.resolved', 'credential_reference', str(ref.id), {'purpose': purpose})
        return CaptureModelCall(model_name=profile.model_name, provider=profile.provider,
                                options=dict(profile.options),
                                lease=CredentialLease(decrypt(secret), utc_now() + timedelta(minutes=5)))


def capture_model_call(factory: sessionmaker[Session], *, tenant_id: UUID, owner_id: UUID,
                       model_profile_id: UUID, purpose: str = 'memory.capture',
                       require_enabled: bool = True) -> CaptureModelCall:
    """Authorize the capture model and resolve the owner's own key for one extraction call.

    Checks active membership, capture enabled with this exact model profile, current access to the model
    and its provider, and an active encrypted key reference. Audited as `credential.resolved`.
    """
    with factory() as db, db.begin():
        require_tenant(db, tenant_id)
        require_membership(db, tenant_id, owner_id)
        settings = db.get(MemoryCaptureSettingsRecord, (tenant_id, owner_id))
        if (settings is None or (require_enabled and not settings.enabled)
                or settings.model_profile_id != model_profile_id):
            raise NotFound('Model unavailable')
        profile = authorize_model(db, tenant_id, owner_id, model_profile_id)
        ref = db.get(Credential, profile.credential_reference_id) if profile.credential_reference_id else None
        if not ref or ref.backend != 'encrypted' or ref.status != 'active' or ref.tenant_id != tenant_id:
            raise NotFound('Model credential unavailable')
        secret = db.get(StoredKey, ref.id)
        if not secret:
            raise NotFound('Model credential unavailable')
        provider_access(db, tenant_id, owner_id, secret.provider_id)
        audit(db, tenant_id, owner_id, 'credential.resolved', 'credential_reference', str(ref.id),
              {'purpose': purpose})
        return CaptureModelCall(model_name=profile.model_name, provider=profile.provider,
                                options=dict(profile.options),
                                lease=CredentialLease(decrypt(secret), utc_now() + timedelta(minutes=5)))


def view(db: Session, row: Provider) -> dict[str, object]:
    """Project public provider metadata and active model profiles; never expose a Key."""
    models = []
    for link in db.scalars(select(Link).where(Link.provider_id == row.id, Link.active.is_(True))):
        profile = db.get(Profile, link.profile_id)
        options = dict(profile.options or {})
        display_name = options.pop('display_name', '') or profile.model_name
        models.append({'id': str(profile.id), 'name': profile.model_name, 'display_name': display_name,
                       'model_type': profile.model_type, 'options': options})
    return {'id': str(row.id), 'name': row.name, 'base_url': row.base_url,
            'scope': 'personal' if row.owner_user_id else 'tenant',
            'key_configured': True, 'key_mask': '••••••••', 'models': models}


def list_settings(db: Session, principal: Principal, tenant_id: UUID) -> dict[str, object]:
    """Return only visible providers, authorized defaults and the caller’s management capability.

    Unavailable defaults are omitted; no private configuration is returned to space administrators."""
    with db.begin():
        user, membership = context(db, principal, tenant_id)
        rows = db.scalars(select(Provider).where(Provider.tenant_id == tenant_id, Provider.active.is_(True)))
        providers = [view(db, row) for row in rows if row.owner_user_id in (None, user.id)]
        defaults: dict[str, dict[str, str]] = {}
        scopes = {str(user.id): 'personal', 'tenant': 'tenant'}
        for item in db.scalars(select(Default).where(Default.tenant_id == tenant_id, Default.scope_key.in_(list(scopes)))):
            try:
                authorize_model(db, tenant_id, user.id, item.model_profile_id)
                defaults.setdefault(scopes[item.scope_key], {})[item.model_type] = str(item.model_profile_id)
            except (NotFound, Forbidden):
                pass
        return {'providers': providers, 'defaults': defaults, 'can_manage_tenant': membership.role in ADMIN_ROLES}


def _create_provider(db: Session, tenant_id: UUID, owner_user_id: UUID | None, *,
                     name: str, base_url: str, api_key: str | None) -> Provider:
    """Persist the provider and its encrypted credential in the caller transaction."""
    if not api_key:
        raise ValueError('API Key is required')
    credential_id = new_id()
    row = Provider(id=new_id(), tenant_id=tenant_id,
        owner_user_id=owner_user_id,
        name=name, base_url=base_url, credential_id=credential_id,
        active=True)
    db.add(Credential(id=credential_id, tenant_id=tenant_id, backend='encrypted',
        handle='encrypted://' + str(credential_id), scope={'tenant_id': str(tenant_id)},
        status='active', created_at=utc_now()))
    db.flush()
    db.add(row)
    db.flush()
    db.add(StoredKey(credential_id=credential_id, provider_id=row.id, base_url=base_url,
                     encrypted_key=encrypt(api_key, credential_id)))
    db.flush()
    return row


def save_provider(db: Session, principal: Principal, tenant_id: UUID, *, name: str, base_url: str, scope: str, api_key: str | None, provider_id: UUID | None = None) -> dict[str, object]:
    """Create or update an authorized provider in one transaction and return public metadata.

    Address changes require a replacement Key and update linked model profiles in place.
    Same-address replacement rotates credentials for subsequent resolutions.
    Missing encryption configuration fails without persisting plaintext."""
    with db.begin():
        user, _ = context(db, principal, tenant_id)
        if provider_id:
            row = provider_access(db, tenant_id, user.id, provider_id, manage=True)
            if scope != ('personal' if row.owner_user_id else 'tenant'):
                raise Conflict('Provider scope cannot be changed')
        else:
            if scope == 'tenant':
                require_membership(db, tenant_id, user.id)
                require_api_permission(db, tenant_id, user.id, "models:manage")
            elif not personal_models_allowed(db, tenant_id):
                raise Forbidden('Your enterprise does not allow personal models')
            row = _create_provider(db, tenant_id, user.id if scope == 'personal' else None,
                                   name=name, base_url=base_url, api_key=api_key)
            audit(db, tenant_id, user.id, 'provider.saved', 'model_provider', str(row.id))
            return view(db, row)
        row.name = name
        now = utc_now()
        if row.base_url != base_url:
            if not api_key:
                raise ValueError('Changing API address requires a replacement Key')
            row.base_url = base_url
            credential_id = new_id()
            db.add(Credential(id=credential_id, tenant_id=tenant_id, backend='encrypted',
                handle='encrypted://' + str(credential_id), scope={'tenant_id': str(tenant_id)},
                status='active', created_at=now))
            db.flush()
            db.add(StoredKey(credential_id=credential_id, provider_id=row.id, base_url=base_url,
                             encrypted_key=encrypt(api_key, credential_id)))
            row.credential_id = credential_id
            db.flush()
            for link in db.scalars(select(Link).where(Link.provider_id == row.id, Link.active.is_(True))):
                profile = db.get(Profile, link.profile_id)
                _apply_model_config(profile, row, profile.model_name, {}, now=now)
        else:
            for link in db.scalars(select(Link).where(Link.provider_id == row.id, Link.active.is_(True))):
                profile = db.get(Profile, link.profile_id)
                profile.provider = row.name
        if api_key:
            for secret in db.scalars(select(StoredKey).where(StoredKey.provider_id == row.id, StoredKey.base_url == base_url)):
                secret.encrypted_key = encrypt(api_key, secret.credential_id)
        db.flush()
        audit(db, tenant_id, user.id, 'provider.saved', 'model_provider', str(row.id))
        return view(db, row)


def _merged_options(provider: Provider, existing_options: dict | None, model_options: dict | None) -> dict:
    options = dict(existing_options) if existing_options else {'protocol': 'openai_chat_completions'}
    options.update(model_options or {})
    if options.get('reasoning_effort') == '':
        options.pop('reasoning_effort')
    options['base_url'] = provider.base_url
    return options


def _apply_model_config(profile: Profile, provider: Provider, model_name: str, model_options: dict | None, *, now=None) -> None:
    profile.provider = provider.name
    profile.model_name = model_name
    profile.options = _merged_options(provider, profile.options, model_options)
    profile.credential_reference_id = provider.credential_id
    profile.updated_at = now or utc_now()


def _new_profile(db: Session, provider: Provider, user_id: UUID, model_type: str, model_name: str, options: dict) -> Profile:
    now = utc_now()
    profile = Profile(
        id=new_id(),
        tenant_id=provider.tenant_id,
        name='configured-' + str(new_id()),
        provider=provider.name,
        model_type=model_type,
        model_name=model_name,
        options=_merged_options(provider, None, options),
        credential_reference_id=provider.credential_id,
        created_by=user_id,
        created_at=now,
        updated_at=now,
    )
    db.add(profile)
    db.flush()
    db.add(Link(profile_id=profile.id, provider_id=provider.id, active=True))
    return profile


MAX_MODEL_DISPLAY_NAME = 160


def _settings_options(options: dict | None, display_name: str | None) -> dict:
    checked = validate_model_options(options or {})
    return checked if display_name is None else {**checked, 'display_name': display_name.strip()}


def create_enterprise_model_with_provider(
    db: Session, principal: Principal, tenant_id: UUID, *, provider_name: str, base_url: str,
    api_key: str, model_name: str, model_type: str, model_options: dict, display_name: str | None,
) -> dict[str, str]:
    """Create a shared provider and its first model under one authorization and transaction."""
    options = _settings_options(model_options, display_name)
    model_type = validate_model_type(model_type)
    with db.begin():
        user, _ = context(db, principal, tenant_id)
        require_api_permission(db, tenant_id, user.id, 'models:manage')
        provider = _create_provider(db, tenant_id, None, name=provider_name, base_url=base_url, api_key=api_key)
        audit(db, tenant_id, user.id, 'provider.saved', 'model_provider', str(provider.id))
        profile = _new_profile(db, provider, user.id, model_type, model_name, options)
        audit(db, provider.tenant_id, user.id, 'provider.model_saved', 'model_profile', str(profile.id),
              {'model_type': profile.model_type})
        return {'id': str(profile.id)}


@dataclass(frozen=True)
class ModelConnectionEdit:
    """Replacement connection for one enterprise model. Its Key is write-only."""

    name: str
    base_url: str
    api_key: str | None


def _edit_model_connection(db: Session, user_id: UUID, provider: Provider, link: Link,
                           connection: ModelConnectionEdit) -> Provider:
    """Bind the current profile to an updated connection."""
    if provider.owner_user_id is not None:
        raise NotFound('Provider unavailable')
    if connection.base_url != provider.base_url and connection.api_key is None:
        raise ValueError('Changing API address requires a replacement Key')
    if (connection.name, connection.base_url) == (provider.name, provider.base_url) and connection.api_key is None:
        return provider
    key = connection.api_key
    if key is None:
        key = decrypt(db.get(StoredKey, provider.credential_id))
    updated = _create_provider(db, provider.tenant_id, None, name=connection.name,
                               base_url=connection.base_url, api_key=key)
    link.provider_id = updated.id
    audit(db, provider.tenant_id, user_id, 'provider.saved', 'model_provider', str(updated.id))
    return updated


def save_model(db: Session, principal: Principal, tenant_id: UUID, provider_id: UUID, model_name: str,
               profile_id: UUID | None = None, model_options: dict | None = None, model_type: str = 'chat',
               *, display_name: str | None = None, connection: ModelConnectionEdit | None = None) -> dict[str, str]:
    """Create or update a provider-bound model profile in place after management authorization.

    Unknown, disabled or differently owned profiles raise NotFound.
    The capability type is fixed when the profile is created; changing it on edit is a Conflict."""
    model_options = _settings_options(model_options, display_name)
    model_type = validate_model_type(model_type)
    with db.begin():
        user, _ = context(db, principal, tenant_id)
        provider = provider_access(db, tenant_id, user.id, provider_id, manage=True)
        if profile_id:
            link = db.get(Link, profile_id)
            if not link or link.provider_id != provider.id or not link.active:
                raise NotFound('Model unavailable')
            profile = db.get(Profile, profile_id)
            if profile.model_type != model_type:
                raise Conflict('Model type cannot be changed; add a new model instead')
            if connection is not None:
                provider = _edit_model_connection(db, user.id, provider, link, connection)
            _apply_model_config(profile, provider, model_name, model_options)
        else:
            profile = _new_profile(db, provider, user.id, model_type, model_name, model_options)
        audit(db, provider.tenant_id, user.id, 'provider.model_saved', 'model_profile', str(profile.id),
              {'model_type': profile.model_type})
        return {'id': str(profile.id)}


def copy_enterprise_model(db: Session, principal: Principal, tenant_id: UUID, provider_id: UUID,
                          profile_id: UUID, suffix: str) -> dict[str, str]:
    """Copy a shared model to a new profile under the locked provider."""
    with db.begin():
        user, _ = context(db, principal, tenant_id)
        require_api_permission(db, tenant_id, user.id, 'models:manage')
        provider = provider_access(db, tenant_id, user.id, provider_id, manage=True)
        if provider.owner_user_id is not None:
            raise NotFound('Provider unavailable')
        link = db.get(Link, profile_id)
        if not link or link.provider_id != provider.id or not link.active:
            raise NotFound('Model unavailable')
        source = db.get(Profile, profile_id)
        label = (source.options or {}).get('display_name') or source.model_name
        profiles = db.scalars(
            select(Profile)
            .join(Link, Link.profile_id == Profile.id)
            .where(Link.provider_id == provider.id, Link.active.is_(True))
        )
        taken = {(row.options or {}).get('display_name') or row.model_name for row in profiles}
        for number in range(1, len(taken) + 2):
            tail = suffix if number == 1 else f'{suffix} {number}'
            display_name = f'{label[:MAX_MODEL_DISPLAY_NAME - len(tail)].rstrip()}{tail}'
            if display_name not in taken:
                break
        profile = _new_profile(db, provider, user.id, source.model_type, source.model_name,
                               {**(source.options or {}), 'display_name': display_name})
        audit(db, tenant_id, user.id, 'provider.model_copied', 'model_profile', str(profile.id),
              {'source_profile_id': str(profile_id), 'model_type': source.model_type})
        return {'id': str(profile.id)}


class ModelInUse(Conflict):
    """A shared model still has active configuration references."""

    code = 'model_in_use'

    def __init__(self, counts: dict[str, int]):
        super().__init__('Model is in use')
        self.details = counts


def _require_unused_model(db: Session, tenant_id: UUID, profile_id: UUID) -> None:
    """Count active uses of a model profile without exposing private resource names."""
    profile_hex = profile_id.hex
    agents = db.scalar(select(func.count()).select_from(AgentRecord).where(
        AgentRecord.tenant_id == tenant_id, AgentRecord.status != 'archived',
        AgentRecord.model_profile_id == profile_id,
    ))
    settings = KnowledgeBaseRecord.settings
    knowledge_model_ids = [settings['summary_model_id'].as_string(), settings['wiki_config']['synthesis_model_id'].as_string()]
    knowledge_model_ids.extend(settings[key]['model_id'].as_string() for key in (
        'graph_config', 'rerank_config', 'vlm_config', 'asr_config', 'question_generation_config',
        'auto_tag_config', 'profile_config',
    ))
    knowledge_bases = db.scalar(select(func.count()).select_from(KnowledgeBaseRecord).where(
        KnowledgeBaseRecord.tenant_id == tenant_id, KnowledgeBaseRecord.status == 'active',
        or_(KnowledgeBaseRecord.embedding_model_id == profile_id,
            *(func.replace(func.lower(value), '-', '') == profile_hex for value in knowledge_model_ids)),
    ))
    captures = db.scalar(select(func.count()).select_from(MemoryCaptureSettingsRecord).where(
        MemoryCaptureSettingsRecord.tenant_id == tenant_id, MemoryCaptureSettingsRecord.model_profile_id == profile_id,
    ))
    recall = db.scalar(select(func.count()).select_from(MemorySpaceSettingsRecord).where(
        MemorySpaceSettingsRecord.tenant_id == tenant_id, MemorySpaceSettingsRecord.embedding_model_id == profile_id,
    ))
    counts = {'agents': agents, 'knowledge_bases': knowledge_bases, 'memory': captures + recall}
    if any(counts.values()):
        raise ModelInUse(counts)


def disable(db: Session, principal: Principal, tenant_id: UUID, provider_id: UUID, profile_id: UUID | None = None,
            *, protect_references: bool = False) -> None:
    """Soft-disable a provider or model and clear every affected default atomically.

    Provider disablement revokes all its credential references; it cannot recall requests already
    received by the remote supplier."""
    with db.begin():
        user, _ = context(db, principal, tenant_id)
        provider = provider_access(db, tenant_id, user.id, provider_id, manage=True)
        links = list(db.scalars(select(Link).where(Link.provider_id == provider.id)))
        if profile_id:
            links = [link for link in links if link.profile_id == profile_id]
            if not links:
                raise NotFound('Model unavailable')
            if protect_references:
                if provider.owner_user_id is not None or not links[0].active:
                    raise NotFound('Model unavailable')
                _require_unused_model(db, tenant_id, profile_id)
        else:
            provider.active = False
            for secret in db.scalars(select(StoredKey).where(StoredKey.provider_id == provider.id)):
                db.get(Credential, secret.credential_id).status = 'revoked'
        for link in links:
            link.active = False
            for item in db.scalars(select(Default).where(Default.model_profile_id == link.profile_id)):
                db.delete(item)
        audit(db, tenant_id, user.id, 'provider.disabled', 'model_provider', str(provider.id))


def set_default(db: Session, principal: Principal, tenant_id: UUID, scope: str, model_profile_id: UUID | None, model_type: str = 'chat') -> None:
    """Set or clear the personal/space default for one model type to an authorized model profile.

    Space defaults require an administrator and cannot use a personal provider. A profile can only
    fill the slot of its own type."""
    model_type = validate_model_type(model_type)
    with db.begin():
        user, _ = context(db, principal, tenant_id)
        if scope == 'tenant':
            require_membership(db, tenant_id, user.id)
            require_api_permission(db, tenant_id, user.id, "models:manage")
        key = 'tenant' if scope == 'tenant' else str(user.id)
        row = db.get(Default, (tenant_id, key, model_type))
        if model_profile_id:
            profile = authorize_model(db, tenant_id, user.id, model_profile_id)
            if profile.model_type != model_type:
                raise Conflict('Model type does not match this default')
            link = db.get(Link, profile.id)
            if scope == 'tenant' and link and db.get(Provider, link.provider_id).owner_user_id:
                raise Forbidden('Personal models cannot be tenant defaults')
            if row:
                row.model_profile_id = model_profile_id
            else:
                db.add(Default(tenant_id=tenant_id, scope_key=key, model_type=model_type, model_profile_id=model_profile_id))
        elif row:
            db.delete(row)
        audit(db, tenant_id, user.id, 'model.default_changed', 'model_default', key, {'model_type': model_type})


class StoredCredentialResolver:
    """Resolve only credentials attached to an authorized, currently running task."""
    def __init__(self, factory: sessionmaker[Session], fallback: CredentialResolver | None):
        self.factory, self.fallback = factory, fallback

    def resolve(self, reference: CredentialRef, *, principal_id: UUID, run_id: UUID) -> CredentialLease:
        """Authorize Run, membership and exact model reference before decrypting or delegating."""
        if reference.backend != 'encrypted':
            if self.fallback is None:
                raise ServiceUnavailable('Credential backend is unavailable')
            return self.fallback.resolve(reference, principal_id=principal_id, run_id=run_id)
        with self.factory() as db, db.begin():
            run = db.get(RunRecord, run_id)
            if not run or run.status != 'running' or run.principal_id != principal_id or str(run.tenant_id) != reference.scope:
                raise Forbidden('Credential unavailable')
            require_tenant(db, run.tenant_id)
            require_membership(db, run.tenant_id, principal_id)
            secret = db.get(StoredKey, reference.id)
            provider = db.get(Provider, secret.provider_id) if secret else None
            if not provider:
                raise NotFound('Credential unavailable')
            provider_access(db, run.tenant_id, principal_id, provider.id)
            behavior = run.config_snapshot.get('budgets', {}).get('behavior', {})
            allowed_profiles = [
                run.config_snapshot['model_profile_id'],
                *behavior.get('fallback_models', []),
            ]
            if behavior.get('compaction_model_profile_id'):
                allowed_profiles.append(behavior['compaction_model_profile_id'])
            if behavior.get('vision_model_profile_id'):
                allowed_profiles.append(behavior['vision_model_profile_id'])
            profiles = [authorize_model(db, run.tenant_id, principal_id, UUID(identifier)) for identifier in allowed_profiles]
            if not any(profile.credential_reference_id == reference.id for profile in profiles):
                raise Forbidden('Credential unavailable')
            audit(db, run.tenant_id, principal_id, 'credential.resolved', 'credential_reference', str(reference.id))
            return CredentialLease(decrypt(secret), utc_now() + timedelta(minutes=5))


MODEL_TYPES = ('chat', 'embedding', 'rerank', 'vision', 'speech')


def validate_model_type(value: str) -> str:
    """Accept only the fixed capability types; anything else is a validation error, not a default."""
    if value not in MODEL_TYPES:
        raise ValueError('Unsupported model type')
    return value


def validate_model_options(options: dict) -> dict:
    """Whitelist user-visible protocol settings; addresses and secrets stay provider-owned."""
    allowed = {'protocol', 'stream', 'temperature', 'reasoning_effort', 'text_tools', 'rerank_api',
               'context_window_k', 'max_concurrency'}
    if set(options) - allowed:
        raise ValueError('Unsupported model option')
    if options.get('protocol', 'openai_chat_completions') not in ('openai_chat_completions', 'openai_responses', 'anthropic_messages'):
        raise ValueError('Unsupported model protocol')
    for name in ('stream', 'text_tools'):
        if name in options and type(options[name]) is not bool:
            raise ValueError('Model switches must be boolean')
    if 'temperature' in options:
        import math
        value = options['temperature']
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 2:
            raise ValueError('Temperature must be between 0 and 2')
    if 'context_window_k' in options and (type(options['context_window_k']) is not int
                                           or not 1 <= options['context_window_k'] <= 2000):
        raise ValueError('Context window must be an integer between 1K and 2000K')
    if 'max_concurrency' in options and (type(options['max_concurrency']) is not int
                                          or not 0 <= options['max_concurrency'] <= 1024):
        raise ValueError('Model max concurrency must be an integer in [0, 1024]')
    if options.get('reasoning_effort', '') not in ('', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
        raise ValueError('Unsupported reasoning effort')
    if options.get('rerank_api', 'cohere') not in ('cohere', 'tei', 'dashscope'):
        raise ValueError('Unsupported rerank protocol')
    return options
