"""Chunk editing, revision history, manual/URL document sources and cancellable parsing."""
from alembic import op
import sqlalchemy as sa

revision = 'a8c9d0e1f2b3'
down_revision = 'f3b5d7e9a1c2'
branch_labels = depends_on = None


def upgrade():
    with op.batch_alter_table('knowledge_documents') as batch:
        batch.add_column(sa.Column('source_type', sa.String(length=16), nullable=False,
                                   server_default='upload'))
        batch.create_check_constraint('ck_knowledge_documents_source_type',
                                      "source_type IN ('upload','manual','url')")

    with op.batch_alter_table('knowledge_document_versions') as batch:
        batch.drop_constraint('ck_knowledge_versions_state', type_='check')
        batch.create_check_constraint(
            'ck_knowledge_versions_state',
            "state IN ('draft','pending','parsed','embedded','ready','failed','cancelled','superseded')")

    with op.batch_alter_table('knowledge_chunks') as batch:
        batch.add_column(sa.Column('source_content', sa.Text(), nullable=False, server_default=''))
        batch.add_column(sa.Column('content_revision', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('index_status', sa.String(length=16), nullable=False,
                                   server_default='ready'))
        batch.add_column(sa.Column('last_editor_id', sa.String(length=64), nullable=False,
                                   server_default=''))
        batch.add_column(sa.Column('is_enabled', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.create_check_constraint('ck_knowledge_chunks_index_status',
                                      "index_status IN ('ready','processing','failed')")

    op.create_table(
        'knowledge_chunk_revisions',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('kb_id', sa.Uuid(as_uuid=True), sa.ForeignKey('knowledge_bases.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('knowledge_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('knowledge_documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('chunk_id', sa.Uuid(as_uuid=True), sa.ForeignKey('knowledge_chunks.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('is_enabled', sa.Boolean(), nullable=False),
        sa.Column('editor_id', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('edit_source', sa.String(length=16), nullable=False, server_default='user'),
        sa.Column('edited_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('chunk_id', 'revision', name='uq_knowledge_chunk_revisions_revision'),
    )
    op.create_index('ix_knowledge_chunk_revisions_kb', 'knowledge_chunk_revisions', ['kb_id'])
    op.create_index('ix_knowledge_chunk_revisions_knowledge', 'knowledge_chunk_revisions', ['knowledge_id'])

    op.create_table(
        'knowledge_transfer_tasks',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', sa.Uuid(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('source_kb_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('target_kb_id', sa.Uuid(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('total', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('processed', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('failed', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('message', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('move','copy')", name='ck_knowledge_transfer_tasks_kind'),
        sa.CheckConstraint("status IN ('pending','running','completed','failed')",
                           name='ck_knowledge_transfer_tasks_status'),
    )
    op.create_index('ix_knowledge_transfer_tasks_tenant', 'knowledge_transfer_tasks', ['tenant_id', 'created_at'])


def downgrade():
    op.drop_index('ix_knowledge_transfer_tasks_tenant', table_name='knowledge_transfer_tasks')
    op.drop_table('knowledge_transfer_tasks')

    op.drop_index('ix_knowledge_chunk_revisions_knowledge', table_name='knowledge_chunk_revisions')
    op.drop_index('ix_knowledge_chunk_revisions_kb', table_name='knowledge_chunk_revisions')
    op.drop_table('knowledge_chunk_revisions')

    with op.batch_alter_table('knowledge_chunks') as batch:
        batch.drop_constraint('ck_knowledge_chunks_index_status', type_='check')
        batch.drop_column('is_enabled')
        batch.drop_column('last_editor_id')
        batch.drop_column('index_status')
        batch.drop_column('content_revision')
        batch.drop_column('source_content')

    with op.batch_alter_table('knowledge_document_versions') as batch:
        batch.drop_constraint('ck_knowledge_versions_state', type_='check')
        batch.create_check_constraint(
            'ck_knowledge_versions_state',
            "state IN ('pending','parsed','embedded','ready','failed','superseded')")

    with op.batch_alter_table('knowledge_documents') as batch:
        batch.drop_constraint('ck_knowledge_documents_source_type', type_='check')
        batch.drop_column('source_type')
