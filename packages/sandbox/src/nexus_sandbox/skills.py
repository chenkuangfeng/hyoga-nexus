"""按归属缓存技能版本，并为获授权的脚本建立短期只读执行视图。"""
from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path

from nexus_core.sandbox import SandboxError

#: Limits of one projected skill (the figures WeKnora uses when it stages a skill into a session).
MAX_FILES = 1000
MAX_BYTES = 32 * 1024 * 1024
_NAME = re.compile(r'^[\w-]{1,64}$')
_HASH = re.compile(r'^[0-9a-f]{12,64}$')


def directory_name(name: str, content_hash: str) -> str:
    """Name of a skill's projected directory; raises `sandbox_skill_invalid` for a name or hash that is not safe."""
    if not _NAME.match(name) or not _HASH.match(content_hash):
        raise SandboxError('sandbox_skill_invalid')
    return f'{name}@{content_hash[:12]}'


def _safe_relative(path: str) -> str:
    parts = path.split('/')
    if (not path or path.startswith('/') or '\\' in path or '\x00' in path or len(path) > 200
            or any(part in ('', '.', '..') for part in parts)):
        raise SandboxError('sandbox_skill_invalid')
    return path


def _rmtree_readonly(path: Path) -> None:
    """Remove a directory tree even when files inside were marked read-only (Windows chmod 0o444)."""
    def _on_error(func, target_path, _exc_info):
        try:
            os.chmod(target_path, 0o700)
            func(target_path)
        except OSError:
            pass

    if path.exists():
        shutil.rmtree(path, onerror=_on_error)


def project(skills_dir: Path, name: str, content_hash: str, files: dict[str, str | bytes]) -> Path:
    """Write the skill's files under `skills_dir` and return the directory; reuse it when it already exists.

    `files` maps a relative path (``SKILL.md``, ``scripts/run.py`` ...) to its content. Writing goes to a staging
    directory first and is renamed into place, so a reader never sees a half-written skill and two sessions racing
    to project the same skill both end with a complete copy.
    """
    target = skills_dir / directory_name(name, content_hash)
    if len(files) > MAX_FILES:
        raise SandboxError('sandbox_skill_too_large')
    prepared: list[tuple[str, bytes]] = []
    total = 0
    for path, content in files.items():
        data = content.encode('utf-8') if isinstance(content, str) else content
        total += len(data)
        if total > MAX_BYTES:
            raise SandboxError('sandbox_skill_too_large')
        prepared.append((_safe_relative(path), data))
    if skills_dir.resolve() != skills_dir.absolute():
        raise SandboxError("sandbox_skill_invalid")
    if target.is_symlink() or target.exists():
        verify_projection(target, dict(prepared))
        return target
    skills_dir.mkdir(parents=True, exist_ok=True)
    staging = skills_dir / f'.tmp-{uuid.uuid4().hex}'
    try:
        for path, data in prepared:
            destination = staging.joinpath(*path.split('/'))
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            destination.chmod(0o444)
        staging.mkdir(parents=True, exist_ok=True)
        for directory in [staging, *[p for p in staging.rglob('*') if p.is_dir()]]:
            directory.chmod(0o755)
        try:
            os.rename(staging, target)
        except OSError:
            if not target.is_dir():
                raise SandboxError('sandbox_skill_projection_failed') from None
            verify_projection(target, dict(prepared))
    finally:
        _rmtree_readonly(staging)
    return target


_DRAFT_ROOT_FILES = frozenset({'SKILL.md', 'requirements.txt', 'package.json', 'package-lock.json'})


