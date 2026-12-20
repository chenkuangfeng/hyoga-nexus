"""Virtual path handling: models name `/workspace/...` and `/outputs/...`; file tools retain virtual paths; direct local commands use host paths.

`resolve` maps a virtual path onto a host root and refuses anything that leaves it: `..`, NUL bytes,
other roots, and symbolic links whose target lies outside the root (checked on the real path, so a link
created by a command inside the sandbox cannot be followed out). The final check is by real path and then
the file is opened; a link swapped in between the two steps is a known race that the container boundary
(not this check) must contain.
"""
from __future__ import annotations

import os
from pathlib import Path

from nexus_core.sandbox import SandboxError, VIRTUAL_ROOTS


_WINDOWS = os.name == 'nt'


def split(virtual: str) -> tuple[str, list[str]]:
    """Return (root, parts) for a virtual path, or raise `sandbox_path_invalid`."""
    if not isinstance(virtual, str) or not virtual or '\x00' in virtual or len(virtual) > 1024:
        raise SandboxError('sandbox_path_invalid')
    if not virtual.startswith('/'):
        raise SandboxError('sandbox_path_invalid', 'paths must be absolute, for example /workspace/notes.txt')
    parts = [part for part in virtual.split('/') if part not in ('', '.')]
    if '..' in parts or (_WINDOWS and any('\\' in part or ':' in part for part in parts)):
        raise SandboxError('sandbox_path_invalid')
    root = '/' + parts[0] if parts else ''
    if root not in VIRTUAL_ROOTS:
        raise SandboxError('sandbox_path_invalid', f'only {" and ".join(VIRTUAL_ROOTS)} are available')
    return root, parts[1:]


def managed(parts: tuple[str, ...] | list[str]) -> bool:
    """按首段拦截受管目录，同时覆盖不区分大小写的文件系统。"""
    from nexus_core.workspace import MANAGED_DIRECTORIES
    return bool(parts and parts[0].casefold().rstrip(" .") in MANAGED_DIRECTORIES)


def resolve(virtual: str, roots: dict[str, Path], *, must_exist: bool = False,
            deny_managed: bool = True) -> Path:
    """Host path for `virtual`, guaranteed to lie inside its root's real path.

    ``deny_managed`` is kept on for tool and command paths. The workspace browser passes
    ``False`` so it can list managed directories itself while still enforcing its own
    read-only rules on mutations.
    """
    root, parts = split(virtual)
    if root not in roots:
        raise SandboxError('sandbox_path_invalid', f'only {" and ".join(roots)} are available')
    base = roots[root].resolve()
    if base != roots[root].absolute() or (deny_managed and root == "/workspace" and managed(parts)):
        raise SandboxError("sandbox_path_invalid")
    target = base.joinpath(*parts)
    # Resolve through existing links; for a path that does not exist yet, check its nearest existing parent.
    probe = target
    while not os.path.lexists(probe) and probe != base:
        probe = probe.parent
    real = Path(os.path.realpath(probe))
    if real != base and base not in real.parents:
        raise SandboxError('sandbox_path_invalid')
    if os.path.lexists(target) and Path(os.path.realpath(target)) != base and base not in Path(os.path.realpath(target)).parents:
        raise SandboxError('sandbox_path_invalid')
    if root == "/workspace" and target.is_file() and target.stat().st_nlink > 1:
        raise SandboxError("sandbox_path_invalid")
    if deny_managed and root == "/workspace" and managed(real.relative_to(base).parts):
        raise SandboxError("sandbox_path_invalid")
    if must_exist and not os.path.lexists(target):
        raise SandboxError('sandbox_not_found')
    return target


def virtual_of(host: Path, roots: dict[str, Path]) -> str:
    """The virtual path of a host path under one of the roots (used to report results without host paths)."""
    for name, base in sorted(roots.items(), key=lambda item: -len(item[1].parts)):
        base = base.resolve()
        try:
            relative = host.resolve().relative_to(base)
        except ValueError:
            continue
        return name + ('/' + relative.as_posix() if relative.parts else '')
    raise SandboxError('sandbox_path_invalid')


def open_regular(host: Path, roots: dict[str, Path] | None = None) -> int:
    """Open a regular file through stable directory handles, refusing a replaced link or special file.

    Existing links within a virtual root retain their read semantics. The resolved target is re-anchored
    before opening. Callers own and must close the returned descriptor.
    """
    import stat
    from .transfer import directory
    target = Path(os.path.realpath(host)) if roots is not None else host.absolute()
    if roots is not None and not any(
        target != base.resolve() and base.resolve() in target.parents for base in roots.values()
    ):
        raise SandboxError('sandbox_path_invalid')
    if _WINDOWS:
        if target.is_symlink() or not target.is_file():
            raise SandboxError('sandbox_path_invalid')
        descriptor = os.open(target, os.O_RDONLY | getattr(os, 'O_BINARY', 0))
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise SandboxError('sandbox_path_invalid')
        return descriptor
    with directory(target.parent) as parent:
        descriptor = os.open(target.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise SandboxError('sandbox_path_invalid')
    return descriptor


def check_user_layout(owner: Path) -> None:
    """仅校验目标布局，旧目录不参与运行时路径解析。"""
    if owner.resolve() != owner:
        raise SandboxError("sandbox_workspace_invalid")
    for name in ("runtime", "workspace"):
        if (owner / name).is_symlink():
            raise SandboxError("sandbox_workspace_invalid")
