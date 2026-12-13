"""Add GraphRAG extraction batches and content-addressed cache.

Revision ID: d4f6a8c0b2e1
Revises: b9d0e1f2a3c4
Create Date: 2026-12-13
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = 'd4f6a8c0b2e1'
down_revision = 'b9d0e1f2a3c4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('knowledge_chunks') as batch:
        batch.add_column(sa.Column('content_hash', sa.String(length=64), nullable=False, server_default=''))
    op.create_table(
        'knowledge_graph_build_batches',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('build_id', sa.Uuid(), nullable=False),
        sa.Column('batch_no', sa.Integer(), nullable=False),
        sa.Column('batch_key', sa.String(length=64), nullable=False),
        sa.Column('state', sa.String(length=16), nullable=False),
        sa.Column('item_count', sa.Integer(), nullable=False),
        sa.Column('chunk_ids', sa.JSON(), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('pending','running','done','failed')",
                           name='ck_graph_build_batches_state'),
        sa.ForeignKeyConstraint(['build_id'], ['knowledge_graph_builds.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('build_id', 'batch_no', name='uq_graph_build_batches_number'),
    )
    op.create_index('ix_graph_build_batches_build_state', 'knowledge_graph_build_batches',
                    ['build_id', 'state'], unique=False)
    op.create_index('ix_graph_build_batches_key', 'knowledge_graph_build_batches', ['batch_key'], unique=False)
    op.create_table(
        'knowledge_graph_batch_cache',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('kb_id', sa.Uuid(), nullable=False),
        sa.Column('batch_key', sa.String(length=64), nullable=False),
        sa.Column('result_ref', sa.String(length=1024), nullable=False),
        sa.Column('result_sha256', sa.String(length=64), nullable=False),
        sa.Column('result_size', sa.BigInteger(), nullable=False),
        sa.Column('item_count', sa.Integer(), nullable=False),
        sa.Column('prompt_tokens', sa.Integer(), nullable=False),
        sa.Column('completion_tokens', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['kb_id'], ['knowledge_bases.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'kb_id', 'batch_key', name='uq_graph_batch_cache_key'),
    )
    op.create_index('ix_graph_batch_cache_lru', 'knowledge_graph_batch_cache', ['kb_id', 'last_used_at'],
                    unique=False)


def downgrade() -> None:
    op.drop_index('ix_graph_batch_cache_lru', table_name='knowledge_graph_batch_cache')
    op.drop_table('knowledge_graph_batch_cache')
    op.drop_index('ix_graph_build_batches_key', table_name='knowledge_graph_build_batches')
    op.drop_index('ix_graph_build_batches_build_state', table_name='knowledge_graph_build_batches')
    op.drop_table('knowledge_graph_build_batches')
    with op.batch_alter_table('knowledge_chunks') as batch:
        batch.drop_column('content_hash')
