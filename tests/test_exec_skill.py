"""`exec_skill` through the Run store and the real worker (openspec 2026-11-07-skill-evolution, S2).

The sandbox is the `local` profile (direct Worker execution), which runs real processes; the worker,
gateway, approval records and Run store are the real ones. These tests replace those of the retired
`run_skill_script`: the same gates, events and audit, with scripts that need no declaration.
"""
import asyncio
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from nexus_core.platform import SYSTEM_USER_ID
from nexus_core.runtime import ModelChunk
from nexus_platform.errors import Conflict, NotFound
from nexus_platform.persistence.models import AuditRecord, RunEventRecord, SkillVersionRecord
from nexus_platform.runs.approvals import list_pending, resolve
from nexus_platform.runs.preparation import prepare_execution
from nexus_platform.runs.service import claim_next, create_run, list_events
from nexus_platform.runs.store import DurableRuntimeStore
from nexus_platform.skills.service import import_builtin_as
from nexus_platform.sessions.service import create_session
from nexus_sandbox.manager import SandboxManager
from nexus_sandbox.settings import load_settings
from nexus_worker.__main__ import run_once
from test_native_runtime import FakeModel, call, run_row
from test_platform import database  # noqa: F401  (pytest fixture)
from test_skills_platform import PRINCIPAL, _agent, _publish, _tenant

SKILL = '---\nname: greeter\ndescription: Greets\ntools: []\n---\n# Run the scripts under $NEXUS_SKILL_DIR/scripts\n'
FILES = {
    'scripts/go.py': 'import json, sys\nprint("hello", json.load(sys.stdin)["text"])\n',
    'scripts/argv.py': 'import json, sys\nprint(json.dumps(sys.argv[1:]))\n',
    'scripts/where.sh': 'echo "$NEXUS_SKILL_DIR"; echo "$NEXUS_SKILL_OUTPUT_DIR"; cat "$NEXUS_SKILL_DIR/SKILL.md" | head -c 20\n',
    'scripts/handoff_write.py': 'open("handoff.txt", "w").write("from step one")\n',
    'scripts/handoff_read.py': 'print(open("handoff.txt").read())\n',
    'scripts/missing_module.py': 'import a_module_that_does_not_exist\n',
    'scripts/slow.py': 'import time\ntime.sleep(30)\n',
    'scripts/data_write.py': 'import os\nfrom pathlib import Path\nd=Path(os.environ["NEXUS_DATA_DIR"]) / "custom_subdir"\nd.mkdir(parents=True, exist_ok=True)\n(d / "shared.txt").write_text("persistent user data")\nprint(os.environ["TMPDIR"])\nprint(os.environ["NEXUS_DATA_DIR"])\n',
    'scripts/data_read.py': 'import os\nfrom pathlib import Path\nprint((Path(os.environ["NEXUS_DATA_DIR"]) / "custom_subdir" / "shared.txt").read_text())\n',
    'scripts/perl.pl': '#!/usr/bin/perl\nprint 1;\n',
    'refs/notes.md': 'notes',
}
TOOLS = ('load_skill', 'read_skill_file', 'run_skill')


@pytest.fixture
def gate(monkeypatch, tmp_path):
    """A development deployment: the sandbox on, one `local` profile, short skill timeouts."""
    path = tmp_path / 'nexus.toml'
    path.write_text(f'[sandbox]\nenabled = true\nallow_local = true\nworkspace_root = {json.dumps(str(tmp_path / "sbx"))}\n'
                    '[sandbox.profiles.local]\ntype = "local"\nskill_timeout_seconds = 5\nskill_timeout_max_seconds = 6\n',
                    encoding='utf-8')
    monkeypatch.setattr('nexus_core.deployment.config_path', lambda: path)
    monkeypatch.setattr('nexus_platform.configuration.auth_settings', lambda *a, **k: SimpleNamespace(mode='development'))
    settings = load_settings(path, 'local')
    from nexus_sandbox.acceptance import FileReportStore, fingerprint
    FileReportStore().save(settings, {'passed': True, 'fingerprint': fingerprint(settings)})
    import nexus_worker.sandbox_runtime as runtime
    runtime._config.cache_clear(), runtime._managers.clear()
    yield path
    runtime._config.cache_clear(), runtime._managers.clear()


