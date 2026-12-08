"""Execute in the Worker's current Linux, Windows or container environment.

Local deliberately provides no OS isolation. Deployment permission controls its use;
file tools retain virtual paths, while commands and skill variables see real paths.
"""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from nexus_core.sandbox import ExecResult
from ..output import Sink, feed_stdin

WINDOWS = os.name == 'nt'
CHILD_PATH = os.environ.get('PATH', os.defpath)


def process_options() -> dict:
    """Start an independent command group using the current platform's process API."""
    return {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {'start_new_session': True}


async def kill_tree(process) -> None:
    """Terminate a command tree on timeout/cancellation and reap its leader."""
    if WINDOWS:
        killer = await asyncio.create_subprocess_exec(
            'taskkill', '/PID', str(process.pid), '/T', '/F',
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await killer.wait()
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await process.wait()


class LocalExecutor:
    """Direct host execution with explicit environment forwarding and bounded output.

    PATH and platform bootstrap variables are inherited to locate installed tools.
    Other variables are forwarded only when listed in the profile. This is environment
    hygiene, not a security boundary: processes have the Worker's OS permissions.
    """

    def __init__(self, roots: dict[str, Path], forward: tuple[str, ...] = (), skills: Path | None = None,
                 envs: Path | None = None, data: Path | None = None, home: Path | None = None,
                 drafts: Path | None = None):
        self.roots, self.skills, self.forward = roots, skills, forward
        self.skills_mount = str(skills.resolve()) if skills is not None else None
        self.envs_mount = str(envs.resolve()) if envs is not None else None
        self.data_mount = str(data.resolve()) if data is not None else None
        self.drafts_mount = str(drafts.resolve()) if drafts is not None else None
        self.home_dir = home.resolve() if home is not None else None
        self.outputs_path = str(roots['/outputs'].resolve())
        # POSIX jobs use setsid and kill; do not silently run that protocol in cmd.exe.
        self.supports_background = not WINDOWS

    def environment(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Build the command environment without implicitly forwarding service secrets."""
        home_path = str(self.home_dir) if self.home_dir is not None else str(self.roots['/workspace'].resolve())
        base = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': home_path,
                'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'PYTHONIOENCODING': 'utf-8',
                'NEXUS_WORKSPACE_DIR': str(self.roots['/workspace'].resolve()),
                'NEXUS_OUTPUT_DIR': self.outputs_path}
        if WINDOWS:
            base.update({key: os.environ[key] for key in ('SystemRoot', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP')
                         if key in os.environ})
        if self.drafts_mount:
            base['NEXUS_SKILL_DRAFTS_DIR'] = self.drafts_mount
        if self.data_mount:
            base.update(NEXUS_DATA_DIR=self.data_mount, TMPDIR=str(Path(self.data_mount) / 'tmp'))
        base.update({key: os.environ[key] for key in self.forward if key in os.environ})
        base.update(extra or {})
        return base

    async def run(self, command: str, *, cwd: str, timeout_seconds: float, output_limit: int,
                  env: dict[str, str] | None = None, stdin: str | None = None) -> ExecResult:
        argv = [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/s', '/c', command] if WINDOWS else ['/bin/sh', '-c', command]
        return await self.run_argv(argv, cwd=cwd, timeout_seconds=timeout_seconds,
                                   output_limit=output_limit, env=env, stdin=stdin)

    async def run_script(self, interpreter: str, script: str, args: list[str], *, env_base: str | None = None,
                         **kwargs) -> ExecResult:
        """Execute skill arguments directly, preserving quotes and shell metacharacters.

        Local Python defaults to the Worker interpreter. A built dependency environment
        supplies its own interpreter, using Scripts/python.exe on Windows and bin/python
        on POSIX. Node and shell interpreters must be installed on the execution node.
        """
        if env_base:
            env = kwargs.setdefault('env', {})
            binaries = str(Path(env_base) / 'venv' / ('Scripts' if WINDOWS else 'bin'))
            env['PATH'] = os.pathsep.join([binaries, str(Path(env_base) / 'node/node_modules/.bin'),
                                           os.environ.get('PATH', os.defpath)])
        if interpreter == 'python3':
            interpreter = str(Path(env_base) / 'venv' / ('Scripts/python.exe' if WINDOWS else 'bin/python')) if env_base else sys.executable
        return await self.run_argv([interpreter, script, *args], **kwargs)

    async def run_argv(self, argv: list[str], *, cwd: str, timeout_seconds: float, output_limit: int,
                       env: dict[str, str] | None = None, stdin: str | None = None) -> ExecResult:
        """Run trusted argv without a shell, with timeout and cancellation cleanup."""
        from ... import paths
        cwd_root, _ = paths.split(cwd)
        if cwd_root == '/drafts':
            if '/drafts' in self.roots:
                self.roots['/drafts'].mkdir(parents=True, exist_ok=True)
        else:
            for root_name, root in self.roots.items():
                if root_name != '/drafts':
                    root.mkdir(parents=True, exist_ok=True)
        if self.home_dir is not None:
            self.home_dir.mkdir(parents=True, exist_ok=True)
        directory = paths.resolve(cwd, self.roots, must_exist=True)
        started = time.monotonic()
        try:
            process = await asyncio.create_subprocess_exec(
                *argv, cwd=str(directory), env=self.environment(env),
                stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **process_options())
        except FileNotFoundError:
            return ExecResult(127, False, '', 'interpreter or shell not found', False, False,
                              int((time.monotonic() - started) * 1000))
        out, err = Sink(output_limit), Sink(output_limit)
        timed_out = False
        capture = asyncio.gather(out.drain(process.stdout), err.drain(process.stderr), process.wait(), feed_stdin(process, stdin))
        try:
            await asyncio.wait_for(asyncio.shield(capture), timeout_seconds)
        except asyncio.TimeoutError:
            timed_out = True
            await kill_tree(process)
            await capture
        except BaseException:
            await kill_tree(process)
            await capture
            raise
        return ExecResult(None if timed_out else process.returncode, timed_out, out.text(), err.text(),
                          out.truncated, err.truncated, int((time.monotonic() - started) * 1000))

    async def close(self) -> None:
        """Local foreground execution has no persistent container to close."""
