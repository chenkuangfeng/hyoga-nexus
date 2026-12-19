"""Legacy working notes stay out of model context."""
from nexus_core.platform import utc_now
from nexus_platform.persistence.models import WorkingCheckpointRecord
from nexus_platform.runs.preparation import ContextPreparationService
from nexus_platform.runs.service import claim_next

from test_native_runtime import stack
from test_platform import database  # noqa: F401


def test_legacy_checkpoint_is_not_injected(database):  # noqa: F811
    _, _, session, run, _ = stack(database)
    with database() as db, db.begin():
        db.add(WorkingCheckpointRecord(session_id=session.id, tenant_id=run.tenant_id,
                                       source_run_id=run.id, content='CHECKPOINT FACT', updated_at=utc_now()))
    task = claim_next(database, 'worker')
    context = ContextPreparationService(database).prepare(task, 'worker')
    assert context is not None
    assert all('CHECKPOINT FACT' not in m.content for m in context.messages)
    assert not any(block.key == 'session:checkpoint' for block in context.context_blocks)
    assert context.messages[-1].content == 'Hello'
