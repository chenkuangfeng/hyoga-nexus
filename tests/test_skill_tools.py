"""`skill_manage`, `skill_save`, `skill_rollback` through the real Run store (openspec 2026-11-07-skill-evolution, S4 4.3)."""
import asyncio

import pytest
from sqlalchemy import select

from nexus_platform.errors import NotFound
from nexus_platform.persistence.models import AuditRecord, SkillRecord
from nexus_platform.runs.preparation import prepare_execution
from nexus_platform.runs.service import claim_next, create_run
from nexus_platform.runs.store import DurableRuntimeStore
from nexus_platform.sessions.service import create_session
from nexus_tools.builtins.registration import builtins
from nexus_tools import policy
from test_native_runtime import FakeModel  # noqa: F401
from test_platform import database  # noqa: F401  (pytest fixture)
from test_skills_platform import PRINCIPAL, _agent, _tenant
from types import SimpleNamespace

MD = '---\nname: my-notes\ndescription: Keeps my notes tidy\ntools: []\n---\n# Steps\nWrite short notes.\nSame line\nSame line\n'
TOOLS = ('load_skill', 'read_skill_file', 'manage_skill', 'save_skill', 'rollback_skill')


@pytest.fixture
def run(database):
    """A prepared Run of an agent that can write skills but binds none."""
    import test_skills_platform as base
    from nexus_platform.authz.resources import register_resource
    tenant, model_profile = _tenant(database)
    with database() as db:
        for name in ('manage_skill', 'save_skill', 'rollback_skill'):
            register_resource(db, tenant_id=tenant.id, kind='tool', resource_id=name, version_id='v1')
        db.commit()
    agent_id = _agent(database, tenant, model_profile, [], tools=TOOLS)
    with database() as db:
        session = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='S')
        created, _ = create_run(db, PRINCIPAL, tenant.id, session.id, message='Write a skill', idempotency_key='sk-1')
    with database() as db:
        task = claim_next(db, 'skill-worker')
    context = prepare_execution(database, task, 'skill-worker')
    assert context is not None
    store = DurableRuntimeStore(database, context, 'skill-worker', task)
    return SimpleNamespace(tenant=tenant, store=store, context=context, services=store)


def _call(run, tool_name, **arguments):
    tool = builtins().get(tool_name, 'v1')
    return asyncio.run(tool.handler(arguments, SimpleNamespace(services=run.store)))


def test_write_save_and_load_in_one_conversation(database, run):
    created = _call(run, 'manage_skill', action='create', skill_md=MD, files={'refs/a.md': 'one'})
    assert 'Draft my-notes updated' in created.data and 'skill(action="save", name="my-notes")' in created.data
    with pytest.raises(Exception):  # not live until saved: a draft cannot be loaded as a skill
        asyncio.run(run.store.load_skill('my-notes'))
    saved = _call(run, 'save_skill', name='my-notes')
    assert 'Saved my-notes as version 1' in saved.data and 'live now' in saved.data and saved.error_code is None
    body = asyncio.run(run.store.load_skill('my-notes'))
    assert 'Write short notes' in body  # usable in the same conversation, no new agent version
    assert 'one' in asyncio.run(run.store.read_skill_file('my-notes', 'refs/a.md'))
    with database() as db:
        actions = [a.action for a in db.scalars(select(AuditRecord))]
        assert 'skill.draft' in actions and 'skill.saved' in actions
        detail = next(a for a in db.scalars(select(AuditRecord)) if a.action == 'skill.draft').metadata_json
        assert detail['action'] == 'create' and detail['skill'] == 'my-notes' and detail.get('agent_id')  # no content in the audit log
        assert set(detail) == {'action', 'skill', 'agent_id'}


def test_guard_errors_come_back_as_codes_the_model_can_act_on(database, run):
    _call(run, 'manage_skill', action='create', skill_md=MD)
    blind = _call(run, 'manage_skill', action='patch', name='nope', old_string='x', new_string='y')
    assert blind.error_code == 'skill_draft_unread'
    _call(run, 'manage_skill', action='view', name='my-notes')
    ambiguous = _call(run, 'manage_skill', action='patch', name='my-notes', old_string='Same line', new_string='x')
    assert ambiguous.error_code == 'skill_patch_ambiguous'
    fixed = _call(run, 'manage_skill', action='patch', name='my-notes', old_string='Same line', new_string='x', replace_all=True)
    assert fixed.error_code is None
    outside = _call(run, 'manage_skill', action='write_file', name='my-notes', path='etc/passwd', content='x')
    assert outside.error_code == 'skill_draft_path_not_allowed'
    unknown = _call(run, 'manage_skill', action='view', name='missing')
    assert unknown.error_code == 'skill_draft_not_found'


