"""Leases: one workspace (and, for docker, one container; for bwrap, one jail per command) per (tenant, session).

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

_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')


def _valid_segment(value: str) -> bool:
    """Validate one path segment (supports readable Unicode names while blocking traversal and control chars)."""
    if not isinstance(value, str) or not value or len(value) > 120:
        return False
    if value in ('.', '..') or value.startswith('.'):
        return False
    if any(ch in value for ch in ('/', '\\', '\x00')) or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    return True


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
            self._prepare()
        try:
            if self._data_lock is not None:
                async with leases.hold(*self._data_lock):
                    if self._settings is not None:
                        async with leases.hold(self._settings.root, self._inner.name):
                            from .disk_quota import ensure
                            import asyncio
                            await asyncio.to_thread(ensure, self._settings, self._inner.workspace.parent)
                            return await self._inner.run(*args, **kwargs)
                    return await self._inner.run(*args, **kwargs)
            if self._settings is not None:
                async with leases.hold(self._settings.root, self._inner.name):
                    from .disk_quota import ensure
                    import asyncio
                    await asyncio.to_thread(ensure, self._settings, self._inner.workspace.parent)
                    return await self._inner.run(*args, **kwargs)
            return await self._inner.run(*args, **kwargs)
        finally:
            self._touch()

    async def run_script(self, *args, **kwargs):
        """Apply the same user-data serialization to direct local skill execution."""
        self._touch()
        if self._prepare is not None:
            self._prepare()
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

    def _directories(self, tenant_dir: str, agent_dir: str, user_dir: str, session_dir: str) -> tuple[Path, Path, Path]:
        for segment in (tenant_dir, agent_dir, user_dir, session_dir):
            if not _valid_segment(segment):
                raise SandboxError('sandbox_session_invalid')
        user_root = self.settings.root.resolve() / 'tenants' / tenant_dir / 'agents' / agent_dir / 'users' / user_dir
        base = user_root / 'sessions' / session_dir
        return user_root, base / 'workspace', base / 'outputs'

    def session(self, tenant_id: str, session_id: str, *, user_id: str | None = None,
                agent_id: str | None = None, tenant_dir: str | None = None, agent_dir: str | None = None,
                user_dir: str | None = None, session_dir: str | None = None,
                default_timeout: float = 30, output_limit: int = 20_000,
                execution_id: str | None = None) -> SandboxSession:
        """The session for this (tenant, agent, user, session); directories are materialized lazily on first use."""
        if not _ID.fullmatch(str(tenant_id)) or not _ID.fullmatch(str(session_id)):
            raise SandboxError('sandbox_session_invalid')
        if user_id is not None and not _ID.fullmatch(str(user_id)):
            raise SandboxError('sandbox_session_invalid')
        if agent_id is not None and not _ID.fullmatch(str(agent_id)):
            raise SandboxError('sandbox_session_invalid')
        t_dir = tenant_dir or str(tenant_id)
        a_dir = agent_dir or (str(agent_id) if agent_id is not None else 'default')
        u_dir = user_dir or (str(user_id) if user_id is not None else 'default')
        s_dir = session_dir or str(session_id)
        user_root, workspace, outputs = self._directories(t_dir, a_dir, u_dir, s_dir)
        skills = user_root / 'skills'
        drafts = skills / 'drafts'
        home = user_root / 'home'
        has_user_scope = user_id is not None or user_dir is not None
        data = user_root / 'data' if has_user_scope else None
        envs = self.settings.envs_root

        def prepare_mounts() -> None:
            mount_dirs = (skills, home, envs) if self.settings.backend == 'local' else (workspace, outputs, skills, home, envs, drafts)
            for directory in mount_dirs:
                directory.mkdir(parents=True, exist_ok=True)
            if data is not None:
                data.mkdir(parents=True, exist_ok=True)
                temporary = data / 'tmp'
                temporary.mkdir(exist_ok=True)
                # Never follow a workspace symlink while preparing/chowning a mount. These directories are
                # user writable at runtime, so a replaced mount root must fail closed before a new command.
                checked = [user_root, data, temporary, home]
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
                    for directory in (data, temporary, home, drafts):
                        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                        try:
                            os.fchown(descriptor, 65534, 65534)
                            os.fchmod(descriptor, 0o700)
                        finally:
                            os.close(descriptor)

        files = HostFileStore(workspace, outputs, quota_bytes=self.settings.workspace_quota_mb * 1024 * 1024,
                              mutation_lock=(self.settings.root, leases.session_name(tenant_id, session_id)),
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
            executor = RemoteExecutor(self.settings, str(tenant_id), str(session_id))
        self._last_used[key] = time.monotonic()
        self._executors[key] = executor
        lock_scope = f'agent-{agent_id or a_dir}-user-{user_id or u_dir}'
        data_lock = (self.settings.root, leases.session_name(tenant_id, lock_scope)) if data is not None else None
        executor = _TouchingExecutor(executor, lambda: self._last_used.__setitem__(key, time.monotonic()),
                                     self.settings if self.docker else None, data_lock, prepare=prepare_mounts)
        return SandboxSession(files, executor, default_timeout=default_timeout,
                              max_timeout=self.settings.exec_timeout_max_seconds, output_limit=output_limit, skills_dir=skills,
                              envs_dir=envs, data_dir=data, home_dir=home)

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