def sync_draft(skills_dir: Path, name: str, files: dict[str, str] | None) -> None:
    """Mirror one database-owned private draft beneath the user's persistent skills workspace.

    The database remains authoritative. Each file is replaced atomically, paths use the same strict allowlist as
    private skill drafts, and stale files are removed only from this draft directory.
    """
    from nexus_skills.loader import parse_skill
    if not _NAME.fullmatch(name):
        raise SandboxError('sandbox_skill_invalid')
    base = skills_dir
    if base.resolve() != base.absolute():
        raise SandboxError('sandbox_skill_invalid')
    target = base / name
    if target.is_symlink():
        raise SandboxError('sandbox_skill_invalid')
    if files is None:
        shutil.rmtree(target, ignore_errors=True)
        try:
            if base.is_dir() and not base.is_symlink() and not any(base.iterdir()):
                base.rmdir()
        except OSError:
            pass
        return
    if 'SKILL.md' not in files or len(files) > MAX_FILES:
        raise SandboxError('sandbox_skill_invalid')
    if parse_skill(files['SKILL.md']).name != name:
        raise SandboxError('sandbox_skill_invalid')
    prepared: dict[str, bytes] = {}
    total = 0
    for path, content in files.items():
        clean = _safe_relative(path)
        if clean not in _DRAFT_ROOT_FILES and not clean.startswith(('references/', 'refs/', 'scripts/', 'assets/', 'templates/')):
            raise SandboxError('sandbox_skill_invalid')
        data = content.encode('utf-8')
        total += len(data)
        if total > MAX_BYTES:
            raise SandboxError('sandbox_skill_too_large')
        prepared[clean] = data
    target.mkdir(parents=True, exist_ok=True)
    existing = {path.relative_to(target).as_posix() for path in target.rglob('*') if path.is_file() and not path.is_symlink()}
    for stale in existing - prepared.keys():
        (target / stale).unlink(missing_ok=True)
    for path, data in prepared.items():
        destination = target.joinpath(*path.split('/'))
        if destination.resolve() != destination.absolute():
            raise SandboxError('sandbox_skill_invalid')
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name('.draft-' + uuid.uuid4().hex)
        try:
            temporary.write_bytes(data)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)


_DRAFT_IGNORED_DIRS = frozenset({'__pycache__'})
_DRAFT_IGNORED_SUFFIXES = ('.pyc', '.pyo')


def read_draft(skills_dir: Path, name: str) -> dict[str, str] | None:
    """Read a skill draft directly edited under ``skills_dir / name``.

    Returns ``None`` when no draft directory (or no non-cache files) exists on disk. Ignores symlinks,
    hidden files/directories, ``__pycache__`` and ``*.pyc``/``*.pyo`` artifacts produced while testing
    scripts, and enforces the same strict allowlist and size bounds as ``sync_draft``.
    """
    if not _NAME.fullmatch(name):
        raise SandboxError('sandbox_skill_invalid')
    base = skills_dir
    if base.resolve() != base.absolute() or not base.is_dir():
        return None
    target = base / name
    if target.is_symlink():
        raise SandboxError('sandbox_skill_invalid')
    if not target.exists():
        return None
    if not target.is_dir():
        raise SandboxError('sandbox_skill_invalid')
    files: dict[str, str] = {}
    total = 0
    for root, dirs, names in os.walk(target, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in _DRAFT_IGNORED_DIRS)
        root_path = Path(root)
        for fname in sorted(names):
            if fname.startswith('.') or fname.endswith(_DRAFT_IGNORED_SUFFIXES):
                continue
            full = root_path / fname
            if full.is_symlink() or not full.is_file():
                continue
            rel = _safe_relative(full.relative_to(target).as_posix())
            if rel not in _DRAFT_ROOT_FILES and not rel.startswith(('references/', 'refs/', 'scripts/', 'assets/', 'templates/')):
                raise SandboxError(
                    'skill_draft_path_not_allowed',
                    f'{rel} must be SKILL.md, requirements.txt, package.json, package-lock.json, or under references/, refs/, scripts/, assets/ or templates/',
                )
            if len(files) >= MAX_FILES:
                raise SandboxError('sandbox_skill_too_large')
            raw = full.read_bytes()
            total += len(raw)
            if total > MAX_BYTES:
                raise SandboxError('sandbox_skill_too_large')
            try:
                files[rel] = raw.decode('utf-8')
            except UnicodeDecodeError:
                raise SandboxError('sandbox_skill_invalid', f'{rel} must be UTF-8 text') from None
    if not files:
        return None
    if 'SKILL.md' not in files:
        raise SandboxError('skill_md_missing', f'SKILL.md is required under /workspace/skill-drafts/{name}')
    return files