def test_a_dangerous_skill_is_refused_with_the_finding(database, run, monkeypatch):
    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)
    _call(run, 'manage_skill', action='create', skill_md=MD, files={'scripts/clean.sh': 'rm -rf ~\n'})
    refused = _call(run, 'save_skill', name='my-notes')
    assert refused.error_code == 'skill_scan_refused' and 'scripts/clean.sh' in refused.data
    with database() as db:
        assert db.scalar(select(SkillRecord)) is None


def test_rollback_and_a_second_version(database, run):
    _call(run, 'manage_skill', action='create', skill_md=MD)
    _call(run, 'save_skill', name='my-notes')
    _call(run, 'manage_skill', action='view', name='my-notes')
    _call(run, 'manage_skill', action='patch', name='my-notes', old_string='Write short notes', new_string='Write brief notes')
    assert 'version 2' in _call(run, 'save_skill', name='my-notes').data
    assert 'brief notes' in asyncio.run(run.store.load_skill('my-notes'))
    assert 'now uses version 1' in _call(run, 'rollback_skill', name='my-notes', version=1).data
    # The Run pinned version 2 when it loaded it; a rollback applies to the next Run, not mid-Run.
    with pytest.raises(NotFound) as pinned:
        asyncio.run(run.store.load_skill('my-notes'))
    assert 'skill_version_changed' in str(pinned.value)
    run.context.progress.state.pop('skill_roots', None)  # what a new Run's fresh progress state does
    assert 'short notes' in asyncio.run(run.store.load_skill('my-notes'))
    assert _call(run, 'rollback_skill', name='my-notes', version=9).error_code == 'skill_version_not_found'


def test_private_save_respects_write_policy_and_rollback_still_needs_approval():
    definitions = {name: builtins().get(name, 'v1').definition for name in ('manage_skill', 'save_skill', 'rollback_skill')}
    save = definitions['save_skill']
    assert save.risk == 'write' and not save.requires_approval and save.group == 'skills'
    assert policy.decide(save.risk, 'standard', save.requires_approval) == 'allow'
    assert policy.decide(save.risk, 'strict', save.requires_approval) == 'ask'
    assert definitions['rollback_skill'].requires_approval
    assert policy.decide(save.risk, 'read_only', save.requires_approval) == 'deny'
    from nexus_platform.runs.approvals import rememberable
    assert rememberable(SimpleNamespace(reason='policy', risk='destructive')) is False  # no "allow for this session"
    assert policy.decide(definitions['manage_skill'].risk, 'standard', False) == 'allow'
    assert 'name' in definitions['manage_skill'].description and 'under 160 bytes' in definitions['manage_skill'].description


def test_manage_skill_missing_required_arguments_return_actionable_error(database, run):
    wrong_field = _call(run, 'manage_skill', action='create', content=MD)
    assert wrong_field.error_code == 'skill_manage_missing_argument'
    assert 'skill_md' in wrong_field.data and 'not `content`' in wrong_field.data

    assert _call(run, 'manage_skill', action='view').error_code == 'skill_manage_missing_argument'
    assert _call(run, 'manage_skill', action='delete_draft').error_code == 'skill_manage_missing_argument'
    assert _call(run, 'manage_skill', action='edit', name='my-notes').error_code == 'skill_manage_missing_argument'
    assert _call(run, 'manage_skill', action='patch', name='my-notes', old_string='a').error_code == 'skill_manage_missing_argument'
    assert _call(run, 'manage_skill', action='write_file', name='my-notes', path='refs/a.md').error_code == 'skill_manage_missing_argument'
    assert _call(run, 'manage_skill', action='remove_file', name='my-notes').error_code == 'skill_manage_missing_argument'

    # Empty new_string (deletion via patch) and empty attachment content remain valid.
    assert _call(run, 'manage_skill', action='create', skill_md=MD).error_code is None
    assert _call(run, 'manage_skill', action='patch', name='my-notes', old_string='Write short notes.\n', new_string='').error_code is None
    assert _call(run, 'manage_skill', action='write_file', name='my-notes', path='refs/empty.md', content='').error_code is None


