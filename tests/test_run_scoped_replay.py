"""Hermes continuation: recent authorized tool exchanges survive across Runs without re-execution."""
from nexus_core.runtime import ModelChunk, ToolResult
from nexus_platform.runs.service import create_run
from nexus_worker.__main__ import run_once

from test_platform import database  # noqa: F401 (pytest fixture)
from test_native_runtime import FakeModel, call, registry, stack


def test_tool_output_survives_across_runs_without_reexecuting_history(database):
    principal, tenant, session, run, _ = stack(database, ['echo'])

    invoked = []

    async def echo(args, context):
        invoked.append(args)
        return ToolResult('secret-tool-output')

    first = FakeModel([[call('echo', '{"text":"go"}')], [ModelChunk('text', text='done-A')]])
    run_once(database, 'worker', model_factory=lambda _: first, registry_factory=lambda _: registry(echo))
    # Within the Run that made the call, the model saw the full result on its next request.
    assert any(m.content == 'secret-tool-output' for m in first.requests[1].messages)

    with database() as db:
        create_run(db, principal, tenant.id, session.id, message='Follow-up', idempotency_key='follow-up')
    later = FakeModel([[ModelChunk('text', text='ok')]])
    run_once(database, 'worker', model_factory=lambda _: later)
    messages = later.requests[0].messages
    contents = [m.content for m in messages]
    assert 'done-A' in contents  # the earlier final answer is kept
    assert 'secret-tool-output' in contents
    tool = next(m for m in messages if m.role == 'tool')
    assert any(call.id == tool.tool_call_id for m in messages for call in m.tool_calls)
    assert len(invoked) == 1  # reading history does not invoke the tool again
