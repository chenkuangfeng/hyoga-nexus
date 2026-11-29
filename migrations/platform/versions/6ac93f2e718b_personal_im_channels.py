"""五平台个人 IM 绑定与可恢复消息接收。"""
from alembic import op
import sqlalchemy as sa

revision = '6ac93f2e718b'
down_revision = 'ca119e237b45'
branch_labels = depends_on = None


def upgrade():
    with op.batch_alter_table('agent_channels') as batch:
        batch.drop_constraint('ck_agent_channels_kind', type_='check')
        batch.create_check_constraint('ck_agent_channels_kind', "kind IN ('wecom_app','wecom_bot','wechat','qq','dingtalk','feishu')")
        batch.add_column(sa.Column('connection_key', sa.String(64)))
        batch.create_unique_constraint('uq_channel_connection', ['kind', 'connection_key'])
        batch.add_column(sa.Column('personal_binding', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column('claim_expires_at', sa.DateTime(timezone=True)))
        batch.add_column(sa.Column('claim_attempts', sa.Integer(), nullable=False, server_default='0'))
    op.execute(sa.text("UPDATE agent_channels SET personal_binding=TRUE WHERE kind IN ('wechat','qq')"))
    with op.batch_alter_table('channel_messages') as batch:
        batch.add_column(sa.Column('processing_until', sa.DateTime(timezone=True)))
        batch.add_column(sa.Column('payload_ciphertext', sa.Text()))
        batch.add_column(sa.Column('processed', sa.Boolean(), nullable=False, server_default=sa.true()))
    with op.batch_alter_table('channel_deliveries') as batch:
        batch.drop_constraint('ck_channel_deliveries_status', type_='check')
        batch.create_check_constraint('ck_channel_deliveries_status', "status IN ('pending','sending','sent','failed','unknown')")
        batch.add_column(sa.Column('lease_until', sa.DateTime(timezone=True)))
        batch.add_column(sa.Column('message_sequence', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('last_notified_status', sa.String(32)))

    op.create_table('channel_member_bindings',
        sa.Column('channel_id', sa.Uuid(), sa.ForeignKey('agent_channels.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('external_user_id', sa.String(128)),
        sa.Column('claim_code_hash', sa.String(64)),
        sa.Column('claim_expires_at', sa.DateTime(timezone=True)),
        sa.Column('claim_attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('channel_id', 'external_user_id', name='uq_channel_member_external'))
    op.create_index('ix_channel_member_bindings_claim_code_hash', 'channel_member_bindings', ['claim_code_hash'])
    op.execute(sa.text("UPDATE channel_deliveries SET last_notified_status=(SELECT status FROM runs WHERE runs.id=channel_deliveries.run_id) WHERE status='sent'"))


def downgrade():
    # Refuse to silently delete new-platform connections when rolling back.
    connection = op.get_bind()
    if connection.execute(sa.text('SELECT count(*) FROM channel_member_bindings')).scalar():
        raise RuntimeError('Unbind shared channel members before downgrading')
    if connection.execute(sa.text("SELECT count(*) FROM agent_channels WHERE kind IN ('dingtalk','feishu')")).scalar():
        raise RuntimeError('Remove DingTalk/Feishu channels before downgrading')
    op.drop_table('channel_member_bindings')
    connection.execute(sa.text("UPDATE channel_deliveries SET status='failed' WHERE status IN ('sending','unknown')"))
    with op.batch_alter_table('channel_deliveries') as batch:
        batch.drop_column('message_sequence')
        batch.drop_column('last_notified_status')
        batch.drop_column('lease_until')
        batch.drop_constraint('ck_channel_deliveries_status', type_='check')
        batch.create_check_constraint('ck_channel_deliveries_status', "status IN ('pending','sent','failed')")
    with op.batch_alter_table('channel_messages') as batch:
        batch.drop_column('processing_until')
        batch.drop_column('processed')
        batch.drop_column('payload_ciphertext')
    with op.batch_alter_table('agent_channels') as batch:
        batch.drop_column('claim_attempts')
        batch.drop_column('claim_expires_at')
        batch.drop_constraint('uq_channel_connection', type_='unique')
        batch.drop_column('connection_key')
        batch.drop_column('personal_binding')
        batch.drop_constraint('ck_agent_channels_kind', type_='check')
        batch.create_check_constraint('ck_agent_channels_kind', "kind IN ('wecom_app','wecom_bot','wechat','qq')")