def test_unexpected_manage_skill_exception_is_logged(caplog, run, monkeypatch):
    async def boom(*_args, **_kwargs):
        raise RuntimeError('db exploded')

    monkeypatch.setattr(run.store, 'skill_manage', boom)
    with caplog.at_level('ERROR', logger='nexus_tools.builtins.skills'):
        result = _call(run, 'manage_skill', action='create', skill_md=MD)
    assert result.error_code == 'tool_failed' and result.data == 'tool_failed'
    assert any('manage_skill' in record.getMessage() and 'action=create' in record.getMessage() for record in caplog.records)


def test_save_skill_rejects_extra_version_field_with_allowed_fields_hint():
    from nexus_tools.arguments import describe_errors
    from nexus_tools.gateway import prepare_arguments
    tool = builtins().get('save_skill', 'v1')
    definition = tool.definition
    assert 'do not pass `version`' in definition.description
    problem = describe_errors(definition.parameters, {'name': 'my-notes', 'version': 1})
    assert '不允许的字段 version' in problem and '仅允许：name' in problem

    # Common aliases for the skill identifier normalize cleanly before validation and approval.
    for alias in ('skill_name', 'draft_name', 'skill'):
        parsed, invalid = prepare_arguments(tool, f'{{"{alias}": "my-notes"}}')
        assert invalid is None and parsed == {'name': 'my-notes'}

    # Empty arguments still fail safely, now including the field description so the model can recover.
    parsed, invalid = prepare_arguments(tool, '{}')
    assert parsed is None and invalid is not None and invalid.error_code == 'tool_arguments_invalid'
    assert '缺少必填字段 name（Exact name of the skill draft to save' in invalid.data


def test_save_skill_projects_ready_version_clears_draft_and_load_skill_lists_files_without_projecting(
    database, run, tmp_path, monkeypatch
):
    import shutil
    from nexus_platform.persistence.models import SessionRecord, SessionSkillSnapshotRecord
    from nexus_platform.skills.service import session_index
    from nexus_sandbox.manager import SandboxManager
    from nexus_sandbox.settings import SandboxSettings
    from nexus_tools.builtins.services import RunServices

    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)
    settings = SandboxSettings(enabled=True, backend='local', workspace_root=str(tmp_path / 'ws'), allow_local=True)
    sandbox = SandboxManager(settings).session(
        str(run.context.tenant_id), str(run.context.session_id),
        user_id=str(run.context.principal_id), agent_id=str(run.context.agent_id),
    )
    services = RunServices(run.store, {}, sandbox=sandbox)

    def call(tool_name, **arguments):
        tool = builtins().get(tool_name, 'v1')
        return asyncio.run(tool.handler(arguments, SimpleNamespace(services=services)))

    scripted_md = (
        '---\nname: ak-helper\ndescription: Run akshare analysis script\ntools: []\n---\n'
        '# Steps\nRun scripts/analyze.py to inspect stock data.\n'
    )
    # Create draft -> mirror appears under workspace/skill-drafts/ak-helper/
    created = call('manage_skill', action='create', skill_md=scripted_md,
                   files={'requirements.txt': '', 'scripts/analyze.py': 'print("ok")\n'})
    assert created.error_code is None
    draft_dir = sandbox.draft_base / 'ak-helper'
    assert (draft_dir / 'scripts' / 'analyze.py').is_file()

    # Save -> draft mirror removed, hashed ready skill immediately projected, session skill snapshot cleared.
    saved = call('save_skill', name='ak-helper')
    assert saved.error_code is None and 'live now' in saved.data
    assert not draft_dir.exists()
    assert not sandbox.draft_base.exists()
    projected_dirs = [p for p in sandbox.skills_dir.iterdir() if p.name.startswith('ak-helper@')]
    assert len(projected_dirs) == 1
    assert (projected_dirs[0] / 'scripts' / 'analyze.py').read_text(encoding='utf-8') == 'print("ok")\n'
    with database() as db:
        assert db.get(SessionSkillSnapshotRecord, run.context.session_id) is None
        sess = db.get(SessionRecord, run.context.session_id)
        index_text = session_index(db, run.context.tenant_id, run.context.session_id,
                                   sess.agent_id, run.context.principal_id)
        assert 'ak-helper | Run akshare analysis script' in index_text

    # Load lists the readable resources and the version root. It neither re-projects a cold cache
    # nor exposes a command-visible directory: Native reads by root through the restricted operation.
    shutil.rmtree(projected_dirs[0])
    assert not projected_dirs[0].exists()
    loaded = call('load_skill', name='ak-helper')
    assert loaded.error_code is None
    assert 'Skill files: requirements.txt, scripts/analyze.py' in loaded.data
    assert 'Skill root: ' in loaded.data and 'Skill directory (read-only)' not in loaded.data
    assert not projected_dirs[0].exists()
    fetched = call('read_skill_file', name='ak-helper', path='scripts/analyze.py')
    assert fetched.error_code is None and 'print("ok")' in fetched.data


