"""业务目录按空间和用户共享，容器和产物按会话及运行隔离。

The tenant and session ids become directory names, so they are validated as UUID-like tokens first. A lease
is held by the Run using it; idle containers are removed after `idle_seconds` while the workspace directory
stays until the retention policy deletes it. `reap` also removes containers whose lease this process no
longer knows (left behind by a crash).
"""
from __future__ import annotations

import re
import os
import sys
import stat
import time
from pathlib import Path

from .backends.docker import DockerBackend, DockerExecutor, container_name
from .backends.bwrap import BwrapBackend, BwrapExecutor
from .backends.remote import RemoteExecutor
from .backends.local import LocalExecutor
from .files import HostFileStore
from . import leases
from .session import SandboxSession
from .settings import SandboxSettings
from nexus_core.sandbox import SandboxError
from nexus_core.workspace import WorkspaceLayout

_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')


class _TouchingExecutor:
    """Forwards to the real executor and records the use time around each command.

    `reap` judges idleness by the last use. Without this, a Run that outlasts `idle_seconds` would have its
    container removed in the middle of a command, because the time was only set when the session was created.
    Other attributes (mount paths, `close`, `supports_background`) pass through unchanged.
    """

    def __init__(self, inner, touch, settings=None, data_lock=None, prepare=None):
        self._inner, self._touch, self._settings, self._data_lock, self._prepare = inner, touch, settings, data_lock, prepare

    async def run(self, *args, **kwargs):
        self._touch()
        if self._prepare is not None:
            self._prepare(kwargs.get("env") or {})
        try:
            if self._data_lock is not None:
                async with leases.hold(*self._data_lock):
                    if self._settings is not None:
                        async with leases.hold(self._settings.root, self._inner.name):
                            from .disk_quota import ensure
                            import asyncio
                            await asyncio.to_thread(ensure, self._settings, self._inner.workspace)
                            return await self._inner.run(*args, **kwargs)
                    return await self._inner.run(*args, **kwargs)
            if self._settings is not None:
                async with leases.hold(self._settings.root, self._inner.name):
                    from .disk_quota import ensure
                    import asyncio
                    await asyncio.to_thread(ensure, self._settings, self._inner.workspace)
                    return await self._inner.run(*args, **kwargs)
            return await self._inner.run(*args, **kwargs)
        finally:
            self._touch()

    async def run_script(self, *args, **kwargs):
        """Apply the same user-data serialization to direct local skill execution."""
        self._touch()
        if self._prepare is not None:
            self._prepare(kwargs.get("env") or {})
        try:
            if self._data_lock is not None:
                async with leases.hold(*self._data_lock):
                    return await self._inner.run_script(*args, **kwargs)
            return await self._inner.run_script(*args, **kwargs)
        finally:
            self._touch()

    def __getattr__(self, name):
        return getattr(self._inner, name)


