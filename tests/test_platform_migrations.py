from datetime import date, datetime, timezone

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from nexus_core.platform import new_id
from nexus_platform.persistence.models import (
    ActionGrantRecord,
    AgentRecord,
    Base,
    CronJobRecord,
    KnowledgeBaseRecord,
    MemoryCaptureSettingsRecord,
    MemorySpaceSettingsRecord,
    ModelDefaultRecord,
    ModelProfileRecord,
    NativePreferenceRecord,
    ResourceBindingRecord,
    RunRecord,
    SessionRecord,
    UsageLedgerRecord,
)


def _is_keyword_index(item):
    """FTS5 virtual tables and their shadow tables (memory_fts*) are created by the migration and by
    the metadata DDL event on SQLite; they are not ORM mappings, so schema comparison ignores them."""
    parts = item if isinstance(item, (list, tuple)) else [item]
    return any(str(getattr(part, 'name', part)).startswith('memory_fts') for part in parts)


def _unmapped_differences(connection):
    differences = []
    for op in compare_metadata(MigrationContext.configure(connection), Base.metadata):
        if isinstance(op, list):
            kept = [inner for inner in op if not _is_keyword_index(inner)]
            if kept:
                differences.append(kept)
        elif not _is_keyword_index(op):
            differences.append(op)
    return differences


def test_platform_migration_upgrade_downgrade_roundtrip(tmp_path):
    url = "sqlite:///" + str(tmp_path / "platform.db")
    config = Config("alembic.ini")
    config.attributes["database_url"] = url

    # Pre-cutover revisions roundtrip cleanly to base.
    command.upgrade(config, "9a3b5c7d9e1f")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    engine = create_engine(url)
    with engine.connect() as connection:
        tables = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            )
        }
        assert {
            "users",
            "tenant_memberships",
            "model_profiles",
            "agents",
            "agent_resource_bindings",
            "sessions",
            "runs",
            "run_events",
            "outbox_records",
            "skill_activations",
        } <= tables
        assert {"model_profile_versions", "agent_versions", "agent_draft_bindings"}.isdisjoint(tables)
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "e87ad051a009"
        assert _unmapped_differences(connection) == []
    engine.dispose()

    # Removing version tables is a one-way schema migration.
    with pytest.raises(NotImplementedError):
        command.downgrade(config, "9a3b5c7d9e1f")