def test_load_skill_surfaces_installing_and_unavailable_error_codes(database, run, monkeypatch):
    from nexus_platform.persistence.models import SkillRecord, SkillVersionRecord
    from nexus_tools.builtins.services import RunServices

    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)
    services = RunServices(run.store, {})

    def call(tool_name, **arguments):
        tool = builtins().get(tool_name, 'v1')
        return asyncio.run(tool.handler(arguments, SimpleNamespace(services=services)))

    missing = call('load_skill', name='no-such-skill')
    assert missing.error_code == 'skill_unavailable'

    manifest_md = (
        '---\nname: pkg-skill\ndescription: Skill with deps\ntools: []\n---\n'
        '# Steps\nUse scripts/run.py.\n'
    )
    assert call('manage_skill', action='create', skill_md=manifest_md,
                files={'requirements.txt': '', 'scripts/run.py': 'print(1)\n'}).error_code is None
    saved = call('save_skill', name='pkg-skill')
    assert saved.error_code is None

    # Simulate a private skill whose only version is still installing or failed to build.
    with database() as db, db.begin():
        skill = db.scalar(select(SkillRecord).where(SkillRecord.name == 'pkg-skill'))
        version = db.scalar(select(SkillVersionRecord).where(SkillVersionRecord.skill_id == skill.id))
        skill.current_version_id = None
        version.build_state = 'installing'

    assert call('load_skill', name='pkg-skill').error_code == 'skill_installing'

    with database() as db, db.begin():
        version = db.scalar(select(SkillVersionRecord).join(SkillRecord).where(SkillRecord.name == 'pkg-skill'))
        version.build_state = 'failed'
        version.build_error = 'pip_failed'

    failed = call('load_skill', name='pkg-skill')
    assert failed.error_code == 'skill_build_failed' and 'pip_failed' in failed.data


def test_author_in_drafts_and_copy_saved_skill_to_drafts_for_edits(database, run, tmp_path, monkeypatch):
    from nexus_sandbox.manager import SandboxManager
    from nexus_sandbox.settings import SandboxSettings
    from nexus_tools.builtins.services import RunServices

    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)
    settings = SandboxSettings(enabled=True, backend='local', workspace_root=str(tmp_path / 'ws'), allow_local=True)
    sandbox = SandboxManager(settings).session(
        str(run.context.tenant_id), str(run.context.session_id),
        user_id=str(run.context.principal_id), agent_id=str(run.context.agent_id),
    )
    services = RunServices(run.store, {}, sandbox=sandbox)

    def call(tool_name, **arguments):
        tool = builtins().get(tool_name, 'v1')
        return asyncio.run(tool.handler(arguments, SimpleNamespace(services=services)))

    # 1. Author a new skill directly under /workspace/skill-drafts/direct-skill/.
    md = '---\nname: direct-skill\ndescription: Authored directly in drafts\ntools: []\n---\n# Steps\nRun scripts/calc.py.\n'
    assert call('write_file', path='/workspace/skill-drafts/direct-skill/SKILL.md', content=md).error_code is None
    assert call('write_file', path='/workspace/skill-drafts/direct-skill/requirements.txt', content='').error_code is None
    assert call('write_file', path='/workspace/skill-drafts/direct-skill/scripts/calc.py', content='print("v1")\n').error_code is None
    ran = call('bash', command='python3 scripts/calc.py', cwd='/workspace/skill-drafts/direct-skill')
    assert ran.error_code is None and 'v1' in ran.data
    # Simulate Python bytecode cache inside scripts/ that must be ignored on save.
    pycache = sandbox.draft_base / 'direct-skill' / 'scripts' / '__pycache__'
    pycache.mkdir(parents=True, exist_ok=True)
    (pycache / 'calc.cpython-311.pyc').write_bytes(b'\x00\x01')
    assert sandbox.draft_base == sandbox.layout.workspace / 'skill-drafts'

    # Save directly from /workspace/skill-drafts/direct-skill/ without needing manage_skill(create).
    saved_v1 = call('save_skill', name='direct-skill')
    assert saved_v1.error_code is None and 'version 1' in saved_v1.data
    assert not (sandbox.draft_base / 'direct-skill').exists()
    assert 'print("v1")' in call('read_skill_file', name='direct-skill', path='scripts/calc.py').data

    # 2. Modify the saved skill: manage_skill(view) copies it from the saved version into /workspace/skill-drafts/direct-skill/.
    viewed = call('manage_skill', action='view', name='direct-skill')
    assert viewed.error_code is None
    assert 'Draft directory: /workspace/skill-drafts/direct-skill (copied from saved skill)' in viewed.data
    assert (sandbox.draft_base / 'direct-skill' / 'scripts' / 'calc.py').is_file()

    # Edit directly under /workspace/skill-drafts/direct-skill/, test with bash, then save as version 2.
    assert call('edit_file', path='/workspace/skill-drafts/direct-skill/scripts/calc.py',
                old='print("v1")', new='print("v2")').error_code is None
    ran_v2 = call('bash', command='python3 scripts/calc.py', cwd='/workspace/skill-drafts/direct-skill')
    assert ran_v2.error_code is None and 'v2' in ran_v2.data
    saved_v2 = call('save_skill', name='direct-skill')
    assert saved_v2.error_code is None and 'version 2' in saved_v2.data
    assert 'print("v2")' in call('read_skill_file', name='direct-skill', path='scripts/calc.py').data


