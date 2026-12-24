"""Name-based Space->User->Session workspace layout, lazy session dirs, and migration."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from nexus_core.platform import Principal, new_id, utc_now
from nexus_platform.persistence.models import SessionRecord, TenantRecord, UserRecord
from nexus_platform.runs.preparation import prepare_execution
from nexus_platform.runs.service import claim_next, create_run
from nexus_platform.sessions.service import create_session
from nexus_platform.workspace_names import (
    ensure_session_dir, ensure_tenant_dir, ensure_user_dir,
    resolve_workspace_dirs, sanitize_dir_name,
)
from nexus_sandbox.manager import SandboxManager
from nexus_sandbox.settings import SandboxSettings
from test_platform import database  # noqa: F401
from test_skills_platform import PRINCIPAL, _agent, _tenant


def _run(coro):
    return asyncio.run(coro)


def test_sanitize_dir_name_handles_unicode_reserved_and_length():
    assert sanitize_dir_name('研发空间', 'tenant') == '研发空间'
    assert sanitize_dir_name('  My Agent / v1?  ', 'agent') == 'My-Agent-v1'
    assert sanitize_dir_name('CON', 'agent') == 'agent'
    assert sanitize_dir_name('runtime', 'tenant') == 'tenant'
    assert sanitize_dir_name('tenants', 'tenant') == 'tenant'
    assert sanitize_dir_name('   ...---  ', 'session') == 'session'
    assert len(sanitize_dir_name('a' * 100, 'session')) == 64


def test_workspace_dir_names_deduplicate_and_stay_stable_after_rename(database):
    now = utc_now()
    with database() as db, db.begin():
        u1 = UserRecord(id=new_id(), display_name='张三', email='zs1@example.com', status='active', created_at=now)
        u2 = UserRecord(id=new_id(), display_name='张三', email='zs2@example.com', status='active', created_at=now)
        db.add_all([u1, u2])
        db.flush()
        t1 = TenantRecord(id=new_id(), name='研发空间', status='active', created_by=u1.id, created_at=now, updated_at=now)
        t2 = TenantRecord(id=new_id(), name='研发空间', status='active', created_by=u1.id, created_at=now, updated_at=now)
        db.add_all([t1, t2])
        db.flush()
        assert ensure_tenant_dir(db, t1) == '研发空间'
        assert ensure_tenant_dir(db, t2) == '研发空间-2'
        assert ensure_user_dir(db, u1) == '张三'
        assert ensure_user_dir(db, u2) == '张三-2'
        # Renaming display name never mutates the persisted workspace_dir_name.
        t1.name = '已改名空间'
        db.flush()
        assert ensure_tenant_dir(db, t1) == '研发空间'


def test_session_dir_uses_title_plus_id_and_stays_stable_after_rename(database):
    tenant, model_profile = _tenant(database)
    agent_id = _agent(database, tenant, model_profile, [])
    with database() as db:
        s1 = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='周报整理')
        s2 = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='周报整理')
        s_blank = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='   ')
        s_reserved = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='CON')
        s_long = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='a' * 100)
    with database() as db, db.begin():
        r1 = db.get(SessionRecord, s1.id)
        r2 = db.get(SessionRecord, s2.id)
        r_blank = db.get(SessionRecord, s_blank.id)
        r_reserved = db.get(SessionRecord, s_reserved.id)
        r_long = db.get(SessionRecord, s_long.id)
        assert ensure_session_dir(db, r1) == f'周报整理-{s1.id}'
        assert ensure_session_dir(db, r2) == f'周报整理-{s2.id}'
        assert ensure_session_dir(db, r_blank) == f'session-{s_blank.id}'
        assert ensure_session_dir(db, r_reserved) == f'session-{s_reserved.id}'
        long_dir = ensure_session_dir(db, r_long)
        assert long_dir == f'{"a" * 64}-{s_long.id}'
        assert len(long_dir) <= 120
        # Renaming a session title never mutates the persisted workspace_dir_name.
        r1.title = '已改名会话'
        db.flush()
        assert ensure_session_dir(db, r1) == f'周报整理-{s1.id}'
        missing_session_id = new_id()
        with pytest.raises(ValueError, match="workspace owner"):
            resolve_workspace_dirs(db, tenant_id=tenant.id, agent_id=agent_id,
                                   user_id=r1.owner_user_id, session_id=missing_session_id)


def test_agents_share_user_resources_and_unified_skill_drafts(tmp_path):
    manager = SandboxManager(SandboxSettings(enabled=True, backend="local", workspace_root=str(tmp_path), allow_local=True))
    first, second = [manager.session("space", f"s{i}", user_id="user", agent_id=f"a{i}", execution_id=f"run{i}")
                     for i in (1, 2)]
    owner = tmp_path / "tenants/space/users/user"
    ws = owner / "workspace"
    rt = owner / "runtime"
    assert first.home_dir == second.home_dir == rt / "home"
    assert first.data_dir == second.data_dir == ws / "data"
    assert first.layout.skills("private") == second.layout.skills("private") == rt / "skills"
    assert first.skills_dir != second.skills_dir
    assert "/drafts" not in first.files.roots
    assert first.draft_base == second.draft_base == ws / "skill-drafts"
    _run(first.write_file("/workspace/skill-drafts/demo/test.txt", "shared", append=False))
    entries = _run(second.list_files("/workspace/skill-drafts/demo", limit=10))
    assert [entry.path for entry in entries] == ["/workspace/skill-drafts/demo/test.txt"]
    assert not (ws / "agents").exists()


def test_lazy_session_dirs_isolated_home_and_empty_cleanup(tmp_path):
    root = tmp_path / 'workspaces'
    settings = SandboxSettings(enabled=True, backend='local', workspace_root=str(root), allow_local=True)
    manager = SandboxManager(settings)

    s_empty = manager.session(
        't1', 's1', user_id='u1', agent_id='a1',
        tenant_dir='研发空间', user_dir='张三', session_dir='纯文本对话',
    )
    owner_root = root / 'tenants' / '研发空间' / 'users' / '张三'
    user_root = owner_root / 'workspace'
    runtime_root = owner_root / 'runtime'
    sessions_root = runtime_root / 'sessions'

    # Instantiating or listing a session never creates any directories on disk.
    assert not root.exists()
    assert _run(s_empty.list_files('/workspace', limit=10)) == []
    assert s_empty.output_files() == []
    assert not sessions_root.exists()

    # Running a command that leaves no files in workspace/outputs cleans up empty session dirs.
    res = _run(s_empty.exec('printf "%s" "$HOME"', cwd='/workspace', timeout_seconds=5))
    assert res.exit_code == 0
    assert Path(res.stdout).resolve() == (runtime_root / 'home').resolve()
    s_empty.cleanup_empty()
    assert not (sessions_root / '纯文本对话').exists()
    assert not sessions_root.exists()
    assert (runtime_root / 'home').is_dir()
    assert not (user_root / 'home').exists()

    # Writing a file materializes only the needed session directory and survives cleanup_empty().
    s_file = manager.session(
        't1', 's2', user_id='u1', agent_id='a1',
        tenant_dir='研发空间', user_dir='张三', session_dir='有文件的对话',
    )
    _run(s_file.write_file('/workspace/note.txt', 'hello', append=False))
    s_file.cleanup_empty()
    assert (user_root / 'note.txt').read_text() == 'hello'
    assert not (sessions_root / '有文件的对话' / 'outputs').exists()


def test_prepare_execution_resolves_agent_id_and_named_workspace_dirs(database):
    tenant, model_profile = _tenant(database)
    agent_id = _agent(database, tenant, model_profile, [])
    with database() as db:
        session = create_session(db, PRINCIPAL, tenant.id, agent_id=agent_id, title='周报整理')
        create_run(db, PRINCIPAL, tenant.id, session.id, message='你好', idempotency_key='layout-1')
    with database() as db:
        task = claim_next(db, 'layout-worker')
    context = prepare_execution(database, task, 'layout-worker')
    assert context is not None
    assert context.agent_id == agent_id
    assert context.workspace_dirs is not None
    tenant_dir, user_dir, session_dir = context.workspace_dirs
    expected_session_dir = f'周报整理-{session.id}'
    assert session_dir == expected_session_dir
    assert all(part and '/' not in part for part in context.workspace_dirs)
    with database() as db:
        assert db.get(SessionRecord, session.id).workspace_dir_name == expected_session_dir


def test_alembic_workspace_agent_layout_upgrade_and_downgrade(tmp_path):
    db_path = tmp_path / 'migration.db'
    url = f'sqlite:///{db_path}'
    cfg = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
    cfg.attributes['database_url'] = url

    # Upgrade to the revision immediately before workspace_agent_layout.
    command.upgrade(cfg, '82f61bd1c870')
    engine = create_engine(url)
    now = utc_now().isoformat()
    tenant_id = str(new_id())
    user_id = str(new_id())
    lib_skill_id = str(new_id())
    priv_skill_id = str(new_id())
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id, display_name, email, status, created_at) "
            "VALUES (:id, 'U', 'u@t.test', 'active', :now)"
        ), {'id': user_id, 'now': now})
        conn.execute(text(
            "INSERT INTO tenants (id, name, status, created_by, created_at, updated_at) "
            "VALUES (:id, 'T', 'active', :uid, :now, :now)"
        ), {'id': tenant_id, 'uid': user_id, 'now': now})
        conn.execute(text(
            "INSERT INTO skills (id, tenant_id, name, source, owner_user_id, created_by, created_at) "
            "VALUES (:id, :tid, 'lib-skill', 'admin', NULL, :uid, :now)"
        ), {'id': lib_skill_id, 'tid': tenant_id, 'uid': user_id, 'now': now})
        conn.execute(text(
            "INSERT INTO skills (id, tenant_id, name, source, owner_user_id, created_by, created_at) "
            "VALUES (:id, :tid, 'old-private', 'private', :uid, :uid, :now)"
        ), {'id': priv_skill_id, 'tid': tenant_id, 'uid': user_id, 'now': now})
        conn.execute(text(
            "INSERT INTO skill_drafts (tenant_id, owner_user_id, name, skill_md, files, base_hash, updated_at) "
            "VALUES (:tid, :uid, 'old-draft', 'md', '{}', '', :now)"
        ), {'tid': tenant_id, 'uid': user_id, 'now': now})

    # Upgrade to workspace_agent_layout (9a3b5c7d9e1f): legacy private skills & drafts are cleared,
    # library skill survives, and new columns exist.
    command.upgrade(cfg, '9a3b5c7d9e1f')
    inspector = inspect(engine)
    assert 'workspace_dir_name' not in {col['name'] for col in inspector.get_columns('agents')}
    for table in ('tenants', 'users', 'sessions'):
        assert 'workspace_dir_name' in {col['name'] for col in inspector.get_columns(table)}
    assert 'agent_id' in {col['name'] for col in inspector.get_columns('skills')}
    assert 'agent_id' in {col['name'] for col in inspector.get_columns('skill_drafts')}
    with engine.connect() as conn:
        remaining = list(conn.execute(text("SELECT name FROM skills")).scalars())
        assert remaining == ['lib-skill']
        assert list(conn.execute(text("SELECT name FROM skill_drafts")).scalars()) == []

    # Downgrade cleanly back to 82f61bd1c870.
    command.downgrade(cfg, '82f61bd1c870')
    inspector = inspect(engine)
    assert 'agent_id' not in {col['name'] for col in inspector.get_columns('skills')}
    assert 'workspace_dir_name' not in {col['name'] for col in inspector.get_columns('tenants')}

    # Forward upgrade all the way to head keeps workspace layout columns intact.
    command.upgrade(cfg, 'head')
    inspector = inspect(engine)
    assert 'workspace_dir_name' not in {col['name'] for col in inspector.get_columns('agents')}
    for table in ('tenants', 'users', 'sessions'):
        assert 'workspace_dir_name' in {col['name'] for col in inspector.get_columns(table)}
    assert 'agent_id' in {col['name'] for col in inspector.get_columns('skills')}
    assert 'agent_id' in {col['name'] for col in inspector.get_columns('skill_drafts')}
    engine.dispose()


def test_workspace_shared_files_and_filtered_managed_paths(tmp_path):
    from nexus_core.sandbox import SandboxError
    manager = SandboxManager(SandboxSettings(enabled=True, backend="local", workspace_root=str(tmp_path), allow_local=True))
    one, two = (manager.session("t", name, user_id="u") for name in ("first", "second"))
    other = manager.session("t", "third", user_id="other")
    _run(one.write_file("/workspace/custom/note", "shared", append=False))
    assert _run(two.read_file("/workspace/custom/note", start_line=1, max_lines=10)).text == "shared"
    assert not _run(other.list_files("/workspace", limit=10))
    _run(one.write_file("/outputs/private", "secret", append=False))
    assert not _run(two.search_files("secret", "/workspace", glob="*", regex=False, limit=10))
    # /workspace/data is freely writable and editable, including custom subdirectories.
    _run(one.write_file("/workspace/data/custom_skill/state.json", '{"v": 1}', append=False))
    _run(two.edit_file("/workspace/data/custom_skill/state.json", '"v": 1', '"v": 2'))
    assert _run(one.read_file("/workspace/data/custom_skill/state.json", start_line=1, max_lines=10)).text == '{"v": 2}'
    for name in ("sessions", "home", "tmp", "skills"):
        with pytest.raises(SandboxError):
            _run(two.write_file(f"/workspace/{name}/forged", "x", append=False))
    (one.layout.workspace / "alias").symlink_to(one.files.roots["/outputs"])
    with pytest.raises(SandboxError):
        _run(two.read_file("/workspace/alias/private", start_line=1, max_lines=10))


def test_project_rules_nested_scope_and_validation(tmp_path):
    from nexus_worker.project_rules import read_rules
    from nexus_core.runtime import RuntimeFault
    cwd = tmp_path / "project/demo"
    cwd.mkdir(parents=True)
    (tmp_path / "AGENTS.md").write_text("root")
    (cwd / "AGENTS.md").write_text("ignored")
    (cwd / "AGENTS.override.md").write_text("chosen")
    assert read_rules(tmp_path, cwd) == {"AGENTS.md": "root", "project/demo/AGENTS.override.md": "chosen"}
    assert read_rules(tmp_path, tmp_path) == {"AGENTS.md": "root"}
    for invalid in (b"x" * 32768, bytes([255])):
        (cwd / "AGENTS.override.md").write_bytes(invalid)
        with pytest.raises(RuntimeFault):
            read_rules(tmp_path, cwd)
    (cwd / "AGENTS.override.md").unlink()
    (cwd / "AGENTS.override.md").symlink_to(tmp_path / "AGENTS.md")
    with pytest.raises(RuntimeFault):
        read_rules(tmp_path, cwd)


def test_project_rules_reject_replacement_during_review(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from nexus_worker.project_rules import confirmed_rules
    from nexus_core.runtime import RuntimeFault
    path = tmp_path / "AGENTS.md"
    path.write_text("approved")
    async def decide(_):
        path.write_text("changed")
        return "approved"
    store = SimpleNamespace(project_rules_approved=AsyncMock(return_value=False),
                            context=SimpleNamespace(automation=None), poll_inline_approval=decide,
                            begin_inline_approval=AsyncMock(return_value="approval"))
    with pytest.raises(RuntimeFault):
        _run(confirmed_rules(store, SimpleNamespace(check=lambda: None), tmp_path))


def test_legacy_workspace_does_not_block_native_or_codex(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from nexus_core.workspace import WorkspaceLayout
    from nexus_worker import codex
    layout = WorkspaceLayout(tmp_path, "t", "u")
    for name in (".codex", "sessions", "skills", "home", "data"):
        legacy = layout.owner / name
        legacy.mkdir(parents=True)
        (legacy / "note").write_text("original")
    monkeypatch.setattr(codex, "workspace_root", lambda: tmp_path)
    context = SimpleNamespace(workspace_dirs=("t", "u", "first"), budgets={}, tenant_id="t")
    holder = codex._prepare_session_workspace(context)
    assert holder.workspace_dir == layout.workspace
    assert holder.outputs_dir == layout.session("first") / "outputs"
    assert codex.user_codex_home(tmp_path, "t", "u") == layout.codex_home
    manager = SandboxManager(SandboxSettings(enabled=True, backend="local", workspace_root=str(tmp_path), allow_local=True))
    session = manager.session("t", "new", user_id="u")
    _run(session.write_file("/workspace/note", "new", append=False))
    assert (holder.workspace_dir / "note").read_text() == "new"
    for name in (".codex", "sessions", "skills", "home", "data"):
        assert (layout.owner / name / "note").read_text() == "original"


@pytest.mark.parametrize("name", ["runtime", "workspace"])
def test_redirected_workspace_still_rejected(tmp_path, name):
    from nexus_core.sandbox import SandboxError
    from nexus_sandbox.paths import check_user_layout
    owner = tmp_path / "user"
    owner.mkdir()
    (owner / name).symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(SandboxError):
        check_user_layout(owner)
