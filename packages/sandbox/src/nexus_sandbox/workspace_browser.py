"""Read and maintain one user's shared workspace without exposing host paths.

The browser reuses the sandbox path resolver (including its real-path and link checks) but
keeps ``deny_managed`` off so the platform can show ``sessions/``, ``home/`` and ``skills/``
in the workspace sidebar. Mutations apply the separate browser read-only rules instead:
those three subtrees and project instruction files stay read-only, and symbolic links are
never edited or removed through this interface.
"""
from __future__ import annotations

import contextlib
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from nexus_core.sandbox import SandboxError
from nexus_core.workspace import browser_readonly_path, protected_instruction_file

from . import paths
from .files import MAX_READ_BYTES, MAX_WRITE_BYTES, atomic_replace

#: One directory response never returns more entries than this.
MAX_LIST_ENTRIES = 1000


@dataclass(frozen=True)
class BrowserEntry:
    """One directory entry, with its workspace-relative path and write capability."""

    name: str
    path: str
    kind: str  # dir | file | symlink
    directory: bool
    size: int
    modified_at: datetime | None
    revision: str
    readonly: bool
    readonly_reason: str | None


@dataclass(frozen=True)
class BrowserListing:
    path: str
    parent: str | None
    readonly: bool
    readonly_reason: str | None
    truncated: bool
    entries: tuple[BrowserEntry, ...]


@dataclass(frozen=True)
class BrowserFile:
    path: str
    content: str
    start_line: int
    total_lines: int
    next_line: int | None
    size: int
    revision: str
    readonly: bool
    readonly_reason: str | None
    binary: bool


def _parts(path: str) -> tuple[str, ...]:
    if (not isinstance(path, str) or len(path) > 1024 or '\x00' in path or not path.startswith('/')):
        raise SandboxError('workspace_path_invalid')
    parts = tuple(part for part in path.split('/') if part not in ('', '.'))
    if '..' in parts or (os.name == 'nt' and any('\\' in part or ':' in part for part in parts)):
        raise SandboxError('workspace_path_invalid')
    return parts


def _virtual(parts: tuple[str, ...]) -> str:
    return '/' + '/'.join(parts) if parts else '/'


def _parent(parts: tuple[str, ...]) -> str | None:
    return _virtual(parts[:-1]) if parts else None