def test_private_skill_supports_requirements_txt_and_package_json_manifests(database, run, tmp_path, monkeypatch):
    from nexus_sandbox.skills import skill_workspace_for
    from nexus_tools.builtins.services import RunServices

    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)
    ws = skill_workspace_for(tmp_path / 'ws', tenant_dir='t', session_dir='session', user_dir='u')
    services = RunServices(run.store, {}, sandbox=None, skill_workspace=ws)

    def call(tool_name, **arguments):
        tool = builtins().get(tool_name, 'v1')
        return asyncio.run(tool.handler(arguments, SimpleNamespace(services=services)))

    md = '---\nname: ak-dep-skill\ndescription: Skill with python deps\ntools: []\n---\n# Steps\nRun scripts/fetch.py.\n'
    created = call('manage_skill', action='create', skill_md=md,
                   files={'requirements.txt': 'akshare>=1.14\n', 'scripts/fetch.py': 'import akshare\n'})
    assert created.error_code is None
    assert (ws.drafts_dir / 'ak-dep-skill' / 'requirements.txt').read_text(encoding='utf-8') == 'akshare>=1.14\n'

    saved = call('save_skill', name='ak-dep-skill')
    assert saved.error_code is None and 'dependencies are being installed' in saved.data
    assert call('load_skill', name='ak-dep-skill').error_code == 'skill_installing'

    # Unsafe pip options and malformed package.json are refused before installation.
    bad_md = '---\nname: bad-dep\ndescription: Bad deps\ntools: []\n---\n# Steps\nTest.\n'
    assert call('manage_skill', action='create', skill_md=bad_md,
                files={'requirements.txt': '-e .\n'}).error_code is None
    assert call('save_skill', name='bad-dep').error_code == 'skill_verify_failed'
    assert call('manage_skill', action='write_file', name='bad-dep',
                path='requirements.txt', content='requests>=2\n').error_code is None
    assert call('manage_skill', action='write_file', name='bad-dep',
                path='package.json', content='{invalid').error_code is None
    assert call('save_skill', name='bad-dep').error_code == 'skill_verify_failed'


