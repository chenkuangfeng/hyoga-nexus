"""Private skills and drafts (openspec 2026-11-07-skill-evolution, S4 4.1/4.2/4.4/4.5/4.8)."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from nexus_core.platform import Principal
from nexus_platform.errors import Conflict, InvalidConfiguration, NotFound
from nexus_platform.identity.service import resolve_user
from nexus_platform.models.provider_settings import context
from nexus_platform.persistence.models import AuditRecord, PlatformResourceRecord, SkillRecord, SkillVersionRecord
from nexus_platform.sessions.service import create_session
from nexus_platform.skills import private
from nexus_platform.skills.service import (
    SkillScanBlocked, publish, read_for_run, session_index, skill_files,
)
from test_platform import database  # noqa: F401  (pytest fixture)
from test_skills_platform import PRINCIPAL, _agent, _tenant
from test_skills_api import _client, teardown_function  # noqa: F401  (module level: pytest only runs teardown_function found here)

MD = '---\nname: my-notes\ndescription: Keeps my notes tidy\ntools: []\n---\n# Steps\nWrite short notes.\n'


@pytest.fixture
def ids(database):
    tenant, model_profile = _tenant(database)
    with database() as db:
        with db.begin():
            alice = context(db, PRINCIPAL, tenant.id)[0].id
    agent_id = _agent(database, tenant, model_profile, [])
    return tenant, model_profile, alice, agent_id


def _do(database, fn, *args, **kwargs):
    with database() as db, db.begin():
        return fn(db, *args, **kwargs)


def _save(database, tenant, user, agent_id, md=MD, files=None, name='my-notes', profile=None):
    _do(database, private.create, tenant.id, user, md, files or {}, agent_id=agent_id)
    return _do(database, private.save, tenant.id, user, name, agent_id=agent_id, profile=profile)


def test_a_draft_becomes_a_live_private_skill_that_is_not_a_platform_resource(database, ids):
    tenant, _, alice, agent_id = ids
    created = _do(database, private.create, tenant.id, alice, MD, {'refs/a.md': 'one'}, agent_id=agent_id)
    assert created['created'] and created['files'] == ['refs/a.md']
    saved = _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)
    assert saved['version'] == 1 and saved['build_state'] == 'ready'
    with database() as db:
        skill = db.scalar(select(SkillRecord).where(SkillRecord.name == 'my-notes'))
        assert (skill.owner_user_id == alice and skill.agent_id == agent_id
                and skill.current_version_id is not None and skill.source == 'private')
        assert db.scalar(select(PlatformResourceRecord).where(PlatformResourceRecord.resource_id == 'my-notes')) is None
        listed = private.listing(db, tenant.id, alice)
        assert listed['drafts'] == []  # saving consumes the draft
        assert listed['skills'][0]['agent_id'] == str(agent_id)


def test_the_owner_sees_the_skill_in_the_index_and_can_read_it_and_nobody_else_can(database, ids):
    tenant, model_profile, alice, agent_id = ids
    _save(database, tenant, alice, agent_id, files={'refs/a.md': 'one'})
    with database() as db:
        session_id = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='S').id
        bob = resolve_user(db, Principal(id='bob', issuer='test')).id
    with database() as db:
        assert 'my-notes | Keeps my notes tidy' in session_index(db, tenant.id, session_id, agent_id, alice)
        db.rollback()
    with database() as db:
        assert 'Write short notes' in read_for_run(db, tenant.id, agent_id, 'my-notes', user_id=alice)
        assert 'one' in read_for_run(db, tenant.id, agent_id, 'my-notes', 'refs/a.md', user_id=alice)
        assert skill_files(db, tenant.id, agent_id, 'my-notes', user_id=alice) is not None
        for stranger in (bob, None):
            with pytest.raises(NotFound):
                read_for_run(db, tenant.id, agent_id, 'my-notes', user_id=stranger)
            assert skill_files(db, tenant.id, agent_id, 'my-notes', user_id=stranger) is None
    with database() as db:
        assert private.visible_versions(db, tenant.id, bob, agent_id=agent_id) == {}


def test_private_skills_are_isolated_per_agent_for_the_same_user(database, ids):
    tenant, model_profile, alice, agent_a = ids
    agent_b = _agent(database, tenant, model_profile, [], name='Reviewer')
    _save(database, tenant, alice, agent_a, md=MD.replace('Write short notes.', 'Agent A notes.'))
    with database() as db:
        session_b = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_b, title='SB').id
    with database() as db:
        assert 'my-notes' not in session_index(db, tenant.id, session_b, agent_b, alice)
        assert private.visible_versions(db, tenant.id, alice, agent_id=agent_b) == {}
        with pytest.raises(NotFound):
            read_for_run(db, tenant.id, agent_b, 'my-notes', user_id=alice)
        db.rollback()
    # The same user can independently create a same-named private skill on Agent B.
    _save(database, tenant, alice, agent_b, md=MD.replace('Write short notes.', 'Agent B notes.'))
    with database() as db:
        assert 'Agent A notes.' in read_for_run(db, tenant.id, agent_a, 'my-notes', user_id=alice)
        assert 'Agent B notes.' in read_for_run(db, tenant.id, agent_b, 'my-notes', user_id=alice)
        listed_all = private.listing(db, tenant.id, alice)['skills']
        assert len(listed_all) == 2 and {s['agent_id'] for s in listed_all} == {str(agent_a), str(agent_b)}
        listed_b = private.listing(db, tenant.id, alice, agent_id=agent_b)['skills']
        assert [s['agent_id'] for s in listed_b] == [str(agent_b)]
    # Ambiguous lookup without agent_id fails closed; explicit agent_id targets the exact agent.
    base = f'/api/v1/tenants/{tenant.id}'
    http = _client(database, PRINCIPAL)
    assert http.post(base + '/my-skills/my-notes/archive').status_code == 422
    assert http.post(f'{base}/my-skills/my-notes/archive?agent_id={agent_b}').json()['archived'] is True
    with database() as db:
        assert 'my-notes' in private.visible_versions(db, tenant.id, alice, agent_id=agent_a)
        assert private.visible_versions(db, tenant.id, alice, agent_id=agent_b) == {}


def test_guards_follow_the_hermes_rules(database, ids):
    tenant, _, alice, agent_id = ids
    _do(database, private.create, tenant.id, alice, MD + '\nsame line\nsame line\n', agent_id=agent_id)
    viewed: set[str] = set()
    with pytest.raises(InvalidConfiguration, match='skill_draft_unread'):  # edits need a view in this Run first
        _do(database, private.patch, tenant.id, alice, 'my-notes', 'short', 'long', viewed=viewed, agent_id=agent_id)
    _do(database, private.view, tenant.id, alice, 'my-notes', viewed=viewed, agent_id=agent_id)
    with pytest.raises(InvalidConfiguration, match='skill_patch_ambiguous'):
        _do(database, private.patch, tenant.id, alice, 'my-notes', 'same line', 'x', viewed=viewed, agent_id=agent_id)
    with pytest.raises(InvalidConfiguration, match='skill_patch_not_found'):
        _do(database, private.patch, tenant.id, alice, 'my-notes', 'absent', 'x', viewed=viewed, agent_id=agent_id)
    done = _do(database, private.patch, tenant.id, alice, 'my-notes', 'same line', 'x', replace_all=True,
               viewed=viewed, agent_id=agent_id)
    assert done['name'] == 'my-notes'
    with pytest.raises(InvalidConfiguration, match='skill_name_immutable'):
        _do(database, private.patch, tenant.id, alice, 'my-notes', 'name: my-notes', 'name: other',
            viewed=viewed, agent_id=agent_id)
    for bad in ('notes.md', '../x.md', 'scripts/.hidden', '/abs.md', 'SKILL.md.bak'):
        with pytest.raises(InvalidConfiguration):
            _do(database, private.write_file, tenant.id, alice, 'my-notes', bad, 'x', viewed=viewed, agent_id=agent_id)
    _do(database, private.write_file, tenant.id, alice, 'my-notes', 'templates/t.md', 'hello',
        viewed=viewed, agent_id=agent_id)
    _do(database, private.remove_file, tenant.id, alice, 'my-notes', 'templates/t.md',
        viewed=viewed, agent_id=agent_id)
    with pytest.raises(NotFound):
        _do(database, private.remove_file, tenant.id, alice, 'my-notes', 'templates/t.md',
            viewed=viewed, agent_id=agent_id)


def test_names_are_unique_across_private_library_and_builtin(database, ids):
    tenant, _, alice, agent_id = ids
    with database() as db:
        publish(db, PRINCIPAL, tenant.id, MD.replace('my-notes', 'shared-one'), {})
    with pytest.raises(InvalidConfiguration, match='skill_name_taken'):
        _do(database, private.create, tenant.id, alice, MD.replace('my-notes', 'shared-one'), agent_id=agent_id)
    _do(database, private.create, tenant.id, alice, MD, agent_id=agent_id)
    with pytest.raises(Conflict, match='skill_draft_exists'):
        _do(database, private.create, tenant.id, alice, MD, agent_id=agent_id)


def test_limits_on_drafts_and_size(database, ids, monkeypatch):
    tenant, _, alice, agent_id = ids
    monkeypatch.setattr(private, 'DRAFT_LIMIT', 2)
    _do(database, private.create, tenant.id, alice, MD.replace('my-notes', 'one'), agent_id=agent_id)
    _do(database, private.create, tenant.id, alice, MD.replace('my-notes', 'two'), agent_id=agent_id)
    with pytest.raises(InvalidConfiguration, match='skill_draft_limit'):
        _do(database, private.create, tenant.id, alice, MD.replace('my-notes', 'three'), agent_id=agent_id)
    monkeypatch.setattr(private, 'TOTAL_BYTES', 400)
    with pytest.raises(InvalidConfiguration, match='skill_draft_too_large'):
        _do(database, private.write_file, tenant.id, alice, 'one', 'refs/big.md', 'x' * 500,
            viewed={'one'}, agent_id=agent_id)


def test_a_dangerous_skill_is_refused_and_a_clean_one_goes_live(database, ids, monkeypatch):
    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)
    tenant, _, alice, agent_id = ids
    _do(database, private.create, tenant.id, alice, MD, {'refs/x.md': 'r'}, agent_id=agent_id)
    _do(database, private.write_file, tenant.id, alice, 'my-notes', 'scripts/clean.sh', 'rm -rf ~\n', agent_id=agent_id)
    with database() as db, pytest.raises(SkillScanBlocked) as stopped:
        with db.begin():
            private.save(db, tenant.id, alice, 'my-notes', agent_id=agent_id)
    assert stopped.value.code == 'skill_scan_refused'
    with database() as db:
        assert db.scalar(select(SkillVersionRecord)) is None
    _do(database, private.remove_file, tenant.id, alice, 'my-notes', 'scripts/clean.sh', agent_id=agent_id)
    assert _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)['build_state'] == 'ready'


def test_editing_a_saved_skill_starts_from_its_current_version_and_a_moved_base_is_refused(database, ids):
    tenant, _, alice, agent_id = ids
    _save(database, tenant, alice, agent_id, files={'refs/a.md': 'one'})
    viewed: set[str] = set()
    seeded = _do(database, private.view, tenant.id, alice, 'my-notes', viewed=viewed, agent_id=agent_id)
    assert seeded['files'] == ['refs/a.md']
    _do(database, private.patch, tenant.id, alice, 'my-notes', 'short notes', 'brief notes',
        viewed=viewed, agent_id=agent_id)
    # Another session saves first, so this draft's base is stale.
    with database() as db, db.begin():
        skill = private.private_skill(db, tenant.id, alice, 'my-notes', agent_id=agent_id)
        skill.current_version_id = skill.current_version_id  # unchanged pointer, changed content below
        draft = db.get(private.SkillDraftRecord, (tenant.id, agent_id, alice, 'my-notes', ''))
        draft.base_hash = 'f' * 64
    with pytest.raises(Conflict, match='skill_base_changed'):
        _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)
    with database() as db, db.begin():
        db.get(private.SkillDraftRecord, (tenant.id, agent_id, alice, 'my-notes', '')).base_hash = db.scalar(
            select(SkillVersionRecord.content_hash))
    assert _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)['version'] == 2


def test_saving_unchanged_content_creates_no_new_version(database, ids):
    tenant, _, alice, agent_id = ids
    _save(database, tenant, alice, agent_id)
    _do(database, private.view, tenant.id, alice, 'my-notes', agent_id=agent_id)
    assert _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id) == {'skill': 'my-notes', 'unchanged': True}


def test_binary_files_the_draft_never_touched_keep_their_bytes(database, ids):
    import io, zipfile
    tenant, _, alice, agent_id = ids
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('SKILL.md', MD)
        archive.writestr('assets/logo.png', b'\x89PNG\x00\x01\x02')
    # Seed a private skill that carries a binary file (an upload path for private skills comes with the "my skills" page).
    with database() as db, db.begin():
        from nexus_platform.skills.service import _publish_version
        from nexus_skills import bundle
        unpacked = bundle.unpack(buffer.getvalue())
        _publish_version(db, tenant.id, alice, unpacked.skill_md, unpacked.text, 'private', binary=unpacked.binary,
                         owner_user_id=alice, agent_id=agent_id)
    viewed: set[str] = set()
    _do(database, private.view, tenant.id, alice, 'my-notes', viewed=viewed, agent_id=agent_id)
    _do(database, private.patch, tenant.id, alice, 'my-notes', 'short notes', 'brief notes',
        viewed=viewed, agent_id=agent_id)
    assert _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)['binary_files'] == ['assets/logo.png']
    with database() as db:
        newest = db.scalar(select(SkillVersionRecord).order_by(SkillVersionRecord.version.desc()))
        from nexus_skills import bundle
        assert bundle.unpack(newest.bundle).binary == {'assets/logo.png': b'\x89PNG\x00\x01\x02'}


def test_rollback_archive_restore_and_supersede(database, ids):
    tenant, _, alice, agent_id = ids
    _save(database, tenant, alice, agent_id)
    viewed: set[str] = set()
    _do(database, private.view, tenant.id, alice, 'my-notes', viewed=viewed, agent_id=agent_id)
    _do(database, private.patch, tenant.id, alice, 'my-notes', 'short notes', 'brief notes',
        viewed=viewed, agent_id=agent_id)
    _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)
    with database() as db:
        assert [v['current'] for v in private.versions(db, tenant.id, alice, 'my-notes', agent_id=agent_id)] == [False, True]
    _do(database, private.rollback, tenant.id, alice, 'my-notes', 1, agent_id=agent_id)
    with database() as db:
        assert [v['current'] for v in private.versions(db, tenant.id, alice, 'my-notes', agent_id=agent_id)] == [True, False]
        assert 'Write short notes' in next(iter(private.visible_versions(db, tenant.id, alice, agent_id=agent_id).values())).body
    with pytest.raises(NotFound):
        _do(database, private.rollback, tenant.id, alice, 'my-notes', 9, agent_id=agent_id)
    _do(database, private.archive, tenant.id, alice, 'my-notes', agent_id=agent_id)
    with database() as db:
        assert private.visible_versions(db, tenant.id, alice, agent_id=agent_id) == {}
        assert private.listing(db, tenant.id, alice)['skills'][0]['archived'] is True
    _do(database, private.restore, tenant.id, alice, 'my-notes', agent_id=agent_id)
    with database() as db:
        assert 'my-notes' in private.visible_versions(db, tenant.id, alice, agent_id=agent_id)
    with database() as db:  # the library later publishes the same name: the library skill answers to it
        publish(db, PRINCIPAL, tenant.id, MD, {})
    with database() as db:
        assert private.visible_versions(db, tenant.id, alice, agent_id=agent_id) == {}
        assert private.listing(db, tenant.id, alice)['skills'][0]['superseded'] is True
    with database() as db:
        assert {a.action for a in db.scalars(select(AuditRecord))} >= {'skill.rolled_back', 'skill.archived', 'skill.restored'}


def test_scripts_need_a_sandbox_that_can_run_them(database, ids, tmp_path, monkeypatch):
    tenant, _, alice, agent_id = ids
    _do(database, private.create, tenant.id, alice, MD, {'requirements.txt': '', 'scripts/go.py': 'print(1)\n'}, agent_id=agent_id)
    with pytest.raises(InvalidConfiguration, match='skill_sandbox_required'):
        _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)
    path = tmp_path / 'nexus.toml'
    path.write_text(f'[sandbox]\nenabled = true\nallow_local = true\nworkspace_root = {json.dumps(str(tmp_path / "sbx"))}\n'
                    '[sandbox.profiles.local]\ntype = "local"\n', encoding='utf-8')
    monkeypatch.setattr('nexus_core.deployment.config_path', lambda: path)
    monkeypatch.setattr('nexus_platform.configuration.auth_settings', lambda *a, **k: SimpleNamespace(mode='development'))
    monkeypatch.setattr('nexus_platform.runs.tool_gates.deployment_gate_facts',
                        lambda *a, **k: SimpleNamespace(sandbox_enabled=True, sandbox_accepted=True))
    assert _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id, profile='local')['build_state'] == 'ready'


def test_the_same_private_name_may_belong_to_two_users(database, ids):
    tenant, _, alice, agent_id = ids
    with database() as db:
        bob = resolve_user(db, Principal(id='bob', issuer='test')).id
        db.commit()
    _save(database, tenant, alice, agent_id)
    _do(database, private.create, tenant.id, bob, MD, agent_id=agent_id)
    assert _do(database, private.save, tenant.id, bob, 'my-notes', agent_id=agent_id)['version'] == 1
    with database() as db:
        assert len(db.scalars(select(SkillRecord).where(SkillRecord.name == 'my-notes')).all()) == 2


def test_my_skills_over_http_are_only_the_callers(database, ids):
    tenant, _, alice, agent_id = ids
    _save(database, tenant, alice, agent_id)
    base = f'/api/v1/tenants/{tenant.id}'
    http = _client(database, PRINCIPAL)
    mine = http.get(base + '/my-skills').json()
    assert [s['name'] for s in mine['skills']] == ['my-notes'] and mine['drafts'] == []
    assert mine['skills'][0]['agent_id'] == str(agent_id)
    assert http.get(base + '/skills').json() == []  # the library list never shows private skills
    assert http.get(f'{base}/my-skills/my-notes/versions?agent_id={agent_id}').json()[0]['current'] is True
    assert http.post(f'{base}/my-skills/my-notes/rollback?agent_id={agent_id}', json={'version': 5}).status_code == 404
    assert http.post(f'{base}/my-skills/my-notes/archive?agent_id={agent_id}').json()['archived'] is True
    assert http.post(f'{base}/my-skills/my-notes/restore?agent_id={agent_id}').json()['archived'] is False
    _do(database, private.create, tenant.id, alice, MD.replace('my-notes', 'scratch'), agent_id=agent_id)
    assert http.delete(f'{base}/my-skill-drafts/scratch?agent_id={agent_id}').json()['deleted'] is True
    stranger = _client(database, Principal(id='mallory', issuer='test'))
    assert stranger.get(base + '/my-skills').status_code in (403, 404)


def test_python_and_nodejs_scripts_require_corresponding_manifests(database, ids, monkeypatch):
    tenant, _, alice, agent_id = ids
    monkeypatch.setattr('nexus_platform.skills.service.sandbox_can_build', lambda db, profile: True)

    _do(database, private.create, tenant.id, alice, MD, {'scripts/go.py': 'print(1)\n'}, agent_id=agent_id)
    with pytest.raises(InvalidConfiguration, match='skill_python_requirements_required'):
        _do(database, private.save, tenant.id, alice, 'my-notes', agent_id=agent_id)

    _do(database, private.create, tenant.id, alice, MD.replace('my-notes', 'node-notes'),
        {'scripts/go.mjs': 'console.log(1);\n'}, agent_id=agent_id)
    with pytest.raises(InvalidConfiguration, match='skill_nodejs_package_json_required'):
        _do(database, private.save, tenant.id, alice, 'node-notes', agent_id=agent_id)


def test_activation_refreshes_existing_session_and_revokes_access(database, ids):
    tenant, model, owner, origin = ids
    target = _agent(database, tenant, model, [], name='Reader')
    _save(database, tenant, owner, origin, files={'references/guide.md': 'example'})
    with database() as db:
        session = create_session(db, PRINCIPAL, tenant.id, agent_id=target, title='existing')
        sid = session.id
        skill_id = db.scalar(select(SkillRecord.id).where(SkillRecord.name == 'my-notes'))
        other = resolve_user(db, Principal(id='bob', issuer='test')).id
    index = lambda: _do(database, session_index, tenant.id, sid, target, owner)
    assert 'my-notes' not in index()
    _do(database, private.set_enabled, tenant.id, owner, skill_id, target, True)
    assert 'my-notes' in index()
    assert 'example' in _do(database, read_for_run, tenant.id, target, 'my-notes', 'references/guide.md', owner)
    with pytest.raises(NotFound):
        _do(database, read_for_run, tenant.id, target, 'my-notes', user_id=other)
    with pytest.raises(Conflict):
        _do(database, private.create, tenant.id, owner, MD, agent_id=target)
    _do(database, private.set_enabled, tenant.id, owner, skill_id, target, False)
    assert 'my-notes' not in index()
    with pytest.raises(NotFound):
        _do(database, read_for_run, tenant.id, target, 'my-notes', user_id=owner)
    _save(database, tenant, owner, target)
    with pytest.raises(Conflict):
        _do(database, private.set_enabled, tenant.id, owner, skill_id, target, True)


def test_my_skill_activation_and_draft_http(database, ids):
    tenant, model, owner, origin = ids
    target = _agent(database, tenant, model, [], name='Reader')
    _save(database, tenant, owner, origin)
    base = f'/api/v1/tenants/{tenant.id}'
    client = _client(database, PRINCIPAL)
    skill, = client.get(base + '/my-skills').json()['skills']
    path = f"{base}/my-skills/{skill['id']}/agents/{target}"
    assert client.put(path, json={'enabled': True}).json() == {'enabled': True}
    listed, = client.get(base + '/my-skills').json()['skills']
    assert set(listed['enabled_agent_ids']) == {str(origin), str(target)}
    _do(database, private.create, tenant.id, owner, MD.replace('my-notes', 'scratch'), agent_id=origin)
    draft = base + '/my-skill-drafts/scratch'
    preview = client.get(f'{draft}?agent_id={origin}').json()
    assert 'scratch' in preview['skill_md']
    # 来源智能体没有 save_skill 权限，预览不会授予保存能力。
    assert client.post(f'{draft}/save?agent_id={origin}', json={'digest': preview['digest']}).status_code == 404
    stranger = _client(database, Principal(id='mallory', issuer='test'))
    assert stranger.get(f'{draft}?agent_id={origin}').status_code in (403, 404)
    assert stranger.put(path, json={'enabled': False}).status_code in (403, 404)


def test_independent_session_drafts_require_explicit_selection(database, ids):
    from uuid import uuid4
    tenant, _, alice, agent = ids
    keys = []
    for content in ("first", "second"):
        with database() as db, db.begin():
            db.info["skill_draft_session"] = uuid4()
            private.create(db, tenant.id, alice, MD + content, agent_id=agent)
            keys.append(private.draft_id(db, "my-notes"))
    assert keys[0] != keys[1]
    with pytest.raises(Conflict, match="skill_draft_id_required"), database() as db, db.begin():
        private.preview(db, tenant.id, alice, agent, "my-notes")
    with database() as db, db.begin():
        db.info["skill_draft_id"] = keys[0]
        private.save(db, tenant.id, alice, "my-notes", agent_id=agent)
    with pytest.raises(Conflict, match="skill_base_changed"), database() as db, db.begin():
        db.info["skill_draft_id"] = keys[1]
        private.save(db, tenant.id, alice, "my-notes", agent_id=agent)


@pytest.mark.parametrize("edited", [False, True])
def test_build_only_consumes_an_unchanged_draft_on_activation(database, ids, monkeypatch, edited):
    from nexus_platform.skills import service
    from nexus_platform.persistence.models import SkillDraftRecord
    tenant, _, user, agent = ids
    monkeypatch.setattr(service, "sandbox_can_build", lambda *_: True)
    result = _save(database, tenant, user, agent, files={"requirements.txt": "example\n"})
    assert result["build_state"] == "installing"
    key = (tenant.id, agent, user, "my-notes", "")
    with database() as db, db.begin():
        draft = db.get(SkillDraftRecord, key)
        assert draft is not None
        if edited:
            draft.skill_md += "more text"
    with database() as db, db.begin():
        version = db.scalar(select(SkillVersionRecord).where(SkillVersionRecord.content_hash == result["content_hash"]))
        service.activate(db, db.get(SkillRecord, version.skill_id), version, user)
    with database() as db:
        assert (db.get(SkillDraftRecord, key) is not None) == edited


def test_explicit_legacy_draft_selection_with_same_name(database, ids):
    from uuid import UUID, uuid4
    tenant, _, user, agent = ids
    _do(database, private.create, tenant.id, user, MD, {}, agent_id=agent)
    with database() as db, db.begin():
        db.info["skill_draft_session"] = uuid4()
        private.create(db, tenant.id, user, MD + "new", {}, agent_id=agent)
    with database() as db:
        result = private.run_as_member(db, PRINCIPAL, tenant.id, private.preview, agent, "my-notes",
                                       draft_id=UUID(int=0))
        assert result["skill_md"] == MD
