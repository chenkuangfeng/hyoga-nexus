"""Projection of skills into a session's sandbox (openspec 2026-11-07-skill-evolution, S2).

A skill is stored in the database; to run one of its scripts, its files are written to the session's ``skills``
directory under a content-addressed name, ``<skill>@<first 12 hex of the content hash>``. The directory is mounted
read-only into the sandbox (``/skills`` for docker and bwrap; the host path for the ``local`` profile, whose commands
see host paths), so isolated commands can read the skill but not change it (local retains Worker permissions), and a changed skill never overwrites the
copy a running script is using. Only skills the Run may use are projected, one at a time and on first use; other
sessions, other spaces and unbound skills are never in the directory. The host never executes anything it wrote.
"""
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
    if target.is_dir():
        return target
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
            if not target.is_dir():  # not a lost race: the rename really failed
                raise SandboxError('sandbox_skill_projection_failed') from None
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
    base = skills_dir / 'drafts'
    base.mkdir(parents=True, exist_ok=True)
    target = base / name
    if target.is_symlink():
        raise SandboxError('sandbox_skill_invalid')
    if files is None:
        shutil.rmtree(target, ignore_errors=True)
        return
    if 'SKILL.md' not in files or len(files) > MAX_FILES:
        raise SandboxError('sandbox_skill_invalid')
    if parse_skill(files['SKILL.md']).name != name:
        raise SandboxError('sandbox_skill_invalid')
    prepared: dict[str, bytes] = {}
    total = 0
    for path, content in files.items():
        clean = _safe_relative(path)
        if clean not in _DRAFT_ROOT_FILES and not clean.startswith(('refs/', 'scripts/', 'assets/', 'templates/')):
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
    """Read a skill draft directly edited under ``skills_dir / 'drafts' / name``.

    Returns ``None`` when no draft directory (or no non-cache files) exists on disk. Ignores symlinks,
    hidden files/directories, ``__pycache__`` and ``*.pyc``/``*.pyo`` artifacts produced while testing
    scripts, and enforces the same strict allowlist and size bounds as ``sync_draft``.
    """
    if not _NAME.fullmatch(name):
        raise SandboxError('sandbox_skill_invalid')
    base = skills_dir / 'drafts'
    if base.is_symlink() or not base.is_dir():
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
            if rel not in _DRAFT_ROOT_FILES and not rel.startswith(('refs/', 'scripts/', 'assets/', 'templates/')):
                raise SandboxError(
                    'skill_draft_path_not_allowed',
                    f'{rel} must be SKILL.md, requirements.txt, package.json, package-lock.json, or under refs/, scripts/, assets/ or templates/',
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
        raise SandboxError('skill_md_missing', f'SKILL.md is required under /drafts/{name}')
    return files


def _valid_workspace_segment(value: str) -> bool:
    if not isinstance(value, str) or not value or len(value) > 120:
        return False
    if value in ('.', '..') or value.startswith('.'):
        return False
    if any(ch in value for ch in ('/', '\\', '\x00')) or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    return True


class SkillWorkspace:
    """Lightweight host directory handle for one (tenant, agent, user)'s skills & drafts tree.

    Independent of any command execution backend (local, docker, bwrap, ssh, managed) and of the
    general terminal/file tool group switch. Instantiating it never creates directories on disk.
    """

    def __init__(self, skills_dir: Path):
        self.skills_dir = skills_dir

    @property
    def drafts_dir(self) -> Path:
        return self.skills_dir / 'drafts'

    def sync_draft(self, name: str, files: dict[str, str] | None) -> None:
        sync_draft(self.skills_dir, name, files)

    def read_draft(self, name: str) -> dict[str, str] | None:
        return read_draft(self.skills_dir, name)

    def project(self, name: str, content_hash: str, files: dict[str, str | bytes]) -> Path:
        return project(self.skills_dir, name, content_hash, files)


def skill_workspace_for(workspace_root: Path, *, tenant_dir: str, agent_dir: str, user_dir: str) -> SkillWorkspace:
    """Build a :class:`SkillWorkspace` under ``<workspace_root>/tenants/<t>/agents/<a>/users/<u>/skills``."""
    for segment in (tenant_dir, agent_dir, user_dir):
        if not _valid_workspace_segment(segment):
            raise SandboxError('sandbox_session_invalid')
    return SkillWorkspace(workspace_root.resolve() / 'tenants' / tenant_dir / 'agents' / agent_dir / 'users' / user_dir / 'skills')