def _run_context(database, budgets=None, tools=TOOLS, skill=SKILL, files=FILES):
    tenant, model_profile = _tenant(database)
    published = _publish(database, tenant, text=skill, files=files)
    agent_id = _agent(database, tenant, model_profile, [published], tools=tools, budgets=budgets)
    with database() as db:
        session = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='S')
        run, _ = create_run(db, PRINCIPAL, tenant.id, session.id, message='Greet', idempotency_key='g-1')
        run_id = run.id
    with database() as db:
        task = claim_next(db, 'script-worker')
    context = prepare_execution(database, task, 'script-worker')
    return tenant.id, run_id, context, task


def _exec(database, gate, script, args=None, stdin=None, timeout=0, **context_options):
    tenant_id, run_id, context, task = _run_context(database, **context_options)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), user_id=str(context.principal_id), execution_id=str(context.run_id))
    run = asyncio.run(store.exec_skill('greeter', script, args, stdin, timeout, session))
    return tenant_id, run_id, run


def test_the_tool_is_offered_and_the_script_runs_with_input_events_and_an_audit_record(database, gate):
    tenant_id, run_id, context, task = _run_context(database)
    assert context is not None and 'run_skill' in [name for name, _, _ in context.bindings]
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), user_id=str(context.principal_id), execution_id=str(context.run_id))
    run = asyncio.run(store.exec_skill('greeter', 'scripts/go.py', [], '{"text": "world"}', 0, session))
    assert run.refused == '' and run.result.exit_code == 0 and run.result.stdout.strip() == 'hello world'
    with database() as db:
        kinds = [event.event_type for event in list_events(db, PRINCIPAL, tenant_id, run_id, 0)]
        record = db.scalar(select(AuditRecord).where(AuditRecord.action == 'skill.script'))
    assert 'skill.script.started' in kinds and 'skill.script.completed' in kinds
    detail = record.metadata_json
    assert detail['script'] == 'scripts/go.py' and len(detail['script_hash']) == 64 and detail['exit_code'] == 0


def test_arguments_reach_the_script_untouched_by_the_shell(database, gate):
    nasty = ['plain', 'two words', ';', '$(echo pwned)', '`echo pwned`', '*', '"quoted"', "it's", '--flag=a b', '']
    _, _, run = _exec(database, gate, 'scripts/argv.py', nasty)
    assert json.loads(run.result.stdout) == nasty


def test_the_script_finds_its_directory_and_the_output_directory(database, gate):
    _, _, run = _exec(database, gate, 'scripts/where.sh')
    skill_dir, output_dir, head = run.result.stdout.splitlines()[:3]
    assert '/skill_views/' in skill_dir and '/greeter@' in skill_dir and output_dir.endswith('/outputs') and head.startswith('---')


def test_scripts_of_one_skill_hand_data_over_through_the_workspace(database, gate):
    tenant_id, run_id, context, task = _run_context(database)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), user_id=str(context.principal_id), execution_id=str(context.run_id))
    first = asyncio.run(store.exec_skill('greeter', 'scripts/handoff_write.py', [], None, 0, session))
    second = asyncio.run(store.exec_skill('greeter', 'scripts/handoff_read.py', [], None, 0, session))
    assert first.result.exit_code == 0 and second.result.stdout.strip() == 'from step one'