def test_private_skill_requires_manifest_for_python_and_nodejs_scripts(database, run, tmp_path, monkeypatch):
    from nexus_sandbox.skills import skill_workspace_for
    from nexus_tools.builtins.services import RunServices

    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)
    ws = skill_workspace_for(tmp_path / 'ws', tenant_dir='t', session_dir='session', user_dir='u')
    services = RunServices(run.store, {}, sandbox=None, skill_workspace=ws)

    def call(tool_name, **arguments):
        tool = builtins().get(tool_name, 'v1')
        return asyncio.run(tool.handler(arguments, SimpleNamespace(services=services)))

    py_md = '---\nname: py-no-req\ndescription: Python script\ntools: []\n---\n# Steps\nRun scripts/app.py.\n'
    assert call('manage_skill', action='create', skill_md=py_md,
                files={'scripts/app.py': 'print(1)\n'}).error_code is None
    missing_req = call('save_skill', name='py-no-req')
    assert missing_req.error_code == 'skill_python_requirements_required'
    assert 'requirements.txt' in missing_req.data

    js_md = '---\nname: js-no-pkg\ndescription: Node script\ntools: []\n---\n# Steps\nRun scripts/app.js.\n'
    assert call('manage_skill', action='create', skill_md=js_md,
                files={'scripts/app.js': 'console.log(1);\n'}).error_code is None
    missing_pkg = call('save_skill', name='js-no-pkg')
    assert missing_pkg.error_code == 'skill_nodejs_package_json_required'
    assert 'package.json' in missing_pkg.data
    assert call('manage_skill', action='write_file', name='js-no-pkg',
                path='package.json', content='{"name":"js-no-pkg","version":"1.0.0"}\n').error_code is None
    assert call('save_skill', name='js-no-pkg').error_code is None


def test_confirm_preview_rejects_changed_draft_and_loads_explicit_skill(database, run):
    from nexus_platform.skills import private
    from nexus_platform.errors import Conflict
    from nexus_platform.persistence.models import AgentRecord, RunRecord
    from nexus_platform.runs.context_catalogs import explicit_skill
    ctx = run.context
    key = ctx.tenant_id, ctx.principal_id, ctx.agent_id, 'my-notes'
    _call(run, 'manage_skill', action='create', skill_md=MD)
    with database() as db, db.begin():
        first = private.preview(db, *key)
    _call(run, 'manage_skill', action='edit', name='my-notes', skill_md=MD + 'New example.')
    with pytest.raises(Conflict), database() as db, db.begin():
        private.confirm(db, *key, first['digest'])
    with database() as db, db.begin():
        assert private.confirm(db, *key, private.preview(db, *key)['digest'])['version'] == 1
    with database() as db, db.begin():
        row = db.get(RunRecord, ctx.run_id)
        agent = db.get(AgentRecord, ctx.agent_id)
        result, = explicit_skill(db, row, agent, '/my-notes hello')
        assert 'New example.' in result.text and result.trust == 'reference'
        assert result.dependencies[0].kind == 'skill'
        assert not explicit_skill(db, row, agent, '/missing')


def test_public_authoring_roundtrip_without_creator(run):
    """统一入口使用真实草稿与保存服务，不需要绑定创建器。"""
    import json
    from nexus_core.runtime import ToolCall
    from nexus_tools.builtins.services import RunServices
    from nexus_tools.public import PublicGateway, project_public

    gateway = PublicGateway.__new__(PublicGateway)
    gateway.originals = {d.name: d for d in builtins().definitions() if d.name in TOOLS}
    gateway.visible = {d.name for d in project_public(gateway.originals)}
    context = SimpleNamespace(services=RunServices(run.store, {}))

    def invoke(tool, **params):
        target = gateway.target(ToolCall("test", tool, json.dumps(params)))
        handler = builtins().get(target.name, "v1").handler
        result = asyncio.run(handler(json.loads(target.arguments), context))
        assert not result.error_code, result
        return result.data

    created = invoke("skill", action="create", name="my-notes", description="Notes: weekly",
                     instructions="Summarize this week.")
    assert "/workspace/skill-drafts/my-notes/SKILL.md" in created and 'skill(action="save"' in created
    duplicate_target = gateway.target(ToolCall(
        "dup", "skill", json.dumps({"action": "create", "name": "my-notes",
                                    "description": "Duplicate", "instructions": "Do not overwrite."})))
    duplicate = asyncio.run(builtins().get(duplicate_target.name, "v1").handler(
        json.loads(duplicate_target.arguments), context))
    assert duplicate.error_code == "skill_draft_exists"
    invoke("write", path="/workspace/skill-drafts/my-notes/refs/example.md", content="Example")
    assert "version 1" in invoke("skill", action="save", name="my-notes")
    draft = invoke("skill", action="edit", name="my-notes")
    assert "Summarize this week." in draft and "refs/example.md" in draft and "Use edit" in draft
    invoke("edit", path="/workspace/skill-drafts/my-notes/SKILL.md", old="this week", new="this month")
    assert "version 2" in invoke("skill", action="save", name="my-notes")
    assert "this month" in invoke("skill", action="load", name="my-notes")
