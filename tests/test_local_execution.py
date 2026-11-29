"""Local runs in the Worker environment; isolation remains an explicit backend choice."""
import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from nexus_core.sandbox import SandboxError
from nexus_sandbox import acceptance, build
from nexus_sandbox.backends import local
from nexus_sandbox.manager import SandboxManager
from nexus_sandbox.settings import SandboxSettings


def session(tmp_path, **overrides):
    values = dict(backend='local', allow_local=True, workspace_root=str(tmp_path / 'work space'))
    values.update(overrides)
    return SandboxManager(SandboxSettings(**values)).session('t', 's', user_id='u')


def test_direct_skill_uses_worker_python_preserves_args_stdin_and_host_access(tmp_path, monkeypatch):
    monkeypatch.setattr('nexus_sandbox.backends.bwrap.find_binary', lambda: None)
    outside = tmp_path / 'outside.txt'
    outside.write_text('host-visible')
    current = session(tmp_path)
    directory = current.project_skill('hello', 'a' * 64, {'scripts/run.py':
        'import json,sys,pathlib,os\nprint(json.dumps([sys.executable,sys.argv[1:],sys.stdin.read(),'
        'pathlib.Path(sys.argv[1]).read_text(),os.environ["NEXUS_DATA_DIR"]]))'})
    arguments = [str(outside), 'a b', '$(touch injected)', 'a&b', '"quoted"', '%PATH%', '中文']
    result = asyncio.run(current.exec_script('python3', directory + '/scripts/run.py', arguments,
        env=current.skill_environment(directory), stdin='原样输入', timeout_seconds=5, max_timeout=5))
    assert result.exit_code == 0
    python, args, stdin, content, data = json.loads(result.stdout)
    assert python == sys.executable and args == arguments and stdin == '原样输入'
    assert content == 'host-visible' and data == str(current.data_dir.resolve())
    assert not (current.files.roots['/workspace'] / 'injected').exists()


def test_local_is_not_an_isolation_acceptance_candidate(tmp_path):
    with pytest.raises(SandboxError, match='sandbox_acceptance_requires_isolating_backend'):
        asyncio.run(acceptance.run(SandboxSettings(backend='local', allow_local=True)))
    with pytest.raises(SandboxError, match='sandbox_local_not_allowed'):
        session(tmp_path, allow_local=False)


def test_windows_shell_and_python_argv_use_native_execution(tmp_path, monkeypatch):
    current = session(tmp_path)
    executor = current.executor._inner
    monkeypatch.setattr(local, 'WINDOWS', True)
    monkeypatch.setenv('COMSPEC', 'C:\\Windows\\System32\\cmd.exe')
    execute = AsyncMock()
    monkeypatch.setattr(executor, 'run_argv', execute)
    asyncio.run(executor.run('echo hello', cwd='/workspace', timeout_seconds=1, output_limit=50))
    assert execute.call_args.args[0] == ['C:\\Windows\\System32\\cmd.exe', '/d', '/s', '/c', 'echo hello']
    asyncio.run(executor.run_script('python3', 'C:/skill/run.py', ['a&b', 'a b'], env_base='C:/env',
        cwd='/workspace', timeout_seconds=1, output_limit=50))
    assert execute.call_args.args[0] == ['C:/env/venv/Scripts/python.exe', 'C:/skill/run.py', 'a&b', 'a b']


def test_cancel_local_command_stops_the_process_tree(tmp_path):
    current = session(tmp_path)
    async def cancel():
        task = asyncio.create_task(current.executor._inner.run_argv(
            [sys.executable, '-c', 'import time;print("started",flush=True);time.sleep(30)'],
            cwd='/workspace', timeout_seconds=40, output_limit=100))
        await asyncio.sleep(.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
    asyncio.run(cancel())


def test_local_dependency_build_supports_space_paths_without_shell_or_bwrap(tmp_path, monkeypatch):
    settings = SandboxSettings(backend='local', allow_local=True)
    calls = []
    async def execute(argv, **kwargs):
        calls.append((argv, kwargs))
        return 0, '[]' if 'list' in argv else ''
    monkeypatch.setattr(build, '_run', execute)
    result = asyncio.run(build.build_environment(settings, tmp_path / 'space path',
        {'requirements.txt': ''}, job='test'))
    assert result.ok and calls[0][0][0] == sys.executable
    assert all('/bin/sh' not in argv and 'bwrap' not in argv for argv, _ in calls)
    assert '--format=json' in calls[-1][0]


def test_windows_file_branch_reads_and_atomically_replaces(tmp_path, monkeypatch):
    from nexus_sandbox import files, paths
    current = session(tmp_path)
    monkeypatch.setattr(files, '_WINDOWS', True)
    monkeypatch.setattr(paths, '_WINDOWS', True)
    async def exchange():
        await current.write_file('/workspace/中文.txt', 'hello', append=False)
        await current.edit_file('/workspace/中文.txt', 'hello', 'updated')
        return await current.read_file('/workspace/中文.txt', start_line=1, max_lines=10)
    assert asyncio.run(exchange()).text == 'updated'
    for invalid in ['/workspace/C:/escape', '/workspace/a\\..\\escape']:
        with pytest.raises(SandboxError, match='sandbox_path_invalid'):
            paths.resolve(invalid, current.files.roots)


def test_windows_execution_lock_uses_byte_zero_and_retries_contention(tmp_path, monkeypatch):
    import errno
    from types import SimpleNamespace
    from nexus_sandbox import leases
    calls = []
    def locking(fd, mode, size):
        calls.append((os.lseek(fd, 0, os.SEEK_CUR), size))
        if len(calls) == 1:
            raise OSError(errno.EACCES, 'busy')
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(locking=locking, LK_NBLCK=1))
    monkeypatch.setattr(leases, '_WINDOWS', True)
    with leases.mutation(tmp_path, 'test'):
        pass
    assert calls == [(0, 1), (0, 1)]