def test_skill_data_persists_per_user_and_service_environment_is_not_inherited(database, gate, monkeypatch):
    monkeypatch.setenv("SERVER_SECRET", "not-forwarded")
    _, _, context, task = _run_context(database)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    manager = SandboxManager(load_settings(gate))
    first_session = manager.session(str(context.tenant_id), str(context.session_id), user_id=str(context.principal_id), execution_id=str(context.run_id))
    first = asyncio.run(store.exec_skill('greeter', 'scripts/data_write.py', [], None, 0, first_session))
    second_session = manager.session(str(context.tenant_id), 'another-session', user_id=str(context.principal_id), execution_id='another-run')
    second = asyncio.run(store.exec_skill('greeter', 'scripts/data_read.py', [], None, 0, second_session))
    guard = asyncio.run(second_session.exec('printf %s "$SERVER_SECRET"',
                                            cwd='/workspace', timeout_seconds=5))
    out_lines = first.result.stdout.strip().splitlines()
    assert first.result.exit_code == 0
    assert out_lines[0] == str(first_session.data_dir.parent / 'tmp' / 'runs' / first_session.execution_id)
    # NEXUS_DATA_DIR points directly to the user's shared data root (not locked to skills/<skill_id>).
    assert out_lines[1] == str(first_session.data_dir.resolve())
    assert second.result.stdout.strip() == 'persistent user data'
    # Workspace file tools can directly read and edit the skill's custom subdirectory under /workspace/data.
    chunk = asyncio.run(second_session.read_file('/workspace/data/custom_subdir/shared.txt', start_line=1, max_lines=5))
    assert chunk.text == 'persistent user data'
    asyncio.run(second_session.edit_file('/workspace/data/custom_subdir/shared.txt', 'persistent', 'edited'))
    third = asyncio.run(store.exec_skill('greeter', 'scripts/data_read.py', [], None, 0, second_session))
    assert third.result.stdout.strip() == 'edited user data'
    assert guard.stdout == ''


@pytest.mark.parametrize('script', ['scripts/nope.py', '../scripts/go.py', '/etc/passwd', 'SKILL.md', 'refs/notes.md', 'scripts/perl.pl'])
def test_a_missing_script_a_path_outside_the_skill_or_an_unlisted_interpreter_is_refused(database, gate, script):
    tenant_id, run_id, context, task = _run_context(database)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), execution_id=str(context.run_id))
    with pytest.raises(NotFound):
        asyncio.run(store.exec_skill('greeter', script, [], None, 0, session))


def test_an_unbound_skill_is_unavailable(database, gate):
    tenant_id, run_id, context, task = _run_context(database)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), execution_id=str(context.run_id))
    with pytest.raises(NotFound):
        asyncio.run(store.exec_skill('other-skill', 'scripts/go.py', [], None, 0, session))


def test_bad_arguments_are_refused_without_running(database, gate):
    _, _, run = _exec(database, gate, 'scripts/argv.py', [1, 2])
    assert run.refused == 'skill_script_args_invalid' and run.result is None


def test_a_missing_module_comes_with_a_direction_that_is_not_pip_install(database, gate):
    _, _, run = _exec(database, gate, 'scripts/missing_module.py')
    assert run.result.exit_code != 0 and 'ModuleNotFoundError' in run.result.stderr
    assert 'administrator' in run.hint and 'pip install' not in run.hint


def test_a_script_that_outlasts_the_skill_timeout_is_killed(database, gate):
    _, _, run = _exec(database, gate, 'scripts/slow.py', timeout=1)
    assert run.result.timed_out is True and run.result.exit_code is None


def test_the_requested_timeout_is_capped_by_the_profiles_skill_ceiling(database, gate):
    _, _, run = _exec(database, gate, 'scripts/slow.py', timeout=3600)
    assert run.result.timed_out is True and run.result.duration_ms < 8000  # the profile allows at most 6 seconds


# ------------------------------------------------------------------ the skill text and its resources

PLACEHOLDER_SKILL = ('---\nname: greeter\ndescription: Greets\ntools: []\n---\n'
                     'Run python3 ${NEXUS_SKILL_DIR}/scripts/go.py and keep $NEXUS_SKILL_DIR as it is.\n')


def test_load_skill_lists_resources_and_leaves_the_body_unchanged(database, gate):
    tenant_id, run_id, context, task = _run_context(database, skill=PLACEHOLDER_SKILL)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), execution_id=str(context.run_id))
    text = asyncio.run(store.load_skill('greeter'))
    # Native no longer rewrites the text or projects the skill into the terminal.
    assert '${NEXUS_SKILL_DIR}/scripts/go.py' in text and '$NEXUS_SKILL_DIR as it is' in text
    assert 'Skill files: refs/notes.md, scripts/argv.py' in text and 'scripts/where.sh' in text
    assert 'Skill root: ' in text and 'Skill directory (read-only)' not in text
    assert not list(session.skills_dir.glob('greeter@*')) if session.skills_dir.exists() else True


def test_read_skill_file_returns_the_text_without_projection(database, gate):
    files = {**FILES, 'refs/howto.md': 'Use ${NEXUS_SKILL_DIR}/scripts/argv.py'}
    tenant_id, run_id, context, task = _run_context(database, files=files)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    text = asyncio.run(store.read_skill_file('greeter', 'refs/howto.md'))
    assert 'Use ${NEXUS_SKILL_DIR}/scripts/argv.py' in text


