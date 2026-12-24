"""Skills inside the sandbox: projection, command environment and standard input
(openspec 2026-11-07-skill-evolution, S2)."""
import asyncio
import os
import stat

import pytest

from nexus_core.sandbox import SandboxError
from nexus_sandbox import skills as projection
from nexus_sandbox.backends.bwrap import BwrapBackend
from nexus_sandbox.backends.docker import DockerBackend
from nexus_sandbox.manager import SandboxManager
from nexus_sandbox.session import MAX_STDIN_BYTES
from nexus_sandbox.settings import SandboxSettings

HASH = 'a' * 64


def run(coro):
    return asyncio.run(coro)


def local_session(tmp_path, **overrides):
    settings = SandboxSettings(enabled=True, backend='local', workspace_root=str(tmp_path / 'sbx'), allow_local=True, **overrides)
    return SandboxManager(settings).session('t1', 's1')


# ------------------------------------------------------------------ projection

def test_a_skill_is_written_once_under_a_content_addressed_name(tmp_path):
    target = projection.project(tmp_path, 'report-writer', HASH, {'SKILL.md': 'x', 'scripts/run.py': 'print(1)', 'refs/a/b.md': 'y'})
    assert target.name == 'report-writer@' + 'a' * 12
    assert (target / 'scripts' / 'run.py').read_text() == 'print(1)' and (target / 'refs' / 'a' / 'b.md').read_text() == 'y'
    assert not os.access(target / 'SKILL.md', os.W_OK) or os.geteuid() == 0  # files are read-only
    with pytest.raises(SandboxError):
        projection.project(tmp_path, 'report-writer', HASH, {'SKILL.md': 'other'})
    assert (target / 'SKILL.md').read_text() == 'x'  # the same content hash is never overwritten
    assert not [p for p in tmp_path.iterdir() if p.name.startswith('.tmp-')]  # no staging directory is left behind


def test_a_different_hash_is_a_different_directory(tmp_path):
    first = projection.project(tmp_path, 'skill', HASH, {'SKILL.md': '1'})
    second = projection.project(tmp_path, 'skill', 'b' * 64, {'SKILL.md': '2'})
    assert first != second and (first / 'SKILL.md').read_text() == '1' and (second / 'SKILL.md').read_text() == '2'


@pytest.mark.parametrize('name, content_hash', [('', HASH), ('../x', HASH), ('a b', HASH), ('x' * 65, HASH), ('ok', 'short'),
                                                 ('ok', 'XYZ' * 10), ('ok', '../' + 'a' * 20)])
def test_unsafe_names_and_hashes_are_refused(tmp_path, name, content_hash):
    with pytest.raises(SandboxError) as error:
        projection.project(tmp_path, name, content_hash, {'SKILL.md': 'x'})
    assert error.value.code == 'sandbox_skill_invalid'


@pytest.mark.parametrize('path', ['', '/etc/passwd', '../x', 'a/../../x', 'a//b', './a', 'a\\b', 'a\x00b', 'x' * 201])
def test_files_cannot_leave_the_skill_directory(tmp_path, path):
    with pytest.raises(SandboxError) as error:
        projection.project(tmp_path, 'skill', HASH, {'SKILL.md': 'x', path: 'y'})
    assert error.value.code == 'sandbox_skill_invalid'
    assert not [p for p in tmp_path.rglob('*') if p.name == 'y' or p.name.startswith('skill@')]


def test_file_count_and_size_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(projection, 'MAX_FILES', 3)
    with pytest.raises(SandboxError, match='sandbox_skill_too_large'):
        projection.project(tmp_path, 'skill', HASH, {f'f{i}.md': 'x' for i in range(4)})
    monkeypatch.setattr(projection, 'MAX_BYTES', 10)
    with pytest.raises(SandboxError, match='sandbox_skill_too_large'):
        projection.project(tmp_path, 'skill', HASH, {'a.md': 'x' * 11})


def test_binary_files_are_projected_byte_for_byte(tmp_path):
    target = projection.project(tmp_path, 'skill', HASH, {'SKILL.md': 'x', 'assets/blob.bin': bytes(range(256))})
    assert (target / 'assets' / 'blob.bin').read_bytes() == bytes(range(256))


def test_private_draft_mirror_tracks_database_draft_contents(tmp_path):
    root = tmp_path / 'users' / 'u1' / 'workspace/tmp/skills/session'
    body = '---\nname: hello\ndescription: test\n---\n# Hello\n'
    projection.sync_draft(root, 'hello', {'SKILL.md': body, 'scripts/run.py': 'print(1)'})
    assert (root / 'hello' / 'SKILL.md').read_text() == body
    assert (root / 'hello' / 'scripts' / 'run.py').read_text() == 'print(1)'
    projection.sync_draft(root, 'hello', {'SKILL.md': body})
    assert not (root / 'hello' / 'scripts' / 'run.py').exists()
    projection.sync_draft(root, 'hello', None)
    assert not (root / 'hello').exists()