def test_remove_model_agent_versioning_migration_preserves_populated_data(tmp_path):
    url = "sqlite:///" + str(tmp_path / "populated_cutover.db")
    config = Config("alembic.ini")
    config.attributes["database_url"] = url

    command.upgrade(config, "9a3b5c7d9e1f")
    engine = create_engine(url)
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    later = datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc)

    user_id = new_id()
    tenant_id = new_id()
    cred_id = new_id()
    chat_profile_id = new_id()
    chat_v1_id = new_id()
    chat_v2_id = new_id()
    embed_profile_id = new_id()
    embed_v1_id = new_id()
    agent_pub_id = new_id()
    agent_pub_v1_id = new_id()
    agent_pub_v2_id = new_id()
    agent_pub_only_id = new_id()
    agent_pub_only_v1_id = new_id()
    agent_draft_id = new_id()
    agent_archived_id = new_id()
    draft_binding_id = new_id()
    pub_only_binding_id = new_id()
    session_id = new_id()
    run_id = new_id()
    kb_id = new_id()
    usage_id = new_id()
    cron_id = new_id()
    grant_old_id = new_id()
    grant_new_id = new_id()

    metadata = sa.MetaData()
    t = lambda name: sa.Table(name, metadata, autoload_with=engine)

    with engine.begin() as conn:
        tables_before = {
            row[0] for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
        }
        assert {"model_profile_versions", "agent_versions", "agent_draft_bindings"} <= tables_before

        conn.execute(t("users").insert().values(
            id=user_id.hex, display_name="Owner", status="active",
            must_change_password=False, preferences={}, is_platform_admin=False, created_at=now,
        ))
        conn.execute(t("user_identities").insert().values(
            id=new_id().hex, user_id=user_id.hex, provider="test", scope="",
            external_id="mig-owner", created_at=now,
        ))
        conn.execute(t("tenants").insert().values(
            id=tenant_id.hex, name="Migrated Space", kind="enterprise", status="active",
            created_by=user_id.hex, created_at=now, updated_at=now,
        ))
        conn.execute(t("tenant_memberships").insert().values(
            tenant_id=tenant_id.hex, user_id=user_id.hex, role="owner", status="active",
            source="manual", joined_at=now,
        ))
        conn.execute(t("credential_references").insert().values(
            id=cred_id.hex, tenant_id=tenant_id.hex, backend="encrypted",
            handle=f"encrypted://{cred_id}", scope={"tenant_id": str(tenant_id)},
            status="active", created_at=now,
        ))

        # Model profiles + versions (chat has v1 and current v2; embedding has v1).
        conn.execute(t("model_profiles").insert().values([
            {
                "id": chat_profile_id.hex, "tenant_id": tenant_id.hex, "name": "Chat",
                "provider": "openai", "model_type": "chat", "current_version_id": chat_v2_id.hex,
                "created_by": user_id.hex, "created_at": now,
            },
            {
                "id": embed_profile_id.hex, "tenant_id": tenant_id.hex, "name": "Embed",
                "provider": "openai", "model_type": "embedding", "current_version_id": embed_v1_id.hex,
                "created_by": user_id.hex, "created_at": now,
            },
        ]))
        conn.execute(t("model_profile_versions").insert().values([
            {
                "id": chat_v1_id.hex, "profile_id": chat_profile_id.hex, "tenant_id": tenant_id.hex,
                "version": 1, "model_name": "gpt-4o", "options": {"temperature": 0.7},
                "credential_reference_id": None, "content_hash": "h1", "created_at": now,
            },
            {
                "id": chat_v2_id.hex, "profile_id": chat_profile_id.hex, "tenant_id": tenant_id.hex,
                "version": 2, "model_name": "gpt-5", "options": {"temperature": 0.2},
                "credential_reference_id": cred_id.hex, "content_hash": "h2", "created_at": later,
            },
            {
                "id": embed_v1_id.hex, "profile_id": embed_profile_id.hex, "tenant_id": tenant_id.hex,
                "version": 1, "model_name": "text-embed-3", "options": {},
                "credential_reference_id": cred_id.hex, "content_hash": "he1", "created_at": now,
            },
        ]))
        conn.execute(t("model_defaults").insert().values([
            {"tenant_id": tenant_id.hex, "scope_key": "tenant", "model_type": "chat", "version_id": chat_v2_id.hex},
            {"tenant_id": tenant_id.hex, "scope_key": "tenant", "model_type": "embedding", "version_id": embed_v1_id.hex},
        ]))

        conn.execute(t("platform_resources").insert().values([
            {
                "id": new_id().hex, "tenant_id": tenant_id.hex, "kind": "tool",
                "resource_id": "read_memory", "version_id": "v1", "active": True, "created_at": now,
            },
            {
                "id": new_id().hex, "tenant_id": tenant_id.hex, "kind": "tool",
                "resource_id": "search_knowledge", "version_id": "v1", "active": True, "created_at": now,
            },
        ]))

        # Agents: published (with draft changes + draft bindings), published-only (no draft bindings),
        # draft-only (becomes active), and archived (stays archived).
        conn.execute(t("agents").insert().values([
            {
                "id": agent_pub_id.hex, "tenant_id": tenant_id.hex, "name": "Published Agent",
                "description": "desc", "status": "published", "ownership": "enterprise",
                "draft_runtime_type": "native", "draft_instructions": "Latest instructions",
                "draft_model_profile_version_id": chat_v2_id.hex,
                "draft_budgets": {
                    "max_rounds": 10,
                    "behavior": {
                        "compaction_model_profile_version_id": str(chat_v1_id),
                        "vision_model_profile_version_id": str(chat_v2_id),
                        "fallback_models": [str(chat_v1_id), str(chat_v2_id)],
                    },
                    "memory": {
                        "capture_enabled": True,
                        "capture_model_version_id": str(chat_v2_id),
                    },
                },
                "published_version_id": agent_pub_v2_id.hex, "version_counter": 2,
                "created_by": user_id.hex, "created_at": now, "updated_at": later,
            },
            {
                "id": agent_pub_only_id.hex, "tenant_id": tenant_id.hex, "name": "Pub Bindings Agent",
                "description": "", "status": "published", "ownership": "personal",
                "draft_runtime_type": "native", "draft_instructions": "Keep published bindings",
                "draft_model_profile_version_id": None, "draft_budgets": {},
                "published_version_id": agent_pub_only_v1_id.hex, "version_counter": 1,
                "created_by": user_id.hex, "created_at": now, "updated_at": now,
            },
            {
                "id": agent_draft_id.hex, "tenant_id": tenant_id.hex, "name": "Draft Agent",
                "description": "", "status": "draft", "ownership": "personal",
                "draft_runtime_type": "native", "draft_instructions": "Draft instructions",
                "draft_model_profile_version_id": chat_v1_id.hex, "draft_budgets": {"max_rounds": 4},
                "published_version_id": None, "version_counter": 0,
                "created_by": user_id.hex, "created_at": now, "updated_at": now,
            },
            {
                "id": agent_archived_id.hex, "tenant_id": tenant_id.hex, "name": "Archived Agent",
                "description": "", "status": "archived", "ownership": "personal",
                "draft_runtime_type": "native", "draft_instructions": "Old",
                "draft_model_profile_version_id": chat_v1_id.hex, "draft_budgets": {},
                "published_version_id": None, "version_counter": 0,
                "created_by": user_id.hex, "created_at": now, "updated_at": now,
            },
        ]))
        conn.execute(t("agent_versions").insert().values([
            {
                "id": agent_pub_v1_id.hex, "agent_id": agent_pub_id.hex, "tenant_id": tenant_id.hex,
                "version": 1, "name": "Published Agent", "description": "desc",
                "runtime_type": "native", "instructions": "v1",
                "model_profile_version_id": chat_v1_id.hex, "budgets": {},
                "content_hash": "av1", "created_by": user_id.hex, "published_at": now,
            },
            {
                "id": agent_pub_v2_id.hex, "agent_id": agent_pub_id.hex, "tenant_id": tenant_id.hex,
                "version": 2, "name": "Published Agent", "description": "desc",
                "runtime_type": "native", "instructions": "v2",
                "model_profile_version_id": chat_v2_id.hex, "budgets": {},
                "content_hash": "av2", "created_by": user_id.hex, "published_at": later,
            },
            {
                "id": agent_pub_only_v1_id.hex, "agent_id": agent_pub_only_id.hex, "tenant_id": tenant_id.hex,
                "version": 1, "name": "Pub Bindings Agent", "description": "",
                "runtime_type": "native", "instructions": "Keep published bindings",
                "model_profile_version_id": chat_v1_id.hex, "budgets": {},
                "content_hash": "ap1", "created_by": user_id.hex, "published_at": now,
            },
        ]))
        conn.execute(t("agent_draft_bindings").insert().values(
            id=draft_binding_id.hex, agent_id=agent_pub_id.hex, kind="tool",
            resource_id="read_memory", resource_version_id="v1",
            source_tenant_id=tenant_id.hex, binding_config={"from": "draft"},
        ))
        conn.execute(t("agent_resource_bindings").insert().values([
            {
                "id": new_id().hex, "agent_version_id": agent_pub_v2_id.hex, "kind": "tool",
                "resource_id": "search_knowledge", "resource_version_id": "v1",
                "source_tenant_id": tenant_id.hex, "binding_config": {"from": "published"},
            },
            {
                "id": pub_only_binding_id.hex, "agent_version_id": agent_pub_only_v1_id.hex, "kind": "tool",
                "resource_id": "search_knowledge", "resource_version_id": "v1",
                "source_tenant_id": tenant_id.hex, "binding_config": {"from": "pub_only"},
            },
        ]))

        conn.execute(t("sessions").insert().values(
            id=session_id.hex, tenant_id=tenant_id.hex, owner_user_id=user_id.hex,
            agent_version_id=agent_pub_v1_id.hex, runtime_type="native", title="Legacy session",
            status="active", watermark=0, created_at=now, updated_at=now,
        ))
        conn.execute(t("runs").insert().values(
            id=run_id.hex, tenant_id=tenant_id.hex, session_id=session_id.hex,
            principal_id=user_id.hex, status="completed", idempotency_key="legacy-run",
            request_hash="reqhash", attempt=1, error_details={}, created_at=now,
            config_snapshot={
                "agent_version_id": str(agent_pub_v1_id),
                "agent_version": 1,
                "agent_content_hash": "av1",
                "model_profile_version_id": str(chat_v2_id),
                "model_profile_content_hash": "h2",
                "budgets": {
                    "behavior": {"compaction_model_profile_version_id": str(chat_v1_id)},
                    "memory": {"capture_model_version_id": str(chat_v2_id)},
                },
            },
        ))
        conn.execute(t("knowledge_bases").insert().values(
            id=kb_id.hex, tenant_id=tenant_id.hex, name="Legacy KB", description="",
            kb_type="document", ownership="enterprise", visibility="tenant",
            indexing={"vector": True, "keyword": True},
            embedding_model_version_id=embed_v1_id.hex, chunk_size=800, chunk_overlap=120,
            settings={
                "summary_model_id": str(chat_v2_id),
                "wiki_config": {"synthesis_model_id": str(chat_v1_id)},
                "rerank_config": {"model_id": str(chat_v2_id)},
            },
            status="active", pinned=False, created_by=user_id.hex, created_at=now, updated_at=now,
        ))
        conn.execute(t("memory_capture_settings").insert().values(
            tenant_id=tenant_id.hex, owner_user_id=user_id.hex, enabled=True,
            model_profile_version_id=chat_v2_id.hex, capacity_policy="reject",
            memory_enabled=True, updated_at=now,
        ))
        conn.execute(t("memory_space_settings").insert().values(
            tenant_id=tenant_id.hex, enabled=True, write_mode="auto",
            updated_by=user_id.hex, updated_at=now, extract_instructions="",
            embedding_model_version_id=embed_v1_id.hex, interest_threshold=3,
        ))
        conn.execute(t("usage_ledger").insert().values(
            id=usage_id.hex, tenant_id=tenant_id.hex, day=date(2026, 12, 8),
            user_id=user_id.hex, agent_id=agent_pub_id.hex, model_version_id=chat_v2_id.hex,
            runs=2, input_tokens=100, output_tokens=50, cache_read_tokens=0, cache_creation_tokens=0,
        ))
        conn.execute(t("cron_jobs").insert().values(
            id=cron_id.hex, tenant_id=tenant_id.hex, owner_user_id=user_id.hex,
            agent_version_id=agent_pub_v2_id.hex, session_id=session_id.hex,
            name="Daily", prompt="Run", rule={"kind": "interval", "seconds": 3600},
            timezone="UTC", state="active", next_run_at=later, last_error="",
            run_count=0, created_at=now,
        ))
        conn.execute(t("action_grants").insert().values([
            {
                "id": grant_old_id.hex, "tenant_id": tenant_id.hex, "principal_id": user_id.hex,
                "scope": "session", "scope_id": session_id.hex,
                "agent_version_id": agent_pub_v1_id.hex, "tool_name": "run_shell",
                "risk": "high", "created_at": now, "revoked_at": None,
            },
            {
                "id": grant_new_id.hex, "tenant_id": tenant_id.hex, "principal_id": user_id.hex,
                "scope": "session", "scope_id": session_id.hex,
                "agent_version_id": agent_pub_v2_id.hex, "tool_name": "run_shell",
                "risk": "high", "created_at": later, "revoked_at": None,
            },
        ]))
        conn.execute(t("native_preferences").insert().values(
            tenant_id=tenant_id.hex, user_id=user_id.hex, version=1,
            settings={"budgets": {}, "behavior": {"compaction_model_profile_version_id": str(chat_v1_id)}},
        ))

    command.upgrade(config, "head")

    with engine.connect() as connection:
        tables_after = {
            row[0] for row in connection.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
        }
        assert {"model_profile_versions", "agent_versions", "agent_draft_bindings"}.isdisjoint(tables_after)
        assert _unmapped_differences(connection) == []

    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with factory() as db:
        chat_profile = db.get(ModelProfileRecord, chat_profile_id)
        assert chat_profile.model_name == "gpt-5"
        assert chat_profile.options == {"temperature": 0.2}
        assert chat_profile.credential_reference_id == cred_id

        embed_profile = db.get(ModelProfileRecord, embed_profile_id)
        assert embed_profile.model_name == "text-embed-3"

        assert db.get(ModelDefaultRecord, (tenant_id, "tenant", "chat")).model_profile_id == chat_profile_id
        assert db.get(ModelDefaultRecord, (tenant_id, "tenant", "embedding")).model_profile_id == embed_profile_id

        pub_agent = db.get(AgentRecord, agent_pub_id)
        assert pub_agent.status == "active"
        assert pub_agent.instructions == "Latest instructions"
        assert pub_agent.model_profile_id == chat_profile_id
        assert pub_agent.budgets["behavior"]["compaction_model_profile_id"] == str(chat_profile_id)
        assert pub_agent.budgets["behavior"]["vision_model_profile_id"] == str(chat_profile_id)
        assert pub_agent.budgets["behavior"]["fallback_models"] == [str(chat_profile_id)]
        assert "compaction_model_profile_version_id" not in pub_agent.budgets["behavior"]
        assert pub_agent.budgets["memory"]["capture_model_id"] == str(chat_profile_id)
        assert "capture_model_version_id" not in pub_agent.budgets["memory"]

        pub_only_agent = db.get(AgentRecord, agent_pub_only_id)
        assert pub_only_agent.status == "active"
        assert pub_only_agent.model_profile_id == chat_profile_id

        assert db.get(AgentRecord, agent_draft_id).status == "active"
        assert db.get(AgentRecord, agent_archived_id).status == "archived"

        pub_bindings = db.scalars(
            select(ResourceBindingRecord).where(ResourceBindingRecord.agent_id == agent_pub_id)
        ).all()
        assert [(b.id, b.resource_id) for b in pub_bindings] == [(draft_binding_id, "read_memory")]

        pub_only_bindings = db.scalars(
            select(ResourceBindingRecord).where(ResourceBindingRecord.agent_id == agent_pub_only_id)
        ).all()
        assert [(b.id, b.resource_id) for b in pub_only_bindings] == [(pub_only_binding_id, "search_knowledge")]

        assert db.get(SessionRecord, session_id).agent_id == agent_pub_id

        snap = db.get(RunRecord, run_id).config_snapshot
        assert snap["agent_id"] == str(agent_pub_id)
        assert snap["model_profile_id"] == str(chat_profile_id)
        for removed_key in (
            "agent_version_id", "agent_version", "agent_content_hash",
            "model_profile_version_id", "model_profile_content_hash",
        ):
            assert removed_key not in snap
        assert snap["budgets"]["behavior"]["compaction_model_profile_id"] == str(chat_profile_id)
        assert snap["budgets"]["memory"]["capture_model_id"] == str(chat_profile_id)

        kb = db.get(KnowledgeBaseRecord, kb_id)
        assert kb.embedding_model_id == embed_profile_id
        assert kb.settings["summary_model_id"] == str(chat_profile_id)
        assert kb.settings["wiki_config"]["synthesis_model_id"] == str(chat_profile_id)
        assert kb.settings["rerank_config"]["model_id"] == str(chat_profile_id)

        assert db.get(MemoryCaptureSettingsRecord, (tenant_id, user_id)).model_profile_id == chat_profile_id
        assert db.get(MemorySpaceSettingsRecord, tenant_id).embedding_model_id == embed_profile_id
        assert db.get(UsageLedgerRecord, usage_id).model_profile_id == chat_profile_id
        assert db.get(CronJobRecord, cron_id).agent_id == agent_pub_id

        grants = {row.id: row for row in db.scalars(select(ActionGrantRecord)).all()}
        assert grants[grant_new_id].agent_id == agent_pub_id and grants[grant_new_id].revoked_at is None
        assert grants[grant_old_id].agent_id == agent_pub_id and grants[grant_old_id].revoked_at is not None

        pref = db.get(NativePreferenceRecord, (tenant_id, user_id))
        assert pref.settings["behavior"]["compaction_model_profile_id"] == str(chat_profile_id)
        assert "compaction_model_profile_version_id" not in pref.settings["behavior"]

    engine.dispose()


