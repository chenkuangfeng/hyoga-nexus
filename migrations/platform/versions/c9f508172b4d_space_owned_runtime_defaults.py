"""空间独立六项运行配置，移除平台配置及退休参数。"""
from alembic import op
import sqlalchemy as sa

revision = 'c9f508172b4d'
down_revision = 'b8e4f601923a'
branch_labels = depends_on = None

BUDGET_KEYS = {'max_rounds', 'max_tokens', 'max_output_tokens', 'max_seconds'}
RETIRED = {'empty_retries', 'max_continuations', 'retry_delay_seconds', 'max_retry_delay_seconds',
           'tool_repeat_warn_at', 'tool_repeat_stop_at', 'tool_failure_stop_at', 'tool_output_inline_limit',
           'tool_preview_chars', 'tool_output_page_chars', 'tool_turn_budget_chars', 'tool_result_window_rounds',
           'compact_high_ratio', 'compact_low_ratio', 'compact_threshold_tokens', 'compact_budget_version',
           'summary_timeout_seconds', 'summary_max_chars', 'summarize_context', 'model_retries'}


def _defaults():
    return {'budgets': {'max_rounds': 12, 'max_tokens': 0, 'max_output_tokens': 2048,
                        'max_seconds': 600, 'model_timeout_seconds': 60},
            'behavior': {'model_retries': 2}}


def _clean(value):
    result = {k: v for k, v in (value or {}).items() if k in BUDGET_KEYS | {'behavior', 'memory', 'generation'}}
    if 'behavior' in result:
        result['behavior'] = {k: v for k, v in result['behavior'].items() if k not in RETIRED}
    return result


def upgrade():
    """Convert existing space documents; global values are deliberately not inherited."""
    db = op.get_bind()
    with op.batch_alter_table('tenant_runtime_settings') as batch:
        batch.alter_column('overrides', new_column_name='defaults', existing_type=sa.JSON(), existing_nullable=False)
    metadata = sa.MetaData()
    space = sa.Table('tenant_runtime_settings', metadata, autoload_with=db)
    tenants = sa.Table('tenants', metadata, autoload_with=db)
    existing = set()
    for row in db.execute(sa.select(space)).mappings():
        existing.add(row['tenant_id'])
        defaults = _defaults()
        for group in defaults:
            defaults[group].update({k: v for k, v in row['defaults'].get(group, {}).items() if k in defaults[group]})
        db.execute(space.update().where(space.c.tenant_id == row['tenant_id']).values(defaults=defaults, version=row['version'] + 1))
    for identifier in db.scalars(sa.select(tenants.c.id)):
        if identifier not in existing:
            db.execute(space.insert().values(tenant_id=identifier, version=1, defaults=_defaults()))
    op.drop_table('global_runtime_settings')
    agents = sa.Table('agents', metadata, autoload_with=db)
    for row in db.execute(sa.select(agents)).mappings():
        if row['draft_runtime_type'] == 'native':
            db.execute(agents.update().where(agents.c.id == row['id']).values(draft_budgets=_clean(row['draft_budgets'])))
    # Published versions and frozen Runs are immutable historical records. Retired
    # fields are removed only from editable drafts/preferences; no legacy replay path.
    prefs = sa.Table('native_preferences', metadata, autoload_with=db)
    for row in db.execute(sa.select(prefs)).mappings():
        value = row['settings']
        settings = {'budgets': {}, 'behavior': {k: v for k, v in value.get('behavior', {}).items() if k not in RETIRED}}
        db.execute(prefs.update().where(prefs.c.tenant_id == row['tenant_id'], prefs.c.user_id == row['user_id']).values(settings=settings))


def downgrade():
    """Restore table shape only; retired policy values are intentionally not reconstructed."""
    op.create_table('global_runtime_settings', sa.Column('id', sa.Integer(), primary_key=True),
                    sa.Column('version', sa.Integer(), nullable=False), sa.Column('defaults', sa.JSON(), nullable=False),
                    sa.Column('hard_limits', sa.JSON(), nullable=False), sa.CheckConstraint('id = 1', name='ck_global_runtime_singleton'))
    with op.batch_alter_table('tenant_runtime_settings') as batch:
        batch.alter_column('defaults', new_column_name='overrides', existing_type=sa.JSON(), existing_nullable=False)