class SkillWorkspace:
    """Lightweight host directory handle for user versions and user-level skill drafts.

    Independent of any command execution backend (local, docker, bwrap, ssh, managed) and of the
    general terminal/file tool group switch. Instantiating it never creates directories on disk.
    """

    def __init__(self, skills_dir: Path, draft_base: Path | None = None):
        self.draft_base = draft_base
        self.skills_dir = skills_dir

    @property
    def drafts_dir(self) -> Path:
        if self.draft_base is None:
            raise SandboxError("sandbox_skills_unavailable")
        return self.draft_base

    def sync_draft(self, name: str, files: dict[str, str] | None) -> None:
        sync_draft(self.drafts_dir, name, files)

    def read_draft(self, name: str) -> dict[str, str] | None:
        return read_draft(self.drafts_dir, name)

    def project(self, name: str, content_hash: str, files: dict[str, str | bytes]) -> Path:
        return project(self.skills_dir, name, content_hash, files)


def skill_workspace_for(workspace_root: Path, *, tenant_dir: str, user_dir: str,
                        session_dir: str | None = None, include_drafts: bool = True) -> SkillWorkspace:
    """用户技能版本缓存与工作区草稿目录（``workspace/skill-drafts/``）；``session_dir`` 仅作兼容保留。"""
    from nexus_core.workspace import WorkspaceLayout
    try:
        layout = WorkspaceLayout(workspace_root.resolve(), tenant_dir, user_dir)
        from .paths import check_user_layout
        check_user_layout(layout.owner)
        layout.migrate_legacy()
        path = layout.skills('private')
        base = layout.drafts(session_dir) if include_drafts else None
    except ValueError:
        raise SandboxError('sandbox_session_invalid') from None
    if path.resolve() != path or (base and base.resolve() != base):
        raise SandboxError('sandbox_workspace_invalid')
    return SkillWorkspace(path, base)


def verify_projection(target: Path, expected: dict[str, bytes]) -> None:
    """缓存命中仍对照发布清单逐文件验证，短哈希碰撞、链接和额外文件一律拒绝。"""
    if target.is_symlink() or not target.is_dir():
        raise SandboxError('sandbox_skill_invalid')
    pending = set(expected)
    for path in target.rglob('*'):
        if path.is_symlink():
            raise SandboxError('sandbox_skill_invalid')
        if path.is_dir():
            continue
        name = path.relative_to(target).as_posix()
        if (name not in pending or not path.is_file() or path.stat().st_size != len(expected[name])
                or path.read_bytes() != expected[name]):
            raise SandboxError('sandbox_skill_invalid')
        pending.remove(name)
    if pending:
        raise SandboxError('sandbox_skill_invalid')


def publish_view(layout, view: Path, scope: str, name: str, digest: str,
                 files: dict[str, str | bytes], *, link: bool) -> None:
    """锁定内容版本并原子建立本轮视图。仅只读挂载后端使用硬链接，其他后端隔离临时副本。"""
    from . import leases
    cache = layout.skills(scope)
    key = directory_name(name, digest)
    with leases.mutation(layout.root, leases.session_name(str(cache), key)):
        # 短前缀相同的两个版本即使文件恰巧相同，也不能复用。
        marker = cache / f".{key}.digest"
        if marker.resolve() != marker or (marker.exists() and marker.read_text() != digest):
            raise SandboxError("sandbox_skill_invalid")
        source = project(cache, name, digest, files)
        if not marker.exists():
            temporary = cache / f".tmp-{uuid.uuid4().hex}"
            temporary.write_text(digest)
            temporary.replace(marker)
        if view == cache:
            return
        if view.resolve() != view:
            raise SandboxError('sandbox_skill_invalid')
        view.mkdir(parents=True, exist_ok=True)
        target = view / key
        if target.exists() or target.is_symlink() or not link:
            project(view, name, digest, files)
            return
        stage = view.parent / f'.tmp-{uuid.uuid4().hex}'
        try:
            try:
                shutil.copytree(source, stage, copy_function=os.link)
            except OSError:
                project(view, name, digest, files)
                return
            os.rename(stage, target)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
