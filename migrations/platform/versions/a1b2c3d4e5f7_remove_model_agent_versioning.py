"""Remove model and agent version tables and flatten direct configuration references.

Drops ``model_profile_versions``, ``agent_versions`` and ``agent_draft_bindings``, moves active
model configuration onto ``model_profiles`` and active agent configuration onto ``agents`` and
``agent_resource_bindings(agent_id)``, and rewrites dependent foreign keys and JSON snapshots.

Revision ID: a1b2c3d4e5f7
Revises: 9a3b5c7d9e1f
"""
from __future__ import annotations

import json
from typing import Any, Sequence, Union
from uuid import UUID

from alembic import op
import sqlalchemy as sa

revision: str = 'a1b2c3d4e5f7'
down_revision: Union[str, None] = '9a3b5c7d9e1f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _norm_uuid(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return str(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return str(UUID(text))
    except ValueError:
        return text


def _load_json(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode('utf-8')
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _dump_json(conn: sa.Connection, value: Any) -> Any:
    return json.dumps(value, ensure_ascii=False)


def _map_model_id(raw: Any, mapping: dict[str, str]) -> Any:
    key = _norm_uuid(raw)
    if key is None:
        return raw
    return mapping.get(key, raw)


def _rewrite_behavior(behavior: dict[str, Any], model_map: dict[str, str]) -> dict[str, Any]:
    out = dict(behavior)
    if 'compaction_model_profile_version_id' in out:
        val = out.pop('compaction_model_profile_version_id')
        if not out.get('compaction_model_profile_id'):
            out['compaction_model_profile_id'] = _map_model_id(val, model_map) if val else ''
    if 'vision_model_profile_version_id' in out:
        val = out.pop('vision_model_profile_version_id')
        if not out.get('vision_model_profile_id'):
            out['vision_model_profile_id'] = _map_model_id(val, model_map) if val else ''
    if isinstance(out.get('fallback_models'), list):
        mapped = []
        for item in out['fallback_models']:
            resolved = _map_model_id(item, model_map)
            if resolved and resolved not in mapped:
                mapped.append(resolved)
        out['fallback_models'] = mapped
    return out


def _rewrite_budgets(budgets: Any, model_map: dict[str, str]) -> dict[str, Any]:
    data = _load_json(budgets)
    if not isinstance(data, dict):
        return {}
    out = dict(data)
    if isinstance(out.get('behavior'), dict):
        out['behavior'] = _rewrite_behavior(out['behavior'], model_map)
    if isinstance(out.get('memory'), dict):
        mem = dict(out['memory'])
        if 'capture_model_version_id' in mem:
            val = mem.pop('capture_model_version_id')
            if not mem.get('capture_model_id'):
                mem['capture_model_id'] = _map_model_id(val, model_map) if val else None
        out['memory'] = mem
    return out


def _rewrite_kb_settings(settings: Any, model_map: dict[str, str]) -> dict[str, Any]:
    data = _load_json(settings)
    if not isinstance(data, dict):
        return {}
    out = dict(data)
    if out.get('summary_model_id'):
        out['summary_model_id'] = _map_model_id(out['summary_model_id'], model_map)
    wiki = out.get('wiki_config')
    if isinstance(wiki, dict) and wiki.get('synthesis_model_id'):
        wiki = dict(wiki)
        wiki['synthesis_model_id'] = _map_model_id(wiki['synthesis_model_id'], model_map)
        out['wiki_config'] = wiki
    for key in (
        'graph_config', 'rerank_config', 'vlm_config', 'asr_config',
        'question_generation_config', 'auto_tag_config', 'profile_config',
    ):
        section = out.get(key)
        if isinstance(section, dict) and section.get('model_id'):
            section = dict(section)
            section['model_id'] = _map_model_id(section['model_id'], model_map)
            out[key] = section
    return out


def _drop_fks_to(conn: sa.Connection, table_name: str, referred_tables: set[str], columns: set[str] | None = None) -> None:
    """Drop foreign keys on PostgreSQL where batch_alter_table does not recreate the table."""
    if conn.dialect.name == 'sqlite':
        return
    insp = sa.inspect(conn)
    for fk in insp.get_foreign_keys(table_name):
        if fk['referred_table'] in referred_tables and fk['name']:
            if columns is None or set(fk['constrained_columns']) & columns:
                op.drop_constraint(fk['name'], table_name, type_='foreignkey')


def _raw_id_value(conn: sa.Connection, canonical: str | None) -> Any:
    if canonical is None:
        return None
    if conn.dialect.name == 'sqlite':
        return UUID(canonical).hex
    return UUID(canonical)


def upgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        # Table recreations below drop old tables and rewrite FKs in one migration step.
        conn.execute(sa.text('PRAGMA foreign_keys=OFF'))

    try:
        # 1. Collect version -> entity mappings before altering any tables.
        model_versions = conn.execute(sa.text(
            'SELECT id, profile_id, version, model_name, options, credential_reference_id, created_at '
            'FROM model_profile_versions ORDER BY version DESC'
        )).mappings().all()
        model_version_to_profile: dict[str, str] = {}
        latest_model_version_by_profile: dict[str, dict[str, Any]] = {}
        model_version_by_id: dict[str, dict[str, Any]] = {}
        for row in model_versions:
            vid = _norm_uuid(row['id'])
            pid = _norm_uuid(row['profile_id'])
            if vid and pid:
                model_version_to_profile[vid] = pid
                model_version_by_id[vid] = dict(row)
                latest_model_version_by_profile.setdefault(pid, dict(row))

        agent_versions = conn.execute(sa.text(
            'SELECT id, agent_id, version, runtime_type, instructions, model_profile_version_id, budgets '
            'FROM agent_versions ORDER BY version DESC'
        )).mappings().all()
        agent_version_to_agent: dict[str, str] = {}
        agent_version_by_id: dict[str, dict[str, Any]] = {}
        for row in agent_versions:
            vid = _norm_uuid(row['id'])
            aid = _norm_uuid(row['agent_id'])
            if vid and aid:
                agent_version_to_agent[vid] = aid
                agent_version_by_id[vid] = dict(row)

        # 2. Flatten model_profiles.
        profile_rows = conn.execute(sa.text(
            'SELECT id, current_version_id, created_at FROM model_profiles'
        )).mappings().all()

        with op.batch_alter_table('model_profiles') as batch:
            batch.add_column(sa.Column('model_name', sa.String(160), nullable=False, server_default=''))
            batch.add_column(sa.Column('options', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
            batch.add_column(sa.Column('credential_reference_id', sa.Uuid(), nullable=True))
            batch.add_column(sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True))

        for row in profile_rows:
            pid = _norm_uuid(row['id'])
            cur_vid = _norm_uuid(row['current_version_id'])
            chosen = (model_version_by_id.get(cur_vid) if cur_vid else None) or latest_model_version_by_profile.get(pid)
            model_name = chosen['model_name'] if chosen else ''
            options = _load_json(chosen['options']) if chosen else {}
            if not isinstance(options, dict):
                options = {}
            cred_id = chosen['credential_reference_id'] if chosen else None
            updated_at = chosen['created_at'] if chosen else row['created_at']
            conn.execute(
                sa.text(
                    'UPDATE model_profiles SET model_name = :model_name, options = :options, '
                    'credential_reference_id = :cred_id, updated_at = :updated_at WHERE id = :id'
                ),
                {
                    'model_name': model_name,
                    'options': _dump_json(conn, options),
                    'cred_id': cred_id,
                    'updated_at': updated_at,
                    'id': row['id'],
                },
            )

        with op.batch_alter_table('model_profiles') as batch:
            batch.alter_column('model_name', server_default=None)
            batch.alter_column('options', server_default=None)
            batch.alter_column('updated_at', nullable=False)
            batch.drop_column('current_version_id')
            batch.create_foreign_key(
                'fk_model_profiles_credential_tenant',
                'credential_references',
                ['credential_reference_id', 'tenant_id'],
                ['id', 'tenant_id'],
                ondelete='RESTRICT',
            )

        # 3. Rewrite model_defaults: version_id -> model_profile_id.
        default_rows = conn.execute(sa.text(
            'SELECT tenant_id, scope_key, model_type, version_id FROM model_defaults'
        )).mappings().all()
        op.drop_table('model_defaults')
        op.create_table(
            'model_defaults',
            sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id'), nullable=False),
            sa.Column('scope_key', sa.String(36), nullable=False),
            sa.Column('model_type', sa.String(16), nullable=False, server_default='chat'),
            sa.Column('model_profile_id', sa.Uuid(), sa.ForeignKey('model_profiles.id'), nullable=False),
            sa.PrimaryKeyConstraint('tenant_id', 'scope_key', 'model_type', name='pk_model_defaults'),
        )
        for row in default_rows:
            mapped_pid = model_version_to_profile.get(_norm_uuid(row['version_id']) or '')
            if mapped_pid:
                conn.execute(
                    sa.text(
                        'INSERT INTO model_defaults (tenant_id, scope_key, model_type, model_profile_id) '
                        'VALUES (:tenant_id, :scope_key, :model_type, :model_profile_id)'
                    ),
                    {
                        'tenant_id': row['tenant_id'],
                        'scope_key': row['scope_key'],
                        'model_type': row['model_type'],
                        'model_profile_id': _raw_id_value(conn, mapped_pid),
                    },
                )

        # 4. Rewrite model references in knowledge_bases, memory tables, usage_ledger, native_preferences.
        kb_rows = conn.execute(sa.text(
            'SELECT id, embedding_model_version_id, settings FROM knowledge_bases'
        )).mappings().all()
        with op.batch_alter_table('knowledge_bases') as batch:
            batch.alter_column('embedding_model_version_id', new_column_name='embedding_model_id')
        for row in kb_rows:
            old_emb = _norm_uuid(row['embedding_model_version_id'])
            new_emb = _raw_id_value(conn, model_version_to_profile.get(old_emb, old_emb)) if old_emb else None
            new_settings = _rewrite_kb_settings(row['settings'], model_version_to_profile)
            conn.execute(
                sa.text('UPDATE knowledge_bases SET embedding_model_id = :emb, settings = :settings WHERE id = :id'),
                {'emb': new_emb, 'settings': _dump_json(conn, new_settings), 'id': row['id']},
            )

        cap_rows = conn.execute(sa.text(
            'SELECT tenant_id, owner_user_id, model_profile_version_id FROM memory_capture_settings'
        )).mappings().all()
        with op.batch_alter_table('memory_capture_settings') as batch:
            batch.alter_column('model_profile_version_id', new_column_name='model_profile_id')
        for row in cap_rows:
            old_mid = _norm_uuid(row['model_profile_version_id'])
            if old_mid and old_mid in model_version_to_profile:
                conn.execute(
                    sa.text(
                        'UPDATE memory_capture_settings SET model_profile_id = :mid '
                        'WHERE tenant_id = :tid AND owner_user_id = :uid'
                    ),
                    {'mid': _raw_id_value(conn, model_version_to_profile[old_mid]),
                     'tid': row['tenant_id'], 'uid': row['owner_user_id']},
                )

        space_mem_rows = conn.execute(sa.text(
            'SELECT tenant_id, embedding_model_version_id FROM memory_space_settings'
        )).mappings().all()
        with op.batch_alter_table('memory_space_settings') as batch:
            batch.alter_column('embedding_model_version_id', new_column_name='embedding_model_id')
        for row in space_mem_rows:
            old_mid = _norm_uuid(row['embedding_model_version_id'])
            if old_mid and old_mid in model_version_to_profile:
                conn.execute(
                    sa.text('UPDATE memory_space_settings SET embedding_model_id = :mid WHERE tenant_id = :tid'),
                    {'mid': _raw_id_value(conn, model_version_to_profile[old_mid]), 'tid': row['tenant_id']},
                )

        emb_rows = conn.execute(sa.text(
            'SELECT entry_id, version, model_version_id, tenant_id, owner_user_id, dims, vector, created_at '
            'FROM memory_embeddings ORDER BY created_at DESC'
        )).mappings().all()
        op.drop_index('ix_memory_embeddings_owner_model', table_name='memory_embeddings')
        op.drop_table('memory_embeddings')
        op.create_table(
            'memory_embeddings',
            sa.Column('entry_id', sa.Uuid(), sa.ForeignKey('memory_entries.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('version', sa.Integer(), primary_key=True),
            sa.Column('model_profile_id', sa.Uuid(), primary_key=True),
            sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
            sa.Column('owner_user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('dims', sa.Integer(), nullable=False),
            sa.Column('vector', sa.JSON(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index('ix_memory_embeddings_owner_model', 'memory_embeddings',
                        ['tenant_id', 'owner_user_id', 'model_profile_id'])
        seen_emb: set[tuple[str, int, str]] = set()
        for row in emb_rows:
            old_mid = _norm_uuid(row['model_version_id'])
            new_mid = model_version_to_profile.get(old_mid or '', old_mid)
            key = (_norm_uuid(row['entry_id']) or '', int(row['version']), new_mid or '')
            if key in seen_emb or not new_mid:
                continue
            seen_emb.add(key)
            conn.execute(
                sa.text(
                    'INSERT INTO memory_embeddings '
                    '(entry_id, version, model_profile_id, tenant_id, owner_user_id, dims, vector, created_at) '
                    'VALUES (:entry_id, :version, :model_profile_id, :tenant_id, :owner_user_id, :dims, :vector, :created_at)'
                ),
                {
                    'entry_id': row['entry_id'], 'version': row['version'],
                    'model_profile_id': _raw_id_value(conn, new_mid),
                    'tenant_id': row['tenant_id'], 'owner_user_id': row['owner_user_id'],
                    'dims': row['dims'], 'vector': _dump_json(conn, _load_json(row['vector'])),
                    'created_at': row['created_at'],
                },
            )

        usage_rows = conn.execute(sa.text('SELECT id, model_version_id FROM usage_ledger')).mappings().all()
        with op.batch_alter_table('usage_ledger') as batch:
            batch.alter_column('model_version_id', new_column_name='model_profile_id')
        for row in usage_rows:
            old_mid = _norm_uuid(row['model_version_id'])
            if old_mid and old_mid in model_version_to_profile:
                conn.execute(
                    sa.text('UPDATE usage_ledger SET model_profile_id = :mid WHERE id = :id'),
                    {'mid': _raw_id_value(conn, model_version_to_profile[old_mid]), 'id': row['id']},
                )

        pref_rows = conn.execute(sa.text(
            'SELECT tenant_id, user_id, settings FROM native_preferences'
        )).mappings().all()
        for row in pref_rows:
            settings_data = _load_json(row['settings'])
            if isinstance(settings_data, dict) and isinstance(settings_data.get('behavior'), dict):
                settings_data = dict(settings_data)
                settings_data['behavior'] = _rewrite_behavior(settings_data['behavior'], model_version_to_profile)
                conn.execute(
                    sa.text(
                        'UPDATE native_preferences SET settings = :settings '
                        'WHERE tenant_id = :tid AND user_id = :uid'
                    ),
                    {'settings': _dump_json(conn, settings_data), 'tid': row['tenant_id'], 'uid': row['user_id']},
                )

        # 5. Flatten agents table.
        agent_rows = conn.execute(sa.text(
            'SELECT id, status, draft_runtime_type, draft_instructions, draft_model_profile_version_id, '
            'draft_budgets, published_version_id FROM agents'
        )).mappings().all()

        _drop_fks_to(conn, 'agents', {'model_profile_versions'})
        with op.batch_alter_table('agents') as batch:
            batch.drop_constraint('ck_agents_status', type_='check')
            batch.add_column(sa.Column('runtime_type', sa.String(48), nullable=False, server_default='native'))
            batch.add_column(sa.Column('instructions', sa.Text(), nullable=False, server_default=''))
            batch.add_column(sa.Column('model_profile_id', sa.Uuid(), nullable=True))
            batch.add_column(sa.Column('budgets', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))

        agent_published_map: dict[str, str | None] = {}
        for row in agent_rows:
            aid = _norm_uuid(row['id'])
            pub_vid = _norm_uuid(row['published_version_id'])
            if aid:
                agent_published_map[aid] = pub_vid
            pub = agent_version_by_id.get(pub_vid) if pub_vid else None
            old_model_vid = _norm_uuid(row['draft_model_profile_version_id']) or (
                _norm_uuid(pub['model_profile_version_id']) if pub else None
            )
            new_model_pid = model_version_to_profile.get(old_model_vid or '', old_model_vid) if old_model_vid else None
            new_status = 'archived' if row['status'] == 'archived' else 'active'
            new_budgets = _rewrite_budgets(row['draft_budgets'], model_version_to_profile)
            conn.execute(
                sa.text(
                    'UPDATE agents SET status = :status, runtime_type = :runtime_type, '
                    'instructions = :instructions, model_profile_id = :model_profile_id, budgets = :budgets '
                    'WHERE id = :id'
                ),
                {
                    'status': new_status,
                    'runtime_type': row['draft_runtime_type'] or 'native',
                    'instructions': row['draft_instructions'] or '',
                    'model_profile_id': _raw_id_value(conn, new_model_pid),
                    'budgets': _dump_json(conn, new_budgets),
                    'id': row['id'],
                },
            )

        with op.batch_alter_table('agents') as batch:
            batch.alter_column('runtime_type', server_default=None)
            batch.alter_column('instructions', server_default=None)
            batch.alter_column('budgets', server_default=None)
            batch.drop_column('draft_runtime_type')
            batch.drop_column('draft_instructions')
            batch.drop_column('draft_model_profile_version_id')
            batch.drop_column('draft_budgets')
            batch.drop_column('published_version_id')
            batch.drop_column('version_counter')
            batch.create_check_constraint('ck_agents_status', "status IN ('active', 'archived')")
            batch.create_foreign_key(
                'fk_agents_model_profile_tenant',
                'model_profiles',
                ['model_profile_id', 'tenant_id'],
                ['id', 'tenant_id'],
                ondelete='RESTRICT',
            )

        # 6. Merge agent_draft_bindings and agent_resource_bindings onto agent_resource_bindings(agent_id).
        draft_bindings = conn.execute(sa.text(
            'SELECT id, agent_id, kind, resource_id, resource_version_id, source_tenant_id, binding_config '
            'FROM agent_draft_bindings'
        )).mappings().all()
        published_bindings = conn.execute(sa.text(
            'SELECT id, agent_version_id, kind, resource_id, resource_version_id, source_tenant_id, binding_config '
            'FROM agent_resource_bindings'
        )).mappings().all()

        draft_by_agent: dict[str, list[dict[str, Any]]] = {}
        for row in draft_bindings:
            aid = _norm_uuid(row['agent_id'])
            if aid:
                draft_by_agent.setdefault(aid, []).append(dict(row))

        pub_by_version: dict[str, list[dict[str, Any]]] = {}
        for row in published_bindings:
            vid = _norm_uuid(row['agent_version_id'])
            if vid:
                pub_by_version.setdefault(vid, []).append(dict(row))

        merged_bindings: list[dict[str, Any]] = []
        kept_binding_ids: set[str] = set()
        for aid, pub_vid in agent_published_map.items():
            chosen_rows = draft_by_agent.get(aid)
            if not chosen_rows and pub_vid:
                chosen_rows = pub_by_version.get(pub_vid, [])
            seen_keys: set[tuple[str, str, str, str]] = set()
            for row in chosen_rows or []:
                dedup_key = (
                    row['kind'],
                    row['resource_id'],
                    row['resource_version_id'] or '',
                    _norm_uuid(row['source_tenant_id']) or '',
                )
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                bid = _norm_uuid(row['id'])
                if bid:
                    kept_binding_ids.add(bid)
                merged_bindings.append({
                    'id': row['id'],
                    'agent_id': _raw_id_value(conn, aid),
                    'kind': row['kind'],
                    'resource_id': row['resource_id'],
                    'resource_version_id': row['resource_version_id'] or '',
                    'source_tenant_id': row['source_tenant_id'],
                    'binding_config': _dump_json(conn, _load_json(row['binding_config']) or {}),
                })

        # Detach tool_invocations pointing at removed binding rows before rewriting agent_resource_bindings.
        inv_rows = conn.execute(sa.text(
            'SELECT id, resource_binding_id FROM tool_invocations WHERE resource_binding_id IS NOT NULL'
        )).mappings().all()
        for row in inv_rows:
            if _norm_uuid(row['resource_binding_id']) not in kept_binding_ids:
                conn.execute(
                    sa.text('UPDATE tool_invocations SET resource_binding_id = NULL WHERE id = :id'),
                    {'id': row['id']},
                )

        conn.execute(sa.text('DELETE FROM agent_resource_bindings'))
        _drop_fks_to(conn, 'agent_resource_bindings', {'agent_versions'})
        with op.batch_alter_table('agent_resource_bindings') as batch:
            batch.drop_constraint('uq_resource_binding', type_='unique')
            batch.drop_column('agent_version_id')
            batch.add_column(sa.Column('agent_id', sa.Uuid(), nullable=False))
            batch.create_foreign_key('fk_resource_binding_agent', 'agents', ['agent_id'], ['id'], ondelete='CASCADE')
            batch.create_unique_constraint(
                'uq_resource_binding',
                ['agent_id', 'kind', 'resource_id', 'resource_version_id', 'source_tenant_id'],
            )

        for row in merged_bindings:
            conn.execute(
                sa.text(
                    'INSERT INTO agent_resource_bindings '
                    '(id, agent_id, kind, resource_id, resource_version_id, source_tenant_id, binding_config) '
                    'VALUES (:id, :agent_id, :kind, :resource_id, :resource_version_id, :source_tenant_id, :binding_config)'
                ),
                row,
            )

        # 7. Rewrite sessions, conversation_preparation, cron_jobs, action_grants, session_skill_snapshots, runs.
        session_rows = conn.execute(sa.text('SELECT id, agent_version_id FROM sessions')).mappings().all()
        _drop_fks_to(conn, 'sessions', {'agent_versions'})
        with op.batch_alter_table('sessions') as batch:
            batch.add_column(sa.Column('agent_id', sa.Uuid(), nullable=True))
        for row in session_rows:
            aid = agent_version_to_agent.get(_norm_uuid(row['agent_version_id']) or '')
            if aid:
                conn.execute(
                    sa.text('UPDATE sessions SET agent_id = :aid WHERE id = :id'),
                    {'aid': _raw_id_value(conn, aid), 'id': row['id']},
                )
        with op.batch_alter_table('sessions') as batch:
            batch.drop_column('agent_version_id')
            batch.alter_column('agent_id', nullable=False)
            batch.create_foreign_key(
                'fk_sessions_agent_tenant',
                'agents',
                ['agent_id', 'tenant_id'],
                ['id', 'tenant_id'],
                ondelete='RESTRICT',
            )

        # conversation_preparation is a short-lived warm cache; clear and alter column.
        conn.execute(sa.text('DELETE FROM conversation_preparation'))
        _drop_fks_to(conn, 'conversation_preparation', {'agent_versions'})
        with op.batch_alter_table('conversation_preparation') as batch:
            batch.drop_column('agent_version_id')
            batch.add_column(sa.Column('agent_id', sa.Uuid(), nullable=False))
            batch.create_foreign_key(
                'fk_conversation_preparation_agent', 'agents', ['agent_id'], ['id'], ondelete='CASCADE'
            )

        cron_rows = conn.execute(sa.text('SELECT id, agent_version_id FROM cron_jobs')).mappings().all()
        with op.batch_alter_table('cron_jobs') as batch:
            batch.alter_column('agent_version_id', new_column_name='agent_id')
        for row in cron_rows:
            aid = agent_version_to_agent.get(_norm_uuid(row['agent_version_id']) or '')
            if aid:
                conn.execute(
                    sa.text('UPDATE cron_jobs SET agent_id = :aid WHERE id = :id'),
                    {'aid': _raw_id_value(conn, aid), 'id': row['id']},
                )

        grant_rows = conn.execute(sa.text(
            'SELECT id, scope, scope_id, agent_version_id, tool_name, revoked_at, created_at '
            'FROM action_grants ORDER BY created_at DESC'
        )).mappings().all()
        op.drop_index('uq_action_grants_active', table_name='action_grants')
        with op.batch_alter_table('action_grants') as batch:
            batch.alter_column('agent_version_id', new_column_name='agent_id')
        seen_active_grants: set[tuple[str, str, str, str]] = set()
        for row in grant_rows:
            aid = agent_version_to_agent.get(_norm_uuid(row['agent_version_id']) or '', _norm_uuid(row['agent_version_id']))
            if aid:
                conn.execute(
                    sa.text('UPDATE action_grants SET agent_id = :aid WHERE id = :id'),
                    {'aid': _raw_id_value(conn, aid), 'id': row['id']},
                )
            if row['revoked_at'] is None and aid:
                gkey = (row['scope'], _norm_uuid(row['scope_id']) or '', aid, row['tool_name'])
                if gkey in seen_active_grants:
                    conn.execute(
                        sa.text('UPDATE action_grants SET revoked_at = :ts WHERE id = :id'),
                        {'ts': row['created_at'], 'id': row['id']},
                    )
                else:
                    seen_active_grants.add(gkey)
        op.create_index(
            'uq_action_grants_active',
            'action_grants',
            ['scope', 'scope_id', 'agent_id', 'tool_name'],
            unique=True,
            sqlite_where=sa.text('revoked_at IS NULL'),
            postgresql_where=sa.text('revoked_at IS NULL'),
        )

        skill_snap_rows = conn.execute(sa.text(
            'SELECT session_id, agent_version_id FROM session_skill_snapshots'
        )).mappings().all()
        _drop_fks_to(conn, 'session_skill_snapshots', {'agent_versions'})
        with op.batch_alter_table('session_skill_snapshots') as batch:
            batch.add_column(sa.Column('agent_id', sa.Uuid(), nullable=True))
        for row in skill_snap_rows:
            aid = agent_version_to_agent.get(_norm_uuid(row['agent_version_id']) or '')
            if aid:
                conn.execute(
                    sa.text('UPDATE session_skill_snapshots SET agent_id = :aid WHERE session_id = :sid'),
                    {'aid': _raw_id_value(conn, aid), 'sid': row['session_id']},
                )
            else:
                conn.execute(
                    sa.text('DELETE FROM session_skill_snapshots WHERE session_id = :sid'),
                    {'sid': row['session_id']},
                )
        with op.batch_alter_table('session_skill_snapshots') as batch:
            batch.drop_column('agent_version_id')
            batch.alter_column('agent_id', nullable=False)
            batch.create_foreign_key(
                'fk_session_skill_snapshots_agent', 'agents', ['agent_id'], ['id'], ondelete='CASCADE'
            )

        run_rows = conn.execute(sa.text('SELECT id, config_snapshot FROM runs')).mappings().all()
        for row in run_rows:
            snap = _load_json(row['config_snapshot'])
            if not isinstance(snap, dict):
                continue
            updated = dict(snap)
            if not updated.get('agent_id') and updated.get('agent_version_id'):
                aid = agent_version_to_agent.get(_norm_uuid(updated['agent_version_id']) or '')
                if aid:
                    updated['agent_id'] = aid
            if not updated.get('model_profile_id') and updated.get('model_profile_version_id'):
                pid = model_version_to_profile.get(_norm_uuid(updated['model_profile_version_id']) or '')
                if pid:
                    updated['model_profile_id'] = pid
            for removed in (
                'agent_version_id', 'agent_version', 'agent_content_hash',
                'model_profile_version_id', 'model_profile_content_hash',
            ):
                updated.pop(removed, None)
            if isinstance(updated.get('budgets'), dict):
                updated['budgets'] = _rewrite_budgets(updated['budgets'], model_version_to_profile)
            conn.execute(
                sa.text('UPDATE runs SET config_snapshot = :snap WHERE id = :id'),
                {'snap': _dump_json(conn, updated), 'id': row['id']},
            )

        # 8. Drop removed version and draft-binding tables.
        op.drop_table('agent_draft_bindings')
        op.drop_table('agent_versions')
        op.drop_table('model_profile_versions')
    finally:
        if is_sqlite:
            conn.execute(sa.text('PRAGMA foreign_keys=ON'))


def downgrade() -> None:
    raise NotImplementedError('Removing model and agent version tables is a one-way schema migration')
