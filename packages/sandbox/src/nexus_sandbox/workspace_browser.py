"""Read and maintain one user's shared workspace without exposing host paths.

The browser reuses the sandbox path resolver (including its real-path and link checks) on the
pure user ``workspace/`` root (runtime state lives in sibling ``runtime/``). Symbolic links and
any legacy unmigrated runtime directories remain read-only, while the authenticated workspace
owner can view, edit, organize, and delete their own files and empty directories.
"""
from __future__ import annotations

import contextlib
import errno
import os
import secrets
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from nexus_core.sandbox import SandboxError
from nexus_core.workspace import browser_readonly_path, hidden_workspace_entry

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


def _suffixed_name(name: str, tag: str) -> str:
    """Append `` (tag)`` before the last extension while keeping the UTF-8 filename within 255 bytes."""
    parsed = Path(name)
    stem, suffix = parsed.stem, parsed.suffix
    extra = f" ({tag}){suffix}"
    max_stem_bytes = 255 - len(extra.encode("utf-8"))
    if max_stem_bytes <= 0:
        raise SandboxError("workspace_path_invalid")
    raw = stem.encode("utf-8")
    if len(raw) > max_stem_bytes:
        stem = raw[:max_stem_bytes].decode("utf-8", "ignore")
    return f"{stem}{extra}"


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
        if any(self.root.joinpath(*parts[:i]).is_symlink() for i in range(1, len(parts) + 1)):
            return 'symlink'
        return None

    @staticmethod
    def _revision(host: Path) -> str:
        info = host.stat()
        return f'{info.st_mtime_ns}:{info.st_size}'

    def _used_bytes(self) -> int:
        if not self.root.exists():
            return 0
        total = 0
        for directory, dirs, names in os.walk(self.root, followlinks=False):
            at_root = Path(directory) == self.root
            dirs[:] = [d for d in dirs if not hidden_workspace_entry(d, at_root=at_root)]
            for name in names:
                if hidden_workspace_entry(name, at_root=at_root):
                    continue
                try:
                    info = os.lstat(os.path.join(directory, name))
                    if not stat.S_ISLNK(info.st_mode):
                        total += info.st_size
                except OSError:
                    pass
        return total

    def usage(self) -> dict[str, int]:
        """统计纯用户工作空间文件实际占用，不包含运行态缓存目录。"""
        self._host(())
        return {"used": self._used_bytes(), "quota": self.quota_bytes}

    def business_path(self, path: str, *, existing: bool = True) -> Path:
        """只允许规范业务路径，拒绝穿越链接、内部噪音目录和保留受管目录名。"""
        parts = _parts(path)
        if not parts or _virtual(parts) != path or any(
            len(part.encode()) > 255 or any(ord(c) < 32 for c in part) for part in parts
        ):
            raise SandboxError("workspace_path_invalid")
        if any(hidden_workspace_entry(part, at_root=(idx == 0)) for idx, part in enumerate(parts)):
            raise SandboxError("workspace_readonly" if paths.managed(parts) else "workspace_path_invalid")
        host = self._host(parts, must_exist=existing)
        if self._readonly_reason(parts, host) or paths.managed(parts):
            raise SandboxError("workspace_readonly")
        if existing and not host.is_file():
            raise SandboxError("workspace_path_invalid")
        return host

    def inspect(self, path: str, revision: str = "") -> BrowserEntry:
        """读取业务文件元数据，引用修订不一致时报错。"""
        host = self.business_path(path)
        info = host.stat()
        current = f"{info.st_mtime_ns}:{info.st_size}"
        if revision and current != revision:
            raise SandboxError("workspace_file_conflict")
        return BrowserEntry(host.name, path, "file", False, info.st_size,
                            datetime.fromtimestamp(info.st_mtime, timezone.utc), current, False, None)

    def search(self, name: str, offset: int, limit: int) -> list[BrowserEntry]:
        """按业务文件名搜索，跳过内部隐藏噪音目录、链接和并发失效的文件。"""
        self._host(())
        if not self.root.exists():
            return []
        rows = []
        needle = name.casefold()
        for parent, dirs, files in os.walk(self.root):
            base = Path(parent)
            at_root = base == self.root
            dirs[:] = sorted(d for d in dirs if not (base / d).is_symlink()
                             and not hidden_workspace_entry(d, at_root=at_root))
            for filename in sorted(files):
                if hidden_workspace_entry(filename, at_root=at_root) or needle not in filename.casefold():
                    continue
                try:
                    item = self.inspect("/" + (base / filename).relative_to(self.root).as_posix())
                except (OSError, SandboxError):
                    continue
                if offset:
                    offset -= 1
                else:
                    rows.append(item)
                    if len(rows) == limit:
                        return rows
        return rows

    def _pick_unique_target(self, path: str, initial_target: Path) -> tuple[str, Path]:
        """Resolve the first unoccupied virtual/host path under the caller's held mutation lease."""
        if not os.path.lexists(initial_target):
            return path, initial_target
        parts = _parts(path)
        parent_parts, base_name = parts[:-1], parts[-1]
        for index in range(1, 201):
            candidate_path = _virtual((*parent_parts, _suffixed_name(base_name, str(index))))
            candidate_target = self.business_path(candidate_path, existing=False)
            if not os.path.lexists(candidate_target):
                return candidate_path, candidate_target
        for _ in range(16):
            candidate_path = _virtual((*parent_parts, _suffixed_name(base_name, secrets.token_hex(4))))
            candidate_target = self.business_path(candidate_path, existing=False)
            if not os.path.lexists(candidate_target):
                return candidate_path, candidate_target
        raise SandboxError("workspace_file_conflict")

    def create(self, path: str, *, data: bytes = b"", directory: bool = False,
               source: str = "", revision: str = "", move: bool = False,
               auto_rename: bool = False) -> str:
        """在用户租约中以不覆盖方式创建目录、发布字节或整理普通文件。"""
        return self.create_with_path(
            path, data=data, directory=directory, source=source, revision=revision,
            move=move, auto_rename=auto_rename,
        )[1]

    def create_with_path(self, path: str, *, data: bytes = b"", directory: bool = False,
                         source: str = "", revision: str = "", move: bool = False,
                         auto_rename: bool = False) -> tuple[str, str]:
        """在用户租约中创建目录或发布文件，返回最终虚拟路径与修订号；auto_rename=True 时自动递增去重。"""
        import tempfile
        from .transfer import MAX_FILE_BYTES
        with self._mutating():
            target = self.business_path(path, existing=False)
            final_path = path
            if not auto_rename and os.path.lexists(target):
                raise SandboxError("workspace_file_conflict")
            origin = None
            if source:
                entry = self.inspect(source, revision)
                if not revision:
                    raise SandboxError("workspace_revision_required")
                origin = self.business_path(source)
                if not move:
                    if entry.size > MAX_FILE_BYTES:
                        raise SandboxError("workspace_write_too_large")
                    with os.fdopen(paths.open_regular(origin), "rb") as stream:
                        data = stream.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                raise SandboxError("workspace_write_too_large")
            if data and self._used_bytes() + len(data) > self.quota_bytes:
                raise SandboxError("workspace_quota_exceeded")
            if auto_rename:
                final_path, target = self._pick_unique_target(path, target)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if directory:
                    target.mkdir()
                    return final_path, ""
                if move and origin:
                    # 同一文件系统内用排他链接发布，失败时保留源文件。
                    os.link(origin, target, follow_symlinks=False)
                    try:
                        origin.unlink()
                    except OSError:
                        target.unlink()
                        raise
                else:
                    with tempfile.NamedTemporaryFile(dir=target.parent) as tmp:
                        tmp.write(data)
                        tmp.flush()
                        os.link(tmp.name, target)
            except FileExistsError as exc:
                raise SandboxError("workspace_file_conflict") from exc
            except OSError as exc:
                raise SandboxError("workspace_path_invalid") from exc
            return final_path, self._revision(target)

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
        if parts and hidden_workspace_entry(parts[0], at_root=True):
            raise SandboxError('workspace_not_found')
        host = self._host(parts, must_exist=bool(parts))
        reason = self._readonly_reason(parts, host)
        if not host.exists():
            return BrowserListing(path=_virtual(parts), parent=_parent(parts), readonly=reason is not None,
                                  readonly_reason=reason, truncated=False, entries=())
        if not host.is_dir():
            raise SandboxError('workspace_not_a_directory')
        try:
            at_root = not parts
            children = sorted(
                (item for item in host.iterdir() if not hidden_workspace_entry(item.name, at_root=at_root)),
                key=lambda item: (not item.is_dir(), item.name.casefold(), item.name),
            )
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
        if not parts or any(hidden_workspace_entry(part, at_root=(idx == 0)) for idx, part in enumerate(parts)):
            raise SandboxError('workspace_readonly' if paths.managed(parts) else 'workspace_path_invalid')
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
        """Delete one regular file or one empty directory. Non-empty directories and symlinks are refused."""
        parts = _parts(path)
        if not parts or any(hidden_workspace_entry(part, at_root=(idx == 0)) for idx, part in enumerate(parts)):
            raise SandboxError('workspace_readonly' if paths.managed(parts) else 'workspace_path_invalid')
        host = self._host(parts, must_exist=True)
        reason = self._readonly_reason(parts, host)
        if reason is not None:
            raise SandboxError('workspace_readonly', reason)
        with self._mutating():
            try:
                info = host.lstat()
            except FileNotFoundError:
                raise SandboxError('workspace_not_found') from None
            if stat.S_ISLNK(info.st_mode):
                raise SandboxError('workspace_readonly', 'symlink')
            if stat.S_ISDIR(info.st_mode):
                try:
                    host.rmdir()
                except FileNotFoundError:
                    raise SandboxError('workspace_not_found') from None
                except OSError as exc:
                    if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
                        raise SandboxError('workspace_directory_not_empty') from None
                    raise SandboxError('workspace_is_a_directory') from None
                return
            try:
                host.unlink()
            except FileNotFoundError:
                raise SandboxError('workspace_not_found') from None
            except (IsADirectoryError, PermissionError):
                raise SandboxError('workspace_is_a_directory') from None

    def download_path(self, path: str) -> tuple[Path, str]:
        """The regular file behind ``path`` for a download response, plus its display name."""
        parts = _parts(path)
        if parts and hidden_workspace_entry(parts[0], at_root=True):
            raise SandboxError('workspace_not_found')
        host = self._host(parts, must_exist=True)
        if host.is_dir():
            raise SandboxError('workspace_is_a_directory')
        # Resolve links before serving; paths.resolve already proved the target stays inside the root.
        return Path(os.path.realpath(host)), parts[-1]
