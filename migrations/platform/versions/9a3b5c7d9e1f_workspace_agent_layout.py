"""Workspace directory names and agent-scoped private skills (openspec 2026-12-08-workspace-agent-layout).

Adds durable name-based ``workspace_dir_name`` columns to ``tenants``, ``agents``, ``users`` and ``sessions``,
and scopes private skills and drafts to ``(tenant_id, agent_id, owner_user_id, name)``. Legacy private skills
and drafts without an owning agent are removed per user confirmation.

Revision ID: 9a3b5c7d9e1f
Revises: 82f61bd1c870
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '9a3b5c7d9e1f'
down_revision: Union[str, None] = '82f61bd1c870'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('tenants') as batch:
        batch.add_column(sa.Column('workspace_dir_name', sa.String(120), nullable=True))
    op.create_index('uq_tenants_workspace_dir_name', 'tenants', ['workspace_dir_name'], unique=True)

    with op.batch_alter_table('agents') as batch:
        batch.add_column(sa.Column('workspace_dir_name', sa.String(120), nullable=True))
    op.create_index('uq_agents_tenant_workspace_dir', 'agents', ['tenant_id', 'workspace_dir_name'], unique=True)

    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('workspace_dir_name', sa.String(120), nullable=True))
    op.create_index('uq_users_workspace_dir_name', 'users', ['workspace_dir_name'], unique=True)

    with op.batch_alter_table('sessions') as batch:
        batch.add_column(sa.Column('workspace_dir_name', sa.String(120), nullable=True))
    op.create_index('uq_sessions_owner_workspace_dir', 'sessions',
                    ['tenant_id', 'owner_user_id', 'workspace_dir_name'], unique=True)

    # Drop legacy tenant-wide private skills and drafts before tightening scope to (tenant, agent, user).
    op.drop_table('skill_drafts')
    op.execute('DELETE FROM skill_usage WHERE skill_id IN (SELECT id FROM skills WHERE owner_user_id IS NOT NULL)')
    op.execute('DELETE FROM skill_version_files WHERE version_id IN '
               '(SELECT id FROM skill_versions WHERE skill_id IN (SELECT id FROM skills WHERE owner_user_id IS NOT NULL))')
    op.execute('DELETE FROM skill_versions WHERE skill_id IN (SELECT id FROM skills WHERE owner_user_id IS NOT NULL)')
    op.execute('DELETE FROM skills WHERE owner_user_id IS NOT NULL')

    op.drop_index('uq_skills_private_name', table_name='skills')
    with op.batch_alter_table('skills') as batch:
        batch.add_column(sa.Column('agent_id', sa.Uuid(), nullable=True))
        batch.create_foreign_key('fk_skills_agent', 'agents', ['agent_id'], ['id'], ondelete='CASCADE')
    op.create_index(
        'uq_skills_private_name', 'skills', ['tenant_id', 'agent_id', 'owner_user_id', 'name'], unique=True,
        sqlite_where=sa.text('owner_user_id IS NOT NULL'),
        postgresql_where=sa.text('owner_user_id IS NOT NULL'),
    )

    op.create_table(
        'skill_drafts',
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('agent_id', sa.Uuid(), sa.ForeignKey('agents.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('owner_user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('name', sa.String(64), primary_key=True),
        sa.Column('skill_md', sa.Text(), nullable=False),
        sa.Column('files', sa.JSON(), nullable=False),
        sa.Column('base_hash', sa.String(64), nullable=False, server_default=''),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('skill_drafts')
    op.drop_index('uq_skills_private_name', table_name='skills')
    op.execute('DELETE FROM skill_usage WHERE skill_id IN (SELECT id FROM skills WHERE owner_user_id IS NOT NULL)')
    op.execute('DELETE FROM skill_version_files WHERE version_id IN '
               '(SELECT id FROM skill_versions WHERE skill_id IN (SELECT id FROM skills WHERE owner_user_id IS NOT NULL))')
    op.execute('DELETE FROM skill_versions WHERE skill_id IN (SELECT id FROM skills WHERE owner_user_id IS NOT NULL)')
    op.execute('DELETE FROM skills WHERE owner_user_id IS NOT NULL')
    with op.batch_alter_table('skills') as batch:
        batch.drop_constraint('fk_skills_agent', type_='foreignkey')
        batch.drop_column('agent_id')
    op.create_index(
        'uq_skills_private_name', 'skills', ['tenant_id', 'owner_user_id', 'name'], unique=True,
        sqlite_where=sa.text('owner_user_id IS NOT NULL'),
        postgresql_where=sa.text('owner_user_id IS NOT NULL'),
    )
    op.create_table(
        'skill_drafts',
        sa.Column('tenant_id', sa.Uuid(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('owner_user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('name', sa.String(64), primary_key=True),
        sa.Column('skill_md', sa.Text(), nullable=False),
        sa.Column('files', sa.JSON(), nullable=False),
        sa.Column('base_hash', sa.String(64), nullable=False, server_default=''),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )

    op.drop_index('uq_sessions_owner_workspace_dir', table_name='sessions')
    with op.batch_alter_table('sessions') as batch:
        batch.drop_column('workspace_dir_name')
    op.drop_index('uq_users_workspace_dir_name', table_name='users')
    with op.batch_alter_table('users') as batch:
        batch.drop_column('workspace_dir_name')
    op.drop_index('uq_agents_tenant_workspace_dir', table_name='agents')
    with op.batch_alter_table('agents') as batch:
        batch.drop_column('workspace_dir_name')
    op.drop_index('uq_tenants_workspace_dir_name', table_name='tenants')
    with op.batch_alter_table('tenants') as batch:
        batch.drop_column('workspace_dir_name')