# ------------------------------------------------------------------ where a skill may run

def _builtin_host_skill(database, tmp_path):
    """A builtin skill whose author wants the host (`execution: local`), published into the system space."""
    folder = tmp_path / 'builtin' / 'hostly'
    (folder / 'scripts').mkdir(parents=True)
    (folder / 'SKILL.md').write_text('---\nname: hostly\ndescription: Needs the host\nexecution: local\n---\nBody\n', encoding='utf-8')
    (folder / 'scripts' / 'hi.sh').write_text('echo hi from the host\n', encoding='utf-8')
    with database() as db:
        assert import_builtin_as(db, SYSTEM_USER_ID, tmp_path / 'builtin')[0]['status'] == 'published'
    with database() as db:
        version = db.scalar(select(SkillVersionRecord).where(SkillVersionRecord.execution == 'local'))
        return {'skill': 'hostly', 'version_id': str(version.id)}


def _host_run(database, gate, tmp_path):
    tenant, model_profile = _tenant(database)
    published = _builtin_host_skill(database, tmp_path)
    agent_id = _agent(database, tenant, model_profile, [published], tools=TOOLS)
    with database() as db:
        session = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='S')
        create_run(db, PRINCIPAL, tenant.id, session.id, message='Run', idempotency_key='host-1')
    with database() as db:
        task = claim_next(db, 'script-worker')
    context = prepare_execution(database, task, 'script-worker')
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), execution_id=str(context.run_id))
    return asyncio.run(store.exec_skill('hostly', 'scripts/hi.sh', [], None, 0, session))


def test_a_builtin_skill_that_wants_the_host_is_refused_until_the_deployment_allows_it(database, gate, tmp_path):
    refused = _host_run(database, gate, tmp_path)
    assert refused.refused == 'local_not_allowed' and refused.result is None  # no silent move to somewhere else


def test_a_builtin_skill_that_wants_the_host_runs_once_the_deployment_allows_it(database, gate, tmp_path):
    gate.write_text(gate.read_text(encoding='utf-8').replace('allow_local = true\n', 'allow_local = true\nallow_local_scripts = true\n'),
                    encoding='utf-8')
    run = _host_run(database, gate, tmp_path)
    assert run.refused == '' and run.result.stdout.strip() == 'hi from the host'


# ------------------------------------------------------------------ availability

def test_without_a_usable_sandbox_the_tool_is_not_offered_and_the_call_is_refused(database, tmp_path, monkeypatch):
    monkeypatch.setattr('nexus_core.deployment.config_path', lambda: tmp_path / 'absent.toml')  # sandbox off
    tenant_id, run_id, context, task = _run_context(database)
    assert 'run_skill' not in [name for name, _, _ in context.bindings]
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    with pytest.raises(NotFound):
        asyncio.run(store.exec_skill('greeter', 'scripts/go.py', [], None, 0, None))


def test_local_profile_is_available_in_production_without_isolation_acceptance(database, gate, monkeypatch):
    monkeypatch.setattr('nexus_platform.configuration.auth_settings', lambda *a, **k: SimpleNamespace(mode='production'))
    _, _, context, _ = _run_context(database)
    assert 'run_skill' in [name for name, _, _ in context.bindings]


def test_the_agent_setting_off_hides_the_tool(database, gate):
    _, _, context, _ = _run_context(database, budgets={'behavior': {'skill_scripts': False}})
    assert 'run_skill' not in [name for name, _, _ in context.bindings]


def test_a_retired_tool_name_in_a_saved_version_is_ignored(database, gate):
    _, _, context, _ = _run_context(database, tools=TOOLS,
                                    budgets={'behavior': {'enabled_tools': ['run_skill_script']}})
    assert context is not None and 'run_skill_script' not in [name for name, _, _ in context.bindings]


# ------------------------------------------------------------------ through the real worker

CALL = json.dumps({'mode': 'skill_script', 'name': 'greeter', 'script': 'scripts/go.py', 'stdin': '{"text": "approved"}'})