def test_skill_activation_migration_roundtrip(tmp_path):
    """新增启用关系可以单独回退，原技能和版本不变。"""
    config = Config('alembic.ini')
    url = config.attributes['database_url'] = 'sqlite:///' + str(tmp_path / 'activation.db')
    engine = create_engine(url)
    command.upgrade(config, 'd4f6a8c0b2e1')
    before = set(sa.inspect(engine).get_table_names())
    command.upgrade(config, 'e918c75d4a36')
    assert set(sa.inspect(engine).get_table_names()) == before | {'skill_activations'}
    assert len(sa.inspect(engine).get_foreign_keys('skill_activations')) == 2
    command.downgrade(config, 'd4f6a8c0b2e1')
    assert set(sa.inspect(engine).get_table_names()) == before
    engine.dispose()


def test_codex_modes_migration_writes_modes_and_terminates_legacy_runs(tmp_path):
    """空库、已有数据和重复升级都安全；旧协议在途 Run 终止，回退写回旧键。"""
    from nexus_core.platform import Principal
    from nexus_platform.agents.service import create_agent
    from nexus_platform.models.service import create_model_profile
    from nexus_platform.runs.service import create_run
    from nexus_platform.sessions.service import create_session
    from nexus_platform.tenants.service import create_tenant

    config = Config('alembic.ini')
    url = config.attributes['database_url'] = 'sqlite:///' + str(tmp_path / 'codex_modes.db')
    command.upgrade(config, 'e918c75d4a36')
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    principal = Principal('codex-migration', 'test')
    with factory() as db:
        tenant = create_tenant(db, principal, 'Modes Space')
        model = create_model_profile(db, principal, tenant.id, name='codex-model', provider='openai',
                                     model_name='gpt-5-codex', options={})
        custom = create_agent(
            db, principal, tenant.id, name='Custom', description='', runtime_type='codex',
            instructions='Role prompt', model_profile_id=model.id,
            budgets={'codex': {'mode': 'custom'}}, bindings=[],
        )
        original = create_agent(
            db, principal, tenant.id, name='Original', description='', runtime_type='codex',
            instructions='', model_profile_id=model.id,
            budgets={'codex': {'mode': 'original'}}, bindings=[],
        )
        native = create_agent(
            db, principal, tenant.id, name='Native', description='', runtime_type='native',
            instructions='Native role', model_profile_id=model.id, budgets={}, bindings=[],
        )
        session = create_session(db, principal, tenant.id, agent_id=custom.id)
        terminal = create_run(db, principal, tenant.id, session.id, message='old', idempotency_key='old')[0]
        native_session = create_session(db, principal, tenant.id, agent_id=native.id)
        native_run = create_run(db, principal, tenant.id, native_session.id, message='native',
                                idempotency_key='native')[0]
        custom_id, original_id, terminal_id, native_run_id = custom.id, original.id, terminal.id, native_run.id
    with factory() as db, db.begin():
        row = db.get(AgentRecord, custom_id)
        row.budgets = {**row.budgets, 'codex': {
            'instruction_mode': 'empty', 'startup_timeout_seconds': 20,
            'strict_isolation': True, 'network_access': False,
        }}
        row = db.get(AgentRecord, original_id)
        row.budgets = {**row.budgets, 'codex': {'instruction_mode': 'minimal'}}
    engine.dispose()

    command.upgrade(config, 'head')
    command.upgrade(config, 'head')  # 重复执行安全
    engine = create_engine(url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        custom_row = db.get(AgentRecord, custom_id)
        original_row = db.get(AgentRecord, original_id)
        limits = {'startup_timeout_seconds': 20, 'strict_isolation': True, 'network_access': False}
        assert custom_row.budgets['codex'] == {'mode': 'custom', **limits}
        assert original_row.budgets['codex'] == {'mode': 'original'}
        assert db.get(RunRecord, terminal_id).error_code == 'runtime_unavailable'
        assert db.get(RunRecord, native_run_id).status == 'queued'
    engine.dispose()

    command.downgrade(config, 'e918c75d4a36')
    engine = create_engine(url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        assert db.get(AgentRecord, custom_id).budgets['codex'] == {'instruction_mode': 'empty', **limits}
        assert db.get(AgentRecord, original_id).budgets['codex'] == {'instruction_mode': 'default'}
    engine.dispose()


def test_draft_and_schedule_roundtrip(tmp_path):
    """旧草稿经过升级和回退后仍能读取，重复升级不改变外键行为。"""
    config = Config("alembic.ini")
    url = config.attributes["database_url"] = "sqlite:///" + str(tmp_path / "draft.db")
    previous = "b2c3d4e5f6a7"
    command.upgrade(config, previous)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO skill_drafts "
                          "(tenant_id, agent_id, owner_user_id, name, skill_md, files, base_hash, updated_at) "
                          "VALUES (:t, :a, :u, 'demo', 'content', '{}', '', CURRENT_TIMESTAMP)"),
                     dict(t=new_id().hex, a=new_id().hex, u=new_id().hex))
    for _ in range(2):
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT draft_id, skill_md FROM skill_drafts")).one() == ("", "content")
            fk = next(k for k in sa.inspect(conn).get_foreign_keys("cron_jobs")
                      if k["constrained_columns"] == ["session_id"])
            assert fk["options"]["ondelete"] == "SET NULL"
        command.downgrade(config, previous)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT skill_md FROM skill_drafts")) == "content"
    engine.dispose()
