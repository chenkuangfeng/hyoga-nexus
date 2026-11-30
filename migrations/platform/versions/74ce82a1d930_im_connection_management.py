"""十个平台连接配置与可维护路由；保留已有身份映射和聊天记录。"""
from alembic import op
import sqlalchemy as sa

revision = '74ce82a1d930'
down_revision = '6ac93f2e718b'
branch_labels = depends_on = None


def upgrade():
    with op.batch_alter_table('agent_channels') as batch:
        batch.drop_constraint('ck_agent_channels_kind', type_='check')
        batch.create_check_constraint('ck_agent_channels_kind', "kind IN ('wecom_app','wecom_bot','wechat','qq','dingtalk','feishu','lark','slack','telegram','mattermost','yunzhijia')")
        batch.add_column(sa.Column('config_version', sa.Integer(), nullable=False, server_default='1'))
        batch.add_column(sa.Column('mode', sa.String(16), nullable=False, server_default='websocket'))
        batch.add_column(sa.Column('output_mode', sa.String(16), nullable=False, server_default='full'))
        batch.add_column(sa.Column('session_mode', sa.String(16), nullable=False, server_default='user'))
        batch.add_column(sa.Column('locale', sa.String(16), nullable=False, server_default=''))
        batch.add_column(sa.Column('knowledge_base_id', sa.Uuid()))
        batch.create_foreign_key('fk_channel_knowledge_base', 'knowledge_bases', ['knowledge_base_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('channel_deliveries') as batch:
        batch.add_column(sa.Column('remote_message_id', sa.String(255)))
        batch.add_column(sa.Column('streamed_sequence', sa.Integer(), nullable=False, server_default='0'))
    with op.batch_alter_table('channel_member_bindings') as batch:
        batch.add_column(sa.Column('disabled', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(sa.text("UPDATE agent_channels SET mode='longpoll' WHERE kind='wechat'"))
    op.execute(sa.text("UPDATE agent_channels SET mode='webhook' WHERE kind IN ('wecom_app','feishu','qq')"))


def downgrade():
    db = op.get_bind()
    if db.execute(sa.text("SELECT count(*) FROM agent_channels WHERE kind IN ('lark','slack','telegram','mattermost','yunzhijia')")).scalar():
        raise RuntimeError('Remove new-platform IM connections before downgrade')
    with op.batch_alter_table('channel_deliveries') as batch:
        batch.drop_column('streamed_sequence')
        batch.drop_column('remote_message_id')
    with op.batch_alter_table('channel_member_bindings') as batch:
        batch.drop_column('disabled')
    with op.batch_alter_table('agent_channels') as batch:
        batch.drop_constraint('fk_channel_knowledge_base', type_='foreignkey')
        for column in ('knowledge_base_id', 'locale', 'session_mode', 'output_mode', 'mode', 'config_version'):
            batch.drop_column(column)
        batch.drop_constraint('ck_agent_channels_kind', type_='check')
        batch.create_check_constraint('ck_agent_channels_kind', "kind IN ('wecom_app','wecom_bot','wechat','qq','dingtalk','feishu')")