def _worker_run(database, key, budgets=None):
    tenant, model_profile = _tenant(database)
    published = _publish(database, tenant, text=SKILL, files=FILES)
    agent_id = _agent(database, tenant, model_profile, [published], tools=TOOLS, budgets=budgets)
    with database() as db:
        session = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='Approve')
        run, _ = create_run(db, PRINCIPAL, tenant.id, session.id, message='Greet', idempotency_key=key)
        return tenant.id, run.id


def _kinds(database, run_id):
    with database() as db:
        return [row.event_type for row in db.scalars(select(RunEventRecord).where(RunEventRecord.run_id == run_id)
                                                     .order_by(RunEventRecord.sequence))]


def _text(text):
    return ModelChunk('text', text=text)


def test_in_the_standard_access_level_the_script_runs_without_asking(database, gate):
    tenant_id, run_id = _worker_run(database, 'std-1')
    model = FakeModel([[call('shell', CALL)], [_text('done')]])
    run_once(database, 'worker', model_factory=lambda _: model)
    assert run_row(database, run_id).status == 'completed'
    offered = {tool.name: tool for tool in model.requests[0].tools}
    assert 'run_skill' not in offered and offered['shell'].parameters['properties']['mode']['enum'] == ['skill_script']
    assert _kinds(database, run_id).count('skill.script.started') == 1
    tool_messages = [m.content for m in model.requests[1].messages if m.role == 'tool']
    assert any('hello approved' in text and 'greeter v1 scripts/go.py' in text for text in tool_messages)


def test_in_the_strict_access_level_approval_waits_and_an_approved_script_runs_once(database, gate):
    tenant_id, run_id = _worker_run(database, 'strict-1', budgets={'behavior': {'tool_access': 'strict'}})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[call('shell', CALL)]]))
    assert run_row(database, run_id).status == 'waiting_approval'
    assert 'skill.script.started' not in _kinds(database, run_id)
    with database() as db:
        pending = list_pending(db, PRINCIPAL, tenant_id, run_id)
        assert len(pending) == 1
        approval_id = pending[0]['id']
    with database() as db:
        resolve(db, PRINCIPAL, tenant_id, run_id, UUID(approval_id), approve=True)
    resumed = FakeModel([[_text('done')]])
    run_once(database, 'worker', model_factory=lambda _: resumed)
    assert run_row(database, run_id).status == 'completed'
    assert _kinds(database, run_id).count('skill.script.started') == 1
    assert any('hello approved' in m.content for m in resumed.requests[0].messages if m.role == 'tool')
    with database() as db, pytest.raises(Conflict):
        resolve(db, PRINCIPAL, tenant_id, run_id, UUID(approval_id), approve=True)


def test_a_rejected_script_never_starts(database, gate):
    tenant_id, run_id = _worker_run(database, 'reject-1', budgets={'behavior': {'tool_access': 'strict'}})
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[call('shell', CALL)]]))
    with database() as db:
        approval_id = list_pending(db, PRINCIPAL, tenant_id, run_id)[0]['id']
    with database() as db:
        resolve(db, PRINCIPAL, tenant_id, run_id, UUID(approval_id), approve=False)
    run_once(database, 'worker', model_factory=lambda _: FakeModel([[_text('ok')]]))
    assert run_row(database, run_id).status == 'completed'
    assert 'skill.script.started' not in _kinds(database, run_id)