class WorkspaceBrowser:
    """File operations under one user's ``workspace/`` root.

    ``mutation_lock`` is ``(workspace_root, lease_name)``. Workers hold the same lease while
    a Run writes files, so a save through the sidebar cannot race a running agent.
    """

    def __init__(self, root: Path, *, quota_bytes: int,
                 mutation_lock: tuple[Path, str] | None = None) -> None:
        self.root = root
        self.quota_bytes = quota_bytes
        self.mutation_lock = mutation_lock

    # ------------------------------------------------------------------ safety

    def _host(self, parts: tuple[str, ...], *, must_exist: bool = False) -> Path:
        virtual = '/workspace' + ('' if not parts else '/' + '/'.join(parts))
        return paths.resolve(virtual, {'/workspace': self.root}, must_exist=must_exist, deny_managed=False)

    def _readonly_reason(self, parts: tuple[str, ...], host: Path) -> str | None:
        if browser_readonly_path(parts):
            return 'managed'
        if parts and protected_instruction_file(parts[-1]):
            return 'protected'
        if host.is_symlink():
            return 'symlink'
        return None

    @staticmethod
    def _revision(host: Path) -> str:
        info = host.stat()
        return f'{info.st_mtime_ns}:{info.st_size}'

    def _used_bytes(self) -> int:
        total = 0
        for directory, _, names in os.walk(self.root, followlinks=False):
            for name in names:
                try:
                    total += os.lstat(os.path.join(directory, name)).st_size
                except OSError:
                    pass
        return total

    def _bytes(self, host: Path) -> bytes:
        with os.fdopen(paths.open_regular(host, {'/workspace': self.root}), 'rb') as stream:
            return stream.read(MAX_READ_BYTES + 1)

    @contextlib.contextmanager
    def _mutating(self):
        from .leases import mutation
        lock = mutation(*self.mutation_lock) if self.mutation_lock else contextlib.nullcontext()
        with lock:
            yield

    # ------------------------------------------------------------------ port

    def list(self, path: str = '/', *, limit: int = MAX_LIST_ENTRIES) -> BrowserListing:
        """Entries of one directory. A missing root lists as empty; a missing child is not found."""
        parts = _parts(path)
        host = self._host(parts, must_exist=bool(parts))
        reason = self._readonly_reason(parts, host)
        if not host.exists():
            return BrowserListing(path=_virtual(parts), parent=_parent(parts), readonly=reason is not None,
                                  readonly_reason=reason, truncated=False, entries=())
        if not host.is_dir():
            raise SandboxError('workspace_not_a_directory')
        try:
            children = sorted(host.iterdir(), key=lambda item: (not item.is_dir(), item.name.casefold(), item.name))
        except OSError as error:
            raise SandboxError('workspace_not_found') from error
        rows: list[BrowserEntry] = []
        for child in children[:limit]:
            try:
                info = child.lstat()
            except OSError:
                continue
            child_parts = (*parts, child.name)
            child_reason = self._readonly_reason(child_parts, child)
            kind = 'symlink' if child.is_symlink() else 'dir' if stat.S_ISDIR(info.st_mode) else 'file'
            rows.append(BrowserEntry(
                name=child.name,
                path=_virtual(child_parts),
                kind=kind,
                directory=child.is_dir(),
                size=0 if kind == 'dir' else info.st_size,
                modified_at=datetime.fromtimestamp(info.st_mtime, timezone.utc),
                revision='' if kind == 'dir' else f'{info.st_mtime_ns}:{info.st_size}',
                readonly=child_reason is not None,
                readonly_reason=child_reason,
            ))
        return BrowserListing(path=_virtual(parts), parent=_parent(parts), readonly=reason is not None,
                              readonly_reason=reason, truncated=len(children) > limit, entries=tuple(rows))

    def read(self, path: str, *, start_line: int = 1, max_lines: int = 2000) -> BrowserFile:
        """Read a text window. Binary files come back with ``binary=True`` and no content."""
        parts = _parts(path)
        host = self._host(parts, must_exist=True)
        reason = self._readonly_reason(parts, host)
        if host.is_dir():
            raise SandboxError('workspace_is_a_directory')
        size = host.stat().st_size
        if size > MAX_READ_BYTES:
            raise SandboxError('workspace_file_too_large')
        data = self._bytes(host)
        first = max(1, start_line)
        if b'\x00' in data[:8192]:
            return BrowserFile(path=_virtual(parts), content='', start_line=first, total_lines=0, next_line=None,
                               size=size, revision=self._revision(host), readonly=reason is not None,
                               readonly_reason=reason, binary=True)
        lines = data.decode('utf-8', 'replace').splitlines()
        chosen = lines[first - 1:first - 1 + max(0, max_lines)]
        following = first + len(chosen) if first - 1 + len(chosen) < len(lines) else None
        return BrowserFile(path=_virtual(parts), content='\n'.join(chosen), start_line=first, total_lines=len(lines),
                           next_line=following, size=size, revision=self._revision(host),
                           readonly=reason is not None, readonly_reason=reason, binary=False)

    def save(self, path: str, content: str, *, revision: str | None) -> str:
        """Atomically replace a text file; ``revision`` must match what the caller read."""
        parts = _parts(path)
        if not parts:
            raise SandboxError('workspace_path_invalid')
        host = self._host(parts)
        reason = self._readonly_reason(parts, host)
        if reason is not None:
            raise SandboxError('workspace_readonly', reason)
        payload = content.encode('utf-8')
        if len(payload) > MAX_WRITE_BYTES:
            raise SandboxError('workspace_write_too_large')
        if host.is_dir():
            raise SandboxError('workspace_is_a_directory')
        exists = host.is_file()
        if exists:
            if revision is None:
                raise SandboxError('workspace_revision_required')
            if revision != self._revision(host):
                raise SandboxError('workspace_file_conflict')
        elif revision:
            raise SandboxError('workspace_file_conflict')
        previous = host.stat().st_size if exists else 0
        if self._used_bytes() - previous + len(payload) > self.quota_bytes:
            raise SandboxError('workspace_quota_exceeded')
        with self._mutating():
            if exists and revision is not None and revision != self._revision(host):
                raise SandboxError('workspace_file_conflict')
            host.parent.mkdir(parents=True, exist_ok=True)
            atomic_replace(host, payload)
        return self._revision(host)

    def delete(self, path: str) -> None:
        """Delete one regular file. Directories and read-only paths are refused."""
        parts = _parts(path)
        if not parts:
            raise SandboxError('workspace_path_invalid')
        host = self._host(parts, must_exist=True)
        reason = self._readonly_reason(parts, host)
        if reason is not None:
            raise SandboxError('workspace_readonly', reason)
        if host.is_dir():
            raise SandboxError('workspace_is_a_directory')
        with self._mutating():
            try:
                host.unlink()
            except FileNotFoundError:
                raise SandboxError('workspace_not_found') from None
            except (IsADirectoryError, PermissionError):
                raise SandboxError('workspace_is_a_directory') from None

    def download_path(self, path: str) -> tuple[Path, str]:
        """The regular file behind ``path`` for a download response, plus its display name."""
        parts = _parts(path)
        host = self._host(parts, must_exist=True)
        if host.is_dir():
            raise SandboxError('workspace_is_a_directory')
        # Resolve links before serving; paths.resolve already proved the target stays inside the root.
        return Path(os.path.realpath(host)), parts[-1]