def test_user_data_is_persistent_and_exposed_only_at_the_data_mount(tmp_path):
    settings = SandboxSettings(enabled=True, backend='local', workspace_root=str(tmp_path / 'sbx'), allow_local=True)
    manager = SandboxManager(settings)
    first = manager.session('t1', 's1', user_id='u1')
    second = manager.session('t1', 's2', user_id='u1')
    assert first.data_dir == second.data_dir
    assert not first.data_dir.exists()  # materialized lazily on first command, never eagerly
    run(first.exec('true', cwd='/workspace', timeout_seconds=5))
    assert (first.data_dir / 'tmp').is_dir()
    env = first.skill_environment('/skills/hello@hash')
    assert env['NEXUS_DATA_DIR'] == str(first.data_dir.resolve())
    assert env['TMPDIR'] == str(first.data_dir.resolve()) + '/tmp'
    assert manager.bwrap is None



# ------------------------------------------------------------------ the session

def test_the_session_projects_a_hashed_skill_into_the_jail_visible_read_only_root(tmp_path):
    session = local_session(tmp_path)
    directory = session.project_skill('report-writer', HASH, {'SKILL.md': 'body', 'scripts/hello.sh': 'echo hi'})
    assert directory.endswith('/skills/report-writer@' + 'a' * 12)
    assert directory.startswith(str(session.skills_dir.resolve()))
    env = session.skill_environment(directory)
    assert env['NEXUS_SKILL_DIR'] == directory and env['NEXUS_SKILL_OUTPUT_DIR'] == str(session.files.roots['/outputs'].resolve())
    result = run(session.exec('sh "$NEXUS_SKILL_DIR/scripts/hello.sh"', cwd='/workspace', timeout_seconds=5, env=env))
    assert (result.exit_code, result.stdout.strip()) == (0, 'hi')


def test_the_containers_see_projected_skills_at_slash_skills(tmp_path):
    for backend in ('docker', 'bwrap'):
        settings = SandboxSettings(enabled=True, backend=backend, workspace_root=str(tmp_path / backend))
        session = SandboxManager(settings).session('t1', 's1')
        assert session.project_skill('s', HASH, {'SKILL.md': 'x'}) == '/skills/s@' + 'a' * 12
        assert session.skill_environment('/skills/s@x')['NEXUS_SKILL_OUTPUT_DIR'] == '/outputs'