class SandboxManager:
    """Creates sessions and reclaims idle ones. One instance per process."""

    def __init__(self, settings: SandboxSettings, *, docker: DockerBackend | None = None):
        self.settings = settings
        self.docker = docker or (DockerBackend(settings) if settings.backend == 'docker' else None)
        self.bwrap = BwrapBackend(settings) if settings.backend == 'bwrap' else None
        self._last_used: dict[str, float] = {}
        self._executors: dict[str, object] = {}

    def session(self, tenant_id: str, session_id: str, *, user_id: str | None = None,
                agent_id: str | None = None, tenant_dir: str | None = None,
                user_dir: str | None = None, session_dir: str | None = None,
                default_timeout: float = 30, output_limit: int = 20_000,
                execution_id: str | None = None) -> SandboxSession:
        """The session for this (tenant, user, session); directories are materialized lazily on first use."""
        if not _ID.fullmatch(str(tenant_id)) or not _ID.fullmatch(str(session_id)):
            raise SandboxError('sandbox_session_invalid')
        if user_id is not None and not _ID.fullmatch(str(user_id)):
            raise SandboxError('sandbox_session_invalid')
        if agent_id is not None and not _ID.fullmatch(str(agent_id)):
            raise SandboxError('sandbox_session_invalid')
        t_dir = tenant_dir or str(tenant_id)
        u_dir = user_dir or (str(user_id) if user_id is not None else 'default')
        s_dir = session_dir or str(session_id)
        try:
            layout = WorkspaceLayout(self.settings.root.resolve(), t_dir, u_dir)
            from .paths import check_user_layout
            check_user_layout(layout.owner)
            base = layout.session(s_dir)
        except ValueError:
            raise SandboxError('sandbox_session_invalid') from None
        user_root, workspace, outputs = layout.owner, layout.workspace if user_id is not None or user_dir else base / 'workspace', base / 'outputs'
        private = layout.skills('private')
        skills = private
        if execution_id is not None:
            if not _ID.fullmatch(execution_id):
                raise SandboxError('sandbox_session_invalid')
            skills = layout.root / 'runtime' / 'skill_views' / execution_id
        drafts = layout.drafts(s_dir)
        home = layout.resource('home')
        has_user_scope = user_id is not None or user_dir is not None
        data = layout.resource('data') if has_user_scope else None
        envs = self.settings.envs_root

        def verify_paths() -> None:
            for path in (workspace, outputs, skills, drafts, home, data):
                if path is not None and path.resolve() != path:
                    raise SandboxError('sandbox_workspace_invalid')

        verify_paths()

        def prepare_mounts(env: dict[str, str]) -> None:
            verify_paths()
            mount_dirs = (skills, home, envs) if self.settings.backend == 'local' else (workspace, outputs, skills, home, envs, drafts)
            for directory in mount_dirs:
                directory.mkdir(parents=True, exist_ok=True)
            if data is not None:
                data.mkdir(parents=True, exist_ok=True)
                if execution_id:
                    run_tmp = layout.resource("tmp") / "runs" / execution_id
                    if run_tmp.resolve() != run_tmp:
                        raise SandboxError("sandbox_workspace_invalid")
                    run_tmp.mkdir(parents=True, exist_ok=True)
                temporary = data / 'tmp'
                temporary.mkdir(exist_ok=True)
                # Never follow a workspace symlink while preparing/chowning a mount. These directories are
                # user writable at runtime, so a replaced mount root must fail closed before a new command.
                extra = []
                if temporary.resolve() != temporary:
                    raise SandboxError("sandbox_workspace_invalid")
                if execution_id and "NEXUS_SKILL_DIR" in env and "NEXUS_DATA_DIR" in env:
                    # 可信调用环境按本次命令传递，避免并发调用互相覆盖技能标识。
                    skill_id = env["NEXUS_DATA_DIR"].rsplit("/", 1)[-1]
                    if not _ID.fullmatch(skill_id) or skill_id in (".", ".."):
                        raise SandboxError("sandbox_workspace_invalid")
                    extra = [data / "skills", data / "skills" / skill_id, run_tmp]
                    for item in extra:
                        if item.resolve() != item:
                            raise SandboxError("sandbox_workspace_invalid")
                        item.mkdir(exist_ok=True)
                checked = [user_root, data, temporary, home, *extra]
                if self.settings.backend != 'local':
                    checked.append(drafts)
                for directory in checked:
                    try:
                        mode = directory.lstat().st_mode
                    except OSError:
                        raise SandboxError('sandbox_workspace_invalid') from None
                    if not stat.S_ISDIR(mode):
                        raise SandboxError('sandbox_workspace_invalid')
                if self.settings.backend != 'local' and sys.platform.startswith('linux') and os.getuid() == 0:
                    for directory in (data, temporary, home, drafts, *extra):
                        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                        try:
                            os.fchown(descriptor, 65534, 65534)
                            os.fchmod(descriptor, 0o700)
                        finally:
                            os.close(descriptor)

        files = HostFileStore(workspace, outputs, quota_bytes=self.settings.workspace_quota_mb * 1024 * 1024,
                              mutation_lock=(self.settings.root, leases.session_name(tenant_id, f"user-{u_dir}" if has_user_scope else session_id)),
                              drafts=drafts)
        key = f'{tenant_id}/{session_id}'
        if self.settings.backend == 'docker':
            container_session = str(session_id) if execution_id is None else f'{session_id}-{execution_id}'
            config_id = self.settings.configuration_id + ('-user-data' if data is not None else '')
            executor = DockerExecutor(self.docker, container_name(str(tenant_id), container_session, self.settings.profile, config_id),
                                      workspace, outputs, skills, envs, data, home, drafts=drafts)
        elif self.settings.backend == 'bwrap':
            executor = BwrapExecutor(self.bwrap, workspace, outputs, skills, envs, data, home, drafts=drafts)
        elif self.settings.backend == 'local':
            from .settings import sandbox_local_allowed
            if not sandbox_local_allowed(self.settings):
                raise SandboxError('sandbox_local_not_allowed')
            executor = LocalExecutor(files.roots, self.settings.env_passthrough, skills, envs, data, home, drafts=drafts)
        else:
            executor = RemoteExecutor(self.settings, str(tenant_id), str(session_id),
                                      workspace_dirs=(t_dir, u_dir, s_dir), execution_id=execution_id)
        self._last_used[key] = time.monotonic()
        self._executors[key] = executor
        lock_scope = f'user-{u_dir}'
        # 共享卷上的 SSH/托管执行由接收端加锁，发送端重复持锁会与远端互等。
        data_lock = None if isinstance(executor, RemoteExecutor) or data is None else (
            self.settings.root, leases.session_name(tenant_id, lock_scope))
        executor = _TouchingExecutor(executor, lambda: self._last_used.__setitem__(key, time.monotonic()),
                                     self.settings if self.docker else None, data_lock, prepare=prepare_mounts)
        result = SandboxSession(files, executor, default_timeout=default_timeout,
                              max_timeout=self.settings.exec_timeout_max_seconds, output_limit=output_limit, skills_dir=skills,
                              envs_dir=envs, data_dir=data, home_dir=home, draft_base=drafts, layout=layout, execution_id=execution_id,
                              link_view=self.settings.backend in ("docker", "bwrap"))
        return result

    async def release(self, tenant_id: str, session_id: str) -> None:
        """Remove the session's container now (the workspace directory stays)."""
        key = f'{tenant_id}/{session_id}'
        executor = self._executors.pop(key, None)
        self._last_used.pop(key, None)
        if executor is not None:
            if self.docker is not None:
                async with leases.hold(self.settings.root, executor.name):
                    await executor.close()
            else:
                await executor.close()

    async def reap(self, *, now: float | None = None, only_names: set[str] | None = None) -> list[str]:
        """Remove idle containers and containers this process does not know. Returns the removed names."""
        if self.docker is None:
            return []
        now = time.monotonic() if now is None else now
        live = {self._executors[key].name for key, used in self._last_used.items()
                if now - used < self.settings.idle_seconds and key in self._executors and hasattr(self._executors[key], 'name')}
        removed = []
        for name in await self.docker.list_managed():
            if name not in live and (only_names is None or name in only_names):
                lock = leases.try_reap(self.settings.root, name, 0 if only_names else self.settings.idle_seconds)
                if lock is not None:
                    try:
                        await self.docker.remove(name)
                        removed.append(name)
                    finally:
                        lock.close()
        for key in [k for k, used in self._last_used.items() if now - used >= self.settings.idle_seconds]:
            self._last_used.pop(key, None)
            self._executors.pop(key, None)
        return removed