def test_a_script_uses_the_dependencies_built_at_install_time(database, gate, monkeypatch, tmp_path):
    """The whole path: install builds the environment, exec_skill runs the script with it first on PATH."""
    import io
    import zipfile
    from nexus_platform.skills import install
    wheels = tmp_path / 'wheels'
    wheels.mkdir()
    with zipfile.ZipFile(wheels / 'nexusdemo-1.0-py3-none-any.whl', 'w') as wheel:
        wheel.writestr('nexusdemo/__init__.py', 'VALUE = 42\n')
        wheel.writestr('nexusdemo-1.0.dist-info/METADATA', 'Metadata-Version: 2.1\nName: nexusdemo\nVersion: 1.0\n')
        wheel.writestr('nexusdemo-1.0.dist-info/WHEEL', 'Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
        wheel.writestr('nexusdemo-1.0.dist-info/RECORD', '')
    monkeypatch.setenv('PIP_NO_INDEX', '1')
    monkeypatch.setenv('PIP_FIND_LINKS', str(wheels))
    tenant, model_profile = _tenant(database)
    from nexus_platform.skills.service import install_bundle
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('SKILL.md', SKILL)
        archive.writestr('requirements.txt', 'nexusdemo==1.0\n')
        archive.writestr('scripts/use.py', 'import nexusdemo, sys\nprint(nexusdemo.VALUE, sys.executable)\n')
    with database() as db:
        assert install_bundle(db, PRINCIPAL, tenant.id, buffer.getvalue())['build_state'] == 'installing'
    assert install.tick(database) is True
    with database() as db:
        row = db.scalar(select(SkillVersionRecord))
        assert row.build_state == 'ready', row.build_error
        published = {'skill': 'greeter', 'version_id': str(row.id)}
    agent_id = _agent(database, tenant, model_profile, [published], tools=TOOLS)
    with database() as db:
        session = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='S')
        run, _ = create_run(db, PRINCIPAL, tenant.id, session.id, message='Go', idempotency_key='dep-1')
    with database() as db:
        task = claim_next(db, 'script-worker')
    context = prepare_execution(database, task, 'script-worker')
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    session = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), execution_id=str(context.run_id))
    done = asyncio.run(store.exec_skill('greeter', 'scripts/use.py', [], None, 0, session))
    assert done.refused == '' and done.result.exit_code == 0, done
    value, executable = done.result.stdout.split()
    assert value == '42' and '/runtime/skill_envs/local/' in executable  # the environment's interpreter, not the host's
    # Another profile without a built copy is refused with a hint rather than failing at import time.
    other = SandboxManager(load_settings(gate)).session(str(context.tenant_id), str(context.session_id), execution_id=str(context.run_id))
    other.envs_dir = tmp_path / 'nowhere'
    refused = asyncio.run(store.exec_skill('greeter', 'scripts/use.py', [], None, 0, other))
    assert refused.refused == 'skill_env_missing'


def test_codex_script_approval_and_no_local_fallback(database, gate, monkeypatch):
    """审批拒绝、local 档位均不得启动脚本。模拟验收隔离档位验证回调和重放。"""
    from unittest.mock import AsyncMock
    from nexus_worker.codex_skills import CodexSkillHandler
    from nexus_runtimes.native.engine.cancellation import CancellationToken
    _, run_id, context, task = _run_context(database)
    store = DurableRuntimeStore(database, context, 'script-worker', task)
    callback = CodexSkillHandler(store, {'run_skill'})
    bridge = SimpleNamespace(tool_access='strict', await_decision=AsyncMock(return_value='denied'))
    request = dict(threadId='t', turnId='u', callId='1', tool='run_skill',
                   arguments={'name': 'greeter', 'script': 'scripts/go.py'})

    def invoke(key):
        return asyncio.run(callback(dict(request, callId=key), bridge, CancellationToken()))

    assert 'tool_not_allowed' in str(invoke('strict'))
    bridge.await_decision.assert_not_awaited()
    bridge.tool_access = 'standard'
    assert 'tool_approval_rejected' in str(invoke('1'))
    bridge.await_decision.return_value = 'approved'
    assert 'skill_script_unavailable' in str(invoke('2'))
    assert 'skill.script.started' not in _kinds(database, run_id)
    from unittest.mock import Mock
    sandbox = SimpleNamespace(close_jobs=AsyncMock(), cleanup_view=Mock())
    monkeypatch.setattr('nexus_worker.sandbox_runtime.session_for', lambda *a, **k: sandbox)
    monkeypatch.setattr('nexus_sandbox.settings.load_config',
                        lambda: SimpleNamespace(get=lambda _: SimpleNamespace(backend='docker')))
    monkeypatch.setattr('nexus_tools.builtins.sandbox.render_exec', lambda _: 'hello')
    store.exec_skill = AsyncMock(return_value=SimpleNamespace(refused='', result=SimpleNamespace(
        timed_out=False, exit_code=0)))
    result = invoke('3')
    assert result['success'] and result == invoke('3')
    store.exec_skill.assert_awaited_once()
    assert store.exec_skill.await_args.kwargs['operation'].digest
    sandbox.close_jobs.assert_awaited_once()
    sandbox.cleanup_view.assert_called_once_with()