def test_standard_input_reaches_the_command_and_its_size_is_bounded(tmp_path):
    session = local_session(tmp_path)
    result = run(session.exec('cat', cwd='/workspace', timeout_seconds=5, stdin='line one\n"quoted" $HOME\n'))
    assert result.stdout == 'line one\n"quoted" $HOME\n'  # quotes, newlines and shell characters are kept exactly
    assert run(session.exec('cat', cwd='/workspace', timeout_seconds=5, stdin='')).stdout == ''
    assert run(session.exec('echo ${X:-unset}', cwd='/workspace', timeout_seconds=5)).stdout.strip() == 'unset'  # no stdin: closed
    with pytest.raises(SandboxError, match='sandbox_stdin_too_large'):
        run(session.exec('cat', cwd='/workspace', timeout_seconds=5, stdin='x' * (MAX_STDIN_BYTES + 1)))
    big = run(session.exec('wc -c', cwd='/workspace', timeout_seconds=5, stdin='é' * (MAX_STDIN_BYTES // 2)))
    assert big.stdout.strip() == str(MAX_STDIN_BYTES)  # the limit counts bytes, not characters


def test_a_command_that_ignores_its_input_does_not_hang_or_fail(tmp_path):
    session = local_session(tmp_path)
    result = run(session.exec('echo done', cwd='/workspace', timeout_seconds=5, stdin='x' * 60_000))
    assert (result.exit_code, result.stdout.strip()) == (0, 'done')


@pytest.mark.parametrize('env', [{'lower': 'x'}, {'BAD-NAME': 'x'}, {'1X': 'x'}, {'OK': 'a\x00b'}, {'OK': 'x' * 5000}])
def test_only_wellformed_environment_variables_are_passed(tmp_path, env):
    with pytest.raises(SandboxError, match='sandbox_env_invalid'):
        run(local_session(tmp_path).exec('true', cwd='/workspace', timeout_seconds=5, env=env))


def test_projection_without_a_skills_directory_is_refused(tmp_path):
    session = local_session(tmp_path)
    session.skills_dir = None
    with pytest.raises(SandboxError, match='sandbox_skills_unavailable'):
        session.project_skill('s', HASH, {'SKILL.md': 'x'})


# ------------------------------------------------------------------ backend arguments

def test_docker_mounts_skills_read_only_and_passes_environment_and_input(tmp_path):
    backend = DockerBackend(SandboxSettings(enabled=True, backend='docker'))
    args = backend.run_arguments('n', tmp_path / 'w', tmp_path / 'o', tmp_path / 's')
    assert f'{(tmp_path / "s").resolve()}:/skills:ro' in args
    plain = backend.exec_arguments('n', 'true', '/workspace', 5, 'tok')
    assert '-i' not in plain and '-e' not in plain
    full = backend.exec_arguments('n', 'true', '/workspace', 5, 'tok', {'NEXUS_SKILL_DIR': '/skills/s@abc'}, True)
    assert full[:3] == ['exec', '-i', '-w'] and ['-e', 'NEXUS_SKILL_DIR=/skills/s@abc'] == full[full.index('-e'):full.index('-e') + 2]
    assert full.index('n') > full.index('-e')  # options come before the container name


def test_bwrap_binds_skills_read_only_and_sets_the_environment(tmp_path):
    backend = BwrapBackend(SandboxSettings(enabled=True, backend='bwrap'))
    skills = tmp_path / 's'
    skills.mkdir()
    args = backend.jail_arguments(tmp_path / 'w', tmp_path / 'o', '/workspace', 'true', {'NEXUS_SKILL_DIR': '/skills/x'}, skills)
    at = args.index(str(skills.resolve()))
    assert args[at - 1:at + 2] == ['--ro-bind', str(skills.resolve()), '/skills']
    assert args[args.index('NEXUS_SKILL_DIR') - 1] == '--setenv' and args[args.index('NEXUS_SKILL_DIR') + 1] == '/skills/x'
    without = backend.jail_arguments(tmp_path / 'w', tmp_path / 'o', '/workspace', 'true')
    assert '/skills' not in without


def test_drafts_live_under_workspace_skill_drafts_across_backends(tmp_path):
    session = local_session(tmp_path)
    roots = [entry.path for entry in run(session.list_files('/', limit=10))]
    assert roots == ['/workspace', '/outputs']

    body = '---\nname: demo\ndescription: Demo draft\n---\n# Demo\n'
    run(session.write_file('/workspace/skill-drafts/demo/SKILL.md', body, append=False))
    run(session.write_file('/workspace/skill-drafts/demo/scripts/hi.py', 'print("hi")\n', append=False))
    res = run(session.exec('printf "%s" "$NEXUS_SKILL_DRAFTS_DIR"', cwd='/workspace/skill-drafts/demo', timeout_seconds=5))
    assert res.exit_code == 0 and res.stdout == str(session.draft_base.resolve())

    # Empty session cleanup removes session dirs but never deletes persistent skill drafts.
    session.cleanup_empty()
    assert (session.draft_base / 'demo' / 'SKILL.md').is_file()

    # read_draft ignores __pycache__ / dotfiles and rejects disallowed top-level files.
    cache_dir = session.draft_base / 'demo' / 'scripts' / '__pycache__'
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / 'hi.cpython-311.pyc').write_bytes(b'\x00')
    (session.draft_base / 'demo' / '.DS_Store').write_text('x', encoding='utf-8')
    assert session.read_skill_draft('demo') == {'SKILL.md': body, 'scripts/hi.py': 'print("hi")\n'}

    (session.draft_base / 'demo' / 'stray.txt').write_text('bad', encoding='utf-8')
    with pytest.raises(SandboxError, match='skill_draft_path_not_allowed'):
        session.read_skill_draft('demo')

    # Removing the last draft clears the empty skill-drafts directory too.
    session.sync_skill_draft('demo', None)
    assert not session.draft_base.exists()

    # Docker and bwrap expose NEXUS_SKILL_DRAFTS_DIR under /workspace without an extra /drafts mount.
    skills = tmp_path / 's'
    drafts = tmp_path / 'w' / 'skill-drafts'
    docker_args = DockerBackend(SandboxSettings(enabled=True, backend='docker')).run_arguments(
        'n', tmp_path / 'w', tmp_path / 'o', skills, drafts=drafts
    )
    assert f'{skills.resolve()}:/skills:ro' in docker_args
    assert f'{drafts.resolve()}:/drafts' not in docker_args
    assert 'NEXUS_SKILL_DRAFTS_DIR=/workspace/skill-drafts' in docker_args

    bwrap_args = BwrapBackend(SandboxSettings(enabled=True, backend='bwrap')).jail_arguments(
        tmp_path / 'w', tmp_path / 'o', '/workspace/skill-drafts', 'true', skills=skills, drafts=drafts
    )
    assert '/drafts' not in bwrap_args
    assert bwrap_args[bwrap_args.index('NEXUS_SKILL_DRAFTS_DIR') + 1] == '/workspace/skill-drafts'


def test_skill_workspace_works_independently_of_execution_environment(tmp_path):
    from types import SimpleNamespace
    from nexus_tools.builtins.registration import builtins
    from nexus_tools.builtins.services import RunServices

    ws = projection.skill_workspace_for(tmp_path / 'ws', tenant_dir='研发空间', session_dir='会话', user_dir='张三')
    assert not ws.skills_dir.exists()  # lazy: never creates dirs on construction
    with pytest.raises(SandboxError, match='sandbox_session_invalid'):
        projection.skill_workspace_for(tmp_path / 'ws', tenant_dir='../escape', session_dir='session', user_dir='u')

    body = '---\nname: doc-skill\ndescription: Docs only\n---\n# Steps\nFollow refs/guide.md.\n'
    captured = {}

    class StubStore:
        async def skill_manage(self, action, arguments, *, workspace_files=None):
            captured['manage'] = (action, workspace_files)
            return {'name': 'doc-skill', 'files': ['refs/guide.md'],
                    '_workspace_files': {'SKILL.md': body, 'refs/guide.md': 'v1'}}

        async def skill_save(self, name, *, workspace_files=None):
            captured['save'] = (name, workspace_files)
            return {'skill': name, 'version': 1, 'verdict': 'safe', 'build_state': 'ready',
                    '_workspace_projection': (HASH, workspace_files)}

    # No sandbox / execution environment wired at all (sandbox=None).
    services = RunServices(StubStore(), {}, sandbox=None, skill_workspace=ws)
    reg = builtins()

    def call(tool_name, **args):
        return run(reg.get(tool_name, 'v1').handler(args, SimpleNamespace(services=services)))

    assert call('manage_skill', action='create', skill_md=body).error_code is None
    assert (ws.drafts_dir / 'doc-skill' / 'refs' / 'guide.md').read_text(encoding='utf-8') == 'v1'

    # Direct edit in session drafts/ is picked up on save_skill, draft is cleaned, and ready version is projected.
    (ws.drafts_dir / 'doc-skill' / 'refs' / 'guide.md').write_text('v2', encoding='utf-8')
    saved = call('save_skill', name='doc-skill')
    assert saved.error_code is None and 'live now' in saved.data
    assert captured['save'][1]['refs/guide.md'] == 'v2'
    assert not (ws.drafts_dir / 'doc-skill').exists()
    assert (ws.skills_dir / ('doc-skill@' + HASH[:12]) / 'refs' / 'guide.md').read_text(encoding='utf-8') == 'v2'

    # Root dependency manifests are allowed in both sync_draft and read_draft, while other root files remain blocked.
    manifest_files = {
        'SKILL.md': body,
        'requirements.txt': 'akshare>=1.14\n',
        'package.json': '{"dependencies": {"dayjs": "^1.11.0"}}\n',
        'package-lock.json': '{"lockfileVersion": 3}\n',
        'scripts/run.py': 'print(1)\n',
    }
    ws.sync_draft('doc-skill', manifest_files)
    assert ws.read_draft('doc-skill') == manifest_files
    (ws.drafts_dir / 'doc-skill' / 'random.txt').write_text('nope', encoding='utf-8')
    with pytest.raises(SandboxError, match='skill_draft_path_not_allowed'):
        ws.read_draft('doc-skill')
    ws.sync_draft('doc-skill', None)

    # skill_sandbox_required keeps its stable error_code while explaining that any execution profile works.
    class FailingStore:
        async def skill_save(self, name, *, workspace_files=None):
            err = ValueError('skill_sandbox_required')
            err.code = 'skill_sandbox_required'
            raise err

    failing = RunServices(FailingStore(), {}, sandbox=None, skill_workspace=ws)
    refused = run(reg.get('save_skill', 'v1').handler({'name': 'x'}, SimpleNamespace(services=failing)))
    assert refused.error_code == 'skill_sandbox_required'
    assert 'execution environment profile' in refused.data and 'local' in refused.data


def test_session_draft_mirror_refuses_redirected_subdirectories(tmp_path):
    root = tmp_path / 'session'
    outside = tmp_path / 'other'
    outside.mkdir()
    (root / 'demo').mkdir(parents=True)
    (root / 'demo/refs').symlink_to(outside, target_is_directory=True)
    body = '---\nname: demo\ndescription: Example\n---\n# Steps\nRead refs/example.md.\n'
    with pytest.raises(SandboxError, match='sandbox_skill_invalid'):
        projection.sync_draft(root, 'demo', {'SKILL.md': body, 'refs/example.md': 'text'})
    assert not list(outside.iterdir())
