"""Private skills and their drafts (openspec 2026-11-07-skill-evolution, S4; 2026-12-08-workspace-agent-layout).

A private skill belongs to one user in one space. Only that user's Runs on enabled agents see it;
it is not a platform resource, so it cannot be bound to an agent or granted to anyone. It is created through a
*draft*: a mutable copy (SKILL.md plus text files) that the model edits with ``manage_skill`` and the user then saves.
Saving packs the draft into a zip and runs it through the same checks, scan and build pipeline as an upload; the new
version is live as soon as it is ready, and every earlier version stays and can be returned to.

Functions here run inside the caller's transaction (the Run store's unit of work, or the API wrappers at the bottom)
and take already-authorized ``(tenant_id, user_id)`` plus ``agent_id``. Guards follow Hermes' skill manager: an edit
needs the draft to have been viewed in the same Run (``viewed`` is that set), a ``patch`` must match exactly once,
attachments live only under a few directories, and counts and sizes are capped.
"""
from __future__ import annotations

import posixpath
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus_core.platform import SYSTEM_TENANT_ID, Principal, utc_now
from nexus_platform.authz.audit import audit
from nexus_platform.errors import Conflict, InvalidConfiguration, NotFound
from nexus_platform.models.provider_settings import context
from nexus_platform.persistence.models import (
    AgentRecord, SkillActivationRecord, SkillDraftRecord, SkillRecord, SkillVersionFileRecord, SkillVersionRecord,
)
from nexus_platform.skills import service
from nexus_skills.lint import lint
from nexus_skills.loader import parse_skill
from nexus_skills.loader.frontmatter import SkillFormatError
from nexus_skills.versions import MAX_FILE_CHARS, SkillFileError, check_files, normalize_path

DRAFT_LIMIT = 20
PRIVATE_LIMIT = 50
TOTAL_BYTES = 4 * 1024 * 1024
ATTACHMENT_DIRS = ('references/', 'refs/', 'scripts/', 'assets/', 'templates/')
MANIFEST_FILES = frozenset({'requirements.txt', 'package.json', 'package-lock.json'})
PRIVATE_SOURCE = 'private'


def _parse(skill_md: str):
    try:
        return parse_skill(skill_md)
    except (SkillFormatError, SkillFileError) as exc:
        raise InvalidConfiguration(str(exc)) from None


def _attachment(path: str) -> str:
    try:
        clean = normalize_path(path)
    except SkillFileError as exc:
        raise InvalidConfiguration(str(exc)) from None
    if posixpath.basename(clean).startswith('.'):
        raise InvalidConfiguration('skill_draft_path_not_allowed')
    if clean not in MANIFEST_FILES and not clean.startswith(ATTACHMENT_DIRS):
        raise InvalidConfiguration('skill_draft_path_not_allowed')
    return clean


def private_skill(db: Session, tenant_id: UUID, user_id: UUID, name: str, *, agent_id: UUID) -> SkillRecord | None:
    return db.scalar(select(SkillRecord).where(
        SkillRecord.tenant_id == tenant_id,
        SkillRecord.agent_id == agent_id,
        SkillRecord.owner_user_id == user_id,
        SkillRecord.name == name,
    ))


def resolve_private_skill(db: Session, tenant_id: UUID, user_id: UUID, name: str, *,
                          agent_id: UUID | None = None) -> SkillRecord:
    """Resolve one owned private skill; raises ``skill_agent_required`` if ambiguous across agents."""
    if agent_id is not None:
        skill = private_skill(db, tenant_id, user_id, name, agent_id=agent_id)
        if skill is None:
            raise NotFound('skill_not_found')
        return skill
    matches = list(db.scalars(select(SkillRecord).where(
        SkillRecord.tenant_id == tenant_id,
        SkillRecord.owner_user_id == user_id,
        SkillRecord.name == name,
    )))
    if not matches:
        raise NotFound('skill_not_found')
    if len(matches) > 1:
        raise InvalidConfiguration('skill_agent_required')
    return matches[0]


def _taken_elsewhere(db: Session, tenant_id: UUID, name: str) -> bool:
    """Whether the library or the builtin set already has a skill of this name."""
    return db.scalar(select(SkillRecord.id).where(
        SkillRecord.tenant_id.in_((tenant_id, SYSTEM_TENANT_ID)), SkillRecord.name == name,
        SkillRecord.owner_user_id.is_(None)).limit(1)) is not None


def draft_id(db: Session, name: str) -> str:
    """按当前事务已授权的会话派生稳定标识，管理端用显式 ID，空值保留历史草稿。"""
    from uuid import uuid5
    session_id = db.info.get("skill_draft_session")
    return str(uuid5(session_id, name)) if session_id else db.info.get("skill_draft_id", "")


def _draft(db: Session, tenant_id: UUID, user_id: UUID, name: str, *, agent_id: UUID) -> SkillDraftRecord:
    row = db.get(SkillDraftRecord, (tenant_id, agent_id, user_id, name, draft_id(db, name)))
    if row is None:
        raise NotFound('skill_draft_not_found')
    return row


def _resolve_draft(db: Session, tenant_id: UUID, user_id: UUID, name: str, *,
                   agent_id: UUID | None = None) -> SkillDraftRecord:
    if agent_id is not None:
        return _draft(db, tenant_id, user_id, name, agent_id=agent_id)
    selected = draft_id(db, name)
    matches = list(db.scalars(select(SkillDraftRecord).where(
        SkillDraftRecord.draft_id == selected if selected or "skill_draft_id" in db.info else True,
        SkillDraftRecord.tenant_id == tenant_id,
        SkillDraftRecord.owner_user_id == user_id,
        SkillDraftRecord.name == name,
    )))
    if not matches:
        raise NotFound('skill_draft_not_found')
    if len(matches) > 1:
        raise InvalidConfiguration('skill_agent_required')
    return matches[0]


def _size(skill_md: str, files: dict[str, str]) -> int:
    return len(skill_md.encode('utf-8')) + sum(len(v.encode('utf-8')) for v in files.values())


def _check_total(db: Session, tenant_id: UUID, agent_id: UUID, user_id: UUID, name: str,
                 skill_md: str, files: dict[str, str]) -> None:
    others = sum(
        _size(d.skill_md, d.files)
        for d in db.scalars(select(SkillDraftRecord).where(
            SkillDraftRecord.tenant_id == tenant_id, SkillDraftRecord.owner_user_id == user_id))
        if not (d.agent_id == agent_id and d.name == name and d.draft_id == draft_id(db, name))
    )
    if others + _size(skill_md, files) > TOTAL_BYTES:
        raise InvalidConfiguration('skill_draft_too_large')


def _require_read(name: str, viewed: set[str] | None) -> None:
    if viewed is not None and name not in viewed:
        raise InvalidConfiguration('skill_draft_unread')


def _report(row: SkillDraftRecord, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    parsed = _parse(row.skill_md)
    return {'name': row.name, 'files': sorted(row.files), 'lint': lint(parsed.description, parsed.body),
            **(extra or {})}


# ---------------------------------------------------------------------------------------------------- draft operations

def view(db: Session, tenant_id: UUID, user_id: UUID, name: str, path: str | None = None,
         viewed: set[str] | None = None, *, agent_id: UUID) -> dict[str, Any]:
    """Return a draft's SKILL.md (or one attachment). With no draft but a private skill of this name under the same
    agent, a draft is started from its current version, so editing an existing skill needs no separate step."""
    row = db.get(SkillDraftRecord, (tenant_id, agent_id, user_id, name, draft_id(db, name)))
    copied = False
    if row is None:
        skill = private_skill(db, tenant_id, user_id, name, agent_id=agent_id)
        version = None if skill is None or skill.archived_at else db.get(SkillVersionRecord, skill.current_version_id)
        if version is None:
            raise NotFound('skill_draft_not_found')
        _check_count(db, tenant_id, user_id)
        files = {r.path: r.content for r in db.scalars(select(SkillVersionFileRecord).where(
            SkillVersionFileRecord.version_id == version.id))}
        row = SkillDraftRecord(tenant_id=tenant_id, agent_id=agent_id, owner_user_id=user_id, name=name, draft_id=draft_id(db, name),
                               skill_md=version.skill_md, files=files, base_hash=version.content_hash,
                               updated_at=utc_now())
        db.add(row)
        db.flush()
        copied = True
    if viewed is not None:
        viewed.add(name)
    extra: dict[str, Any] = {}
    skill_row = private_skill(db, tenant_id, user_id, name, agent_id=agent_id)
    if skill_row is not None and skill_row.archived_at is None:
        latest = db.scalar(select(SkillVersionRecord).where(SkillVersionRecord.skill_id == skill_row.id)
                           .order_by(SkillVersionRecord.version.desc()).limit(1))
        if latest is not None and latest.id != skill_row.current_version_id and latest.build_state in ('installing', 'failed'):
            extra['latest_version'] = latest.version
            extra['latest_build_state'] = latest.build_state
            if latest.build_error:
                extra['latest_build_error'] = latest.build_error
    if path is None or path == 'SKILL.md':
        return {'name': name, 'path': 'SKILL.md', 'content': row.skill_md, 'files': sorted(row.files),
                'copied_from_skill': copied, **extra}
    clean = _attachment(path)
    if clean not in row.files:
        raise NotFound('skill_draft_file_not_found')
    return {'name': name, 'path': clean, 'content': row.files[clean], 'files': sorted(row.files),
            'copied_from_skill': copied, **extra}


def sync_from_workspace(db: Session, tenant_id: UUID, user_id: UUID, name: str, files: dict[str, str],
                        viewed: set[str] | None = None, *, agent_id: UUID) -> SkillDraftRecord:
    """Ingest a draft edited directly under ``/drafts/<name>`` into the authoritative ``skill_drafts`` row.

    Creates a new draft when none exists (anchoring ``base_hash`` to the existing private skill's current version
    when editing an existing skill copied into ``/drafts/<name>``), or updates the existing draft in place while
    preserving its original ``base_hash`` and enforcing every draft validation rule.
    """
    skill_md = files.get('SKILL.md')
    if not isinstance(skill_md, str) or not skill_md.strip():
        raise InvalidConfiguration('skill_md_missing')
    parsed = _parse(skill_md)
    if parsed.name != name:
        raise InvalidConfiguration('skill_name_immutable')
    attachments: dict[str, str] = {}
    for path, content in files.items():
        if path == 'SKILL.md':
            continue
        clean = _attachment(path)
        if len(content) > MAX_FILE_CHARS:
            raise InvalidConfiguration('skill_file_too_large')
        attachments[clean] = content
    try:
        check_files(attachments)
    except SkillFileError as exc:
        raise InvalidConfiguration(str(exc)) from None
    row = db.get(SkillDraftRecord, (tenant_id, agent_id, user_id, name, draft_id(db, name)))
    if row is None:
        if _taken_elsewhere(db, tenant_id, name):
            raise InvalidConfiguration('skill_name_taken')
        _check_import(db, tenant_id, user_id, agent_id, name)
        existing = private_skill(db, tenant_id, user_id, name, agent_id=agent_id)
        if existing is not None and existing.archived_at is not None:
            raise Conflict('skill_archived')
        current = db.get(SkillVersionRecord, existing.current_version_id) if (
            existing is not None and existing.current_version_id
        ) else None
        _check_count(db, tenant_id, user_id)
        _check_total(db, tenant_id, agent_id, user_id, name, skill_md, attachments)
        row = SkillDraftRecord(
            draft_id=draft_id(db, name), tenant_id=tenant_id, agent_id=agent_id, owner_user_id=user_id, name=name,
            skill_md=skill_md, files=attachments,
            base_hash=current.content_hash if current is not None else '',
            updated_at=utc_now(),
        )
        db.add(row)
        db.flush()
    else:
        _check_total(db, tenant_id, agent_id, user_id, name, skill_md, attachments)
        row.skill_md = skill_md
        row.files = attachments
        row.updated_at = utc_now()
        db.flush()
    if viewed is not None:
        viewed.add(name)
    return row


def _check_count(db: Session, tenant_id: UUID, user_id: UUID) -> None:
    count = db.scalar(select(func.count()).select_from(SkillDraftRecord).where(
        SkillDraftRecord.tenant_id == tenant_id, SkillDraftRecord.owner_user_id == user_id))
    if count >= DRAFT_LIMIT:
        raise InvalidConfiguration('skill_draft_limit')


def create(db: Session, tenant_id: UUID, user_id: UUID, skill_md: str, files: dict[str, str] | None = None,
           viewed: set[str] | None = None, *, agent_id: UUID) -> dict[str, Any]:
    """Start a new draft under ``agent_id``. The name comes from SKILL.md and must be free in the library, the
    builtin set and among the user's own skills and drafts for this agent."""
    parsed = _parse(skill_md)
    attachments = {_attachment(path): content for path, content in (files or {}).items()}
    try:
        check_files(attachments)
    except SkillFileError as exc:
        raise InvalidConfiguration(str(exc)) from None
    if _taken_elsewhere(db, tenant_id, parsed.name):
        raise InvalidConfiguration('skill_name_taken')
    _check_import(db, tenant_id, user_id, agent_id, parsed.name)
    if private_skill(db, tenant_id, user_id, parsed.name, agent_id=agent_id) is not None or db.get(
            SkillDraftRecord, (tenant_id, agent_id, user_id, parsed.name, draft_id(db, parsed.name))) is not None:
        raise Conflict('skill_draft_exists')
    _check_count(db, tenant_id, user_id)
    _check_total(db, tenant_id, agent_id, user_id, parsed.name, skill_md, attachments)
    row = SkillDraftRecord(tenant_id=tenant_id, agent_id=agent_id, owner_user_id=user_id, name=parsed.name, draft_id=draft_id(db, parsed.name),
                           skill_md=skill_md, files=attachments, base_hash='', updated_at=utc_now())
    db.add(row)
    db.flush()
    if viewed is not None:
        viewed.add(parsed.name)
    return _report(row, {'created': True})


def _replace_once(text: str, old: str, new: str, replace_all: bool) -> str:
    if not old:
        raise InvalidConfiguration('skill_patch_empty')
    count = text.count(old)
    if count == 0:
        raise InvalidConfiguration('skill_patch_not_found')
    if count > 1 and not replace_all:
        raise InvalidConfiguration('skill_patch_ambiguous')
    return text.replace(old, new) if replace_all else text.replace(old, new, 1)


def patch(db: Session, tenant_id: UUID, user_id: UUID, name: str, old: str, new: str, path: str | None = None,
          replace_all: bool = False, viewed: set[str] | None = None, *, agent_id: UUID) -> dict[str, Any]:
    """Replace `old` with `new` in SKILL.md or one attachment. `old` must match exactly once unless `replace_all`."""
    _require_read(name, viewed)
    row = _draft(db, tenant_id, user_id, name, agent_id=agent_id)
    if path is None or path == 'SKILL.md':
        updated = _replace_once(row.skill_md, old, new, replace_all)
        if _parse(updated).name != name:
            raise InvalidConfiguration('skill_name_immutable')
        _check_total(db, tenant_id, agent_id, user_id, name, updated, row.files)
        row.skill_md = updated
    else:
        clean = _attachment(path)
        if clean not in row.files:
            raise NotFound('skill_draft_file_not_found')
        updated = _replace_once(row.files[clean], old, new, replace_all)
        _put_file(db, tenant_id, agent_id, user_id, row, clean, updated)
    row.updated_at = utc_now()
    return _report(row)


def edit(db: Session, tenant_id: UUID, user_id: UUID, name: str, skill_md: str,
         viewed: set[str] | None = None, *, agent_id: UUID) -> dict[str, Any]:
    """Replace the whole SKILL.md. The name cannot change (it is the skill's identity)."""
    _require_read(name, viewed)
    row = _draft(db, tenant_id, user_id, name, agent_id=agent_id)
    if _parse(skill_md).name != name:
        raise InvalidConfiguration('skill_name_immutable')
    _check_total(db, tenant_id, agent_id, user_id, name, skill_md, row.files)
    row.skill_md, row.updated_at = skill_md, utc_now()
    return _report(row)


def _put_file(db: Session, tenant_id: UUID, agent_id: UUID, user_id: UUID, row: SkillDraftRecord,
              path: str, content: str) -> None:
    files = {**row.files, path: content}
    if len(content) > MAX_FILE_CHARS:
        raise InvalidConfiguration('skill_file_too_large')
    try:
        check_files(files)
    except SkillFileError as exc:
        raise InvalidConfiguration(str(exc)) from None
    _check_total(db, tenant_id, agent_id, user_id, row.name, row.skill_md, files)
    row.files = files  # a new dict, so the JSON column is seen as changed


def write_file(db: Session, tenant_id: UUID, user_id: UUID, name: str, path: str, content: str,
               viewed: set[str] | None = None, *, agent_id: UUID) -> dict[str, Any]:
    """Create or replace one attachment under refs/, scripts/, assets/ or templates/."""
    _require_read(name, viewed)
    row = _draft(db, tenant_id, user_id, name, agent_id=agent_id)
    _put_file(db, tenant_id, agent_id, user_id, row, _attachment(path), content)
    row.updated_at = utc_now()
    return _report(row)


def remove_file(db: Session, tenant_id: UUID, user_id: UUID, name: str, path: str,
                viewed: set[str] | None = None, *, agent_id: UUID) -> dict[str, Any]:
    _require_read(name, viewed)
    row = _draft(db, tenant_id, user_id, name, agent_id=agent_id)
    clean = _attachment(path)
    if clean not in row.files:
        raise NotFound('skill_draft_file_not_found')
    row.files = {key: value for key, value in row.files.items() if key != clean}
    row.updated_at = utc_now()
    return _report(row)


def delete_draft(db: Session, tenant_id: UUID, user_id: UUID, name: str, *,
                 agent_id: UUID | None = None) -> dict[str, Any]:
    db.delete(_resolve_draft(db, tenant_id, user_id, name, agent_id=agent_id))
    return {'name': name, 'deleted': True}


# ---------------------------------------------------------------------------------------------------- saving

def _check_script_manifests(files: dict[str, str]) -> None:
    """Require requirements.txt for Python scripts and package.json for Node.js scripts under scripts/."""
    from nexus_skills.exec import ScriptError, resolve_script

    interpreters: set[str] = set()
    for path in files:
        if not path.startswith('scripts/'):
            continue
        try:
            interpreters.add(resolve_script(path, files).interpreter)
        except ScriptError:
            continue
    if 'python3' in interpreters and 'requirements.txt' not in files:
        raise InvalidConfiguration('skill_python_requirements_required')
    if 'node' in interpreters and 'package.json' not in files:
        raise InvalidConfiguration('skill_nodejs_package_json_required')


def save(db: Session, tenant_id: UUID, user_id: UUID, name: str, *, agent_id: UUID,
         profile: str | None = None) -> dict[str, Any]:
    """Turn a draft into a new version of the agent-scoped private skill and make it live (after the build, if any).

    Refused: a dangerous scan, a base that moved since the draft started (``skill_base_changed``), and scripts or a
    dependency manifest when the chosen sandbox profile cannot run them. Bytes of binary files the draft never
    touched come over from the previous version unchanged.
    """
    _check_import(db, tenant_id, user_id, agent_id, name)
    draft = _draft(db, tenant_id, user_id, name, agent_id=agent_id)
    skill = private_skill(db, tenant_id, user_id, name, agent_id=agent_id)
    current = db.get(SkillVersionRecord, skill.current_version_id) if skill and skill.current_version_id else None
    if skill is not None and skill.archived_at is not None:
        raise Conflict('skill_archived')
    if (current.content_hash if current else '') != draft.base_hash:
        raise Conflict('skill_base_changed')
    if skill is None and db.scalar(select(func.count()).select_from(SkillRecord).where(
            SkillRecord.tenant_id == tenant_id, SkillRecord.owner_user_id == user_id,
            SkillRecord.archived_at.is_(None))) >= PRIVATE_LIMIT:
        raise InvalidConfiguration('skill_private_limit')
    if _taken_elsewhere(db, tenant_id, name):
        raise InvalidConfiguration('skill_name_taken')
    _check_script_manifests(draft.files)
    needs_sandbox = service.has_manifest(draft.files) or any(path.startswith('scripts/') for path in draft.files)
    if needs_sandbox and not service.sandbox_can_build(db, profile):
        raise InvalidConfiguration('skill_sandbox_required')
    binary = service._binary_files(db, current, set(draft.files)) if current is not None else {}
    try:
        result = service._publish_version(db, tenant_id, user_id, draft.skill_md, dict(draft.files), PRIVATE_SOURCE,
                                          binary=binary, profile=profile, owner_user_id=user_id, agent_id=agent_id)
    except (SkillFormatError, SkillFileError) as exc:
        raise InvalidConfiguration(str(exc)) from None
    except Conflict as exc:
        if str(exc) == 'skill_version_unchanged':
            db.delete(draft)
            return {'skill': name, 'unchanged': True}
        raise
    if result.get("build_state") == "installing":
        # 后台构建可能失败。激活时仅回收本次送审的快照，保留期间产生的新编辑。
        version = db.get(SkillVersionRecord, UUID(str(result["version_id"])))
        version.extra = {**version.extra, "pending_draft": {
            "id": draft.draft_id, "digest": _draft_digest(draft),
        }}
    else:
        db.delete(draft)
    parsed = _parse(draft.skill_md)
    return {**result, 'lint': lint(parsed.description, parsed.body)}


# ---------------------------------------------------------------------------------------------------- versions

def _owned(db: Session, tenant_id: UUID, user_id: UUID, name: str, *, agent_id: UUID | None = None) -> SkillRecord:
    return resolve_private_skill(db, tenant_id, user_id, name, agent_id=agent_id)


def versions(db: Session, tenant_id: UUID, user_id: UUID, name: str, *,
             agent_id: UUID | None = None) -> list[dict[str, Any]]:
    skill = _owned(db, tenant_id, user_id, name, agent_id=agent_id)
    rows = db.scalars(select(SkillVersionRecord).where(SkillVersionRecord.skill_id == skill.id)
                      .order_by(SkillVersionRecord.version)).all()
    return [{'version': v.version, 'version_id': str(v.id), 'content_hash': v.content_hash, 'build_state': v.build_state,
             'build_error': v.build_error, 'verdict': (v.scan or {}).get('verdict', 'unscanned'),
             'current': v.id == skill.current_version_id, 'created_at': v.created_at.isoformat()} for v in rows]


def rollback(db: Session, tenant_id: UUID, user_id: UUID, name: str, version: int, *,
             agent_id: UUID | None = None) -> dict[str, Any]:
    """Point the skill back at an earlier (or later) ready version. Nothing is deleted."""
    skill = _owned(db, tenant_id, user_id, name, agent_id=agent_id)
    row = db.scalar(select(SkillVersionRecord).where(SkillVersionRecord.skill_id == skill.id,
                                                     SkillVersionRecord.version == version))
    if row is None:
        raise NotFound('skill_version_not_found')
    if row.build_state != 'ready':
        raise Conflict('skill_version_not_ready')
    skill.current_version_id = row.id
    audit(db, tenant_id, user_id, 'skill.rolled_back', 'skill', str(skill.id),
          {'name': name, 'version': version, 'agent_id': str(skill.agent_id)})
    return {'skill': name, 'version': version}


def archive(db: Session, tenant_id: UUID, user_id: UUID, name: str, *,
            agent_id: UUID | None = None) -> dict[str, Any]:
    skill = _owned(db, tenant_id, user_id, name, agent_id=agent_id)
    skill.archived_at = utc_now()
    audit(db, tenant_id, user_id, 'skill.archived', 'skill', str(skill.id),
          {'name': name, 'agent_id': str(skill.agent_id)})
    return {'skill': name, 'archived': True}


def restore(db: Session, tenant_id: UUID, user_id: UUID, name: str, *,
            agent_id: UUID | None = None) -> dict[str, Any]:
    skill = _owned(db, tenant_id, user_id, name, agent_id=agent_id)
    skill.archived_at = None
    audit(db, tenant_id, user_id, 'skill.restored', 'skill', str(skill.id),
          {'name': name, 'agent_id': str(skill.agent_id)})
    return {'skill': name, 'archived': False}


def listing(db: Session, tenant_id: UUID, user_id: UUID, *, agent_id: UUID | None = None) -> dict[str, Any]:
    """The user's private skills and drafts (optionally filtered to one agent). A skill whose name the library or
    builtin set now uses is ``superseded``: the library skill answers to that name and the private one is no longer
    offered."""
    taken = {name for name in db.scalars(select(SkillRecord.name).where(
        SkillRecord.tenant_id.in_((tenant_id, SYSTEM_TENANT_ID)), SkillRecord.owner_user_id.is_(None)))}
    owned_query = select(SkillRecord).where(
        SkillRecord.tenant_id == tenant_id, SkillRecord.owner_user_id == user_id)
    draft_query = select(SkillDraftRecord).where(
        SkillDraftRecord.tenant_id == tenant_id, SkillDraftRecord.owner_user_id == user_id)
    if agent_id is not None:
        owned_query = owned_query.where(SkillRecord.agent_id == agent_id)
        draft_query = draft_query.where(SkillDraftRecord.agent_id == agent_id)
    owned = list(db.scalars(owned_query.order_by(SkillRecord.name, SkillRecord.agent_id)))
    draft_rows = list(db.scalars(draft_query.order_by(SkillDraftRecord.name, SkillDraftRecord.agent_id)))
    agent_ids = {s.agent_id for s in owned if s.agent_id is not None} | {d.agent_id for d in draft_rows}
    agent_names = (
        {row.id: row.name for row in db.scalars(select(AgentRecord).where(AgentRecord.id.in_(agent_ids)))}
        if agent_ids else {}
    )
    usage = service.usage_totals(db, [skill.id for skill in owned], user_id)
    active = {s.id: {str(s.agent_id)} for s in owned}
    for link in db.scalars(select(SkillActivationRecord).where(SkillActivationRecord.skill_id.in_(active.keys()))):
        ids = active[link.skill_id]
        (ids.add if link.enabled else ids.discard)(str(link.agent_id))
    skills = []
    for skill in owned:
        version = db.get(SkillVersionRecord, skill.current_version_id) if skill.current_version_id else None
        latest = db.scalar(select(SkillVersionRecord).where(SkillVersionRecord.skill_id == skill.id)
                           .order_by(SkillVersionRecord.version.desc()).limit(1))
        skills.append({'name': skill.name, 'id': str(skill.id), 'enabled_agent_ids': sorted(active[skill.id]),
                       'agent_id': str(skill.agent_id) if skill.agent_id else '',
                       'agent_name': agent_names.get(skill.agent_id, '') if skill.agent_id else '',
                       'version': version.version if version else None,
                       'description': version.description if version else '',
                       'verdict': (version.scan or {}).get('verdict') if version else None,
                       'model_invocable': version.model_invocable if version else True,
                       'archived': skill.archived_at is not None, 'superseded': skill.name in taken,
                       'latest_version': latest.version if latest else None,
                       'latest_state': latest.build_state if latest else None,
                       'latest_error': latest.build_error if latest else None,
                       'use_count': usage.get(skill.id, {}).get('use_count', 0),
                       'last_used_at': usage.get(skill.id, {}).get('last_used_at'),
                       'created_at': skill.created_at.isoformat()})
    drafts = [{'name': d.name, 'draft_id': d.draft_id or str(UUID(int=0)),
               'agent_id': str(d.agent_id),
               'agent_name': agent_names.get(d.agent_id, ''),
               'files': sorted(d.files), 'updated_at': d.updated_at.isoformat(),
               'editing': bool(d.base_hash)}
              for d in draft_rows]
    return {'skills': skills, 'drafts': drafts}


def skill_files(db: Session, tenant_id: UUID, user_id: UUID, skill_id: UUID, *,
                version: int | None = None) -> dict[str, Any]:
    """只读读取本人指定私有技能版本（缺省取最新版本，覆盖构建中或失败态）的正文与附属文件。"""
    skill = db.scalar(select(SkillRecord).where(
        SkillRecord.id == skill_id,
        SkillRecord.tenant_id == tenant_id,
        SkillRecord.owner_user_id == user_id,
    ))
    if skill is None:
        raise NotFound('skill_not_found')
    if version is not None:
        target = db.scalar(select(SkillVersionRecord).where(
            SkillVersionRecord.skill_id == skill.id,
            SkillVersionRecord.version == version,
        ))
    else:
        target = db.scalar(select(SkillVersionRecord).where(
            SkillVersionRecord.skill_id == skill.id,
        ).order_by(SkillVersionRecord.version.desc()).limit(1))
    if target is None:
        raise NotFound('skill_version_not_found')
    current = db.get(SkillVersionRecord, skill.current_version_id) if skill.current_version_id else None
    agent_name = ''
    if skill.agent_id is not None:
        agent = db.get(AgentRecord, skill.agent_id)
        agent_name = agent.name if agent else ''
    file_rows = list(db.scalars(
        select(SkillVersionFileRecord)
        .where(SkillVersionFileRecord.version_id == target.id)
        .order_by(SkillVersionFileRecord.path)
    ))
    return {
        'id': str(skill.id),
        'name': skill.name,
        'agent_id': str(skill.agent_id) if skill.agent_id else '',
        'agent_name': agent_name,
        'version': target.version,
        'current_version': current.version if current else None,
        'build_state': target.build_state,
        'build_error': target.build_error,
        'description': target.description or '',
        'verdict': (target.scan or {}).get('verdict') if target.scan else None,
        'created_at': target.created_at.isoformat(),
        'skill_md': target.skill_md,
        'files': {row.path: row.content for row in file_rows},
    }


def visible_versions(db: Session, tenant_id: UUID, user_id: UUID, *, agent_id: UUID) -> dict[str, SkillVersionRecord]:
    """name -> current version of the private skills a Run of this user on ``agent_id`` may use: not archived, ready,
    not superseded."""
    taken = {name for name in db.scalars(select(SkillRecord.name).where(
        SkillRecord.tenant_id.in_((tenant_id, SYSTEM_TENANT_ID)), SkillRecord.owner_user_id.is_(None)))}
    return {name: version for name, version in db.execute(select(SkillRecord.name, SkillVersionRecord)
        .join(SkillVersionRecord, SkillVersionRecord.id == SkillRecord.current_version_id)
        .outerjoin(SkillActivationRecord, (SkillActivationRecord.skill_id == SkillRecord.id)
                   & (SkillActivationRecord.agent_id == agent_id))
        .where(SkillRecord.tenant_id == tenant_id,
               func.coalesce(SkillActivationRecord.enabled, SkillRecord.agent_id == agent_id),
               SkillRecord.owner_user_id == user_id, SkillRecord.archived_at.is_(None),
               SkillVersionRecord.build_state == 'ready')) if name not in taken}



# ---------------------------------------------------------------------------------------------------- API wrappers

def as_member(db: Session, principal: Principal, tenant_id: UUID) -> UUID:
    """The caller's user id after the membership check (any active member may keep private skills)."""
    user, _ = context(db, principal, tenant_id)
    return user.id


def run_as_member(db: Session, principal: Principal, tenant_id: UUID, fn, *args, **kwargs):
    """Run one of the functions above for the calling member inside its own transaction (the API's entry)."""
    selected = kwargs.pop("draft_id", None)
    with db.begin():
        user = as_member(db, principal, tenant_id)
        if selected:
            # 空主键的历史草稿通过零 UUID 显式选择，避免与省略参数的旧客户端混淆。
            db.info["skill_draft_id"] = "" if str(selected) == str(UUID(int=0)) else str(selected)
        try:
            return fn(db, tenant_id, user, *args, **kwargs)
        finally:
            db.info.pop("skill_draft_id", None)


def _lock_agent(db, tenant_id, agent_id):
    # 创建草稿、发布和启用共用一把锁，防止并发启用两个同名来源。
    agent = db.scalar(select(AgentRecord).where(AgentRecord.tenant_id == tenant_id,
                                                AgentRecord.id == agent_id).with_for_update())
    if not agent:
        raise NotFound('agent_not_found')
    return agent


def _check_import(db, tenant_id, user_id, agent_id, name, exclude=None):
    _lock_agent(db, tenant_id, agent_id)
    conflict = db.scalar(select(SkillRecord.id).join(SkillActivationRecord).where(
        SkillRecord.tenant_id == tenant_id, SkillRecord.owner_user_id == user_id,
        SkillRecord.name == name, SkillRecord.id != exclude, SkillRecord.agent_id != agent_id,
        SkillActivationRecord.agent_id == agent_id, SkillActivationRecord.enabled.is_(True)))
    if conflict:
        raise Conflict('skill_name_taken')


def set_enabled(db, tenant_id, user_id, skill_id, agent_id, enabled):
    """只允许所有者在自己能运行的同租户智能体复用版本，不复制技能或授予工具权限。"""
    from nexus_platform.agents.access import require_agent_permission
    agent = _lock_agent(db, tenant_id, agent_id)
    require_agent_permission(db, tenant_id, user_id, agent, 'run')
    skill = db.scalar(select(SkillRecord).where(SkillRecord.id == skill_id,
        SkillRecord.tenant_id == tenant_id, SkillRecord.owner_user_id == user_id).with_for_update())
    if not skill:
        raise NotFound('skill_not_found')
    if enabled:
        if agent.status != 'active':
            raise NotFound('agent_not_found')
        if skill.archived_at or _taken_elsewhere(db, tenant_id, skill.name):
            raise Conflict('skill_unavailable')
        _check_import(db, tenant_id, user_id, agent_id, skill.name, skill.id)
        if agent_id != skill.agent_id and (private_skill(db, tenant_id, user_id, skill.name, agent_id=agent_id)
                or db.scalar(select(SkillDraftRecord).where(
                    SkillDraftRecord.tenant_id == tenant_id, SkillDraftRecord.agent_id == agent_id,
                    SkillDraftRecord.owner_user_id == user_id, SkillDraftRecord.name == skill.name).limit(1))):
            raise Conflict('skill_name_taken')
    db.merge(SkillActivationRecord(skill_id=skill_id, agent_id=agent_id, enabled=enabled))
    db.flush()
    audit(db, tenant_id, user_id, 'skill.activation', 'skill', str(skill.id),
          {'agent_id': str(agent_id), 'enabled': enabled})
    return {'enabled': enabled}


def _draft_digest(row: SkillDraftRecord) -> str:
    """绑定草稿的来源、基线和可编辑内容，用于确认保存和异步构建清理。"""
    from nexus_core.runtime.context import context_digest
    return context_digest([str(row.agent_id), row.name, row.draft_id, row.base_hash, row.skill_md, row.files])


def finish_draft(db: Session, skill: SkillRecord, version: SkillVersionRecord) -> None:
    """按发布时冻结的主体与草稿摘要清理，不影响并行草稿或已修改的内容。"""
    pending = (version.extra or {}).get("pending_draft")
    if not pending or skill.owner_user_id is None:
        return
    key = (skill.tenant_id, skill.agent_id, skill.owner_user_id, skill.name, pending["id"])
    row = db.get(SkillDraftRecord, key, with_for_update=True)
    if row and _draft_digest(row) == pending["digest"]:
        db.delete(row)
    version.extra = {k: v for k, v in version.extra.items() if k != "pending_draft"}


def preview(db, tenant_id, user_id, agent_id, name):
    """返回所有者的草稿和确认摘要。锁定后可用于同事务保存。"""
    # 兼容只携带名称的旧管理端。存在多个候选时禁止猜测目标版本。
    if "skill_draft_id" not in db.info and not draft_id(db, name):
        matches = list(db.scalars(select(SkillDraftRecord.draft_id).where(
            SkillDraftRecord.tenant_id == tenant_id, SkillDraftRecord.agent_id == agent_id,
            SkillDraftRecord.owner_user_id == user_id, SkillDraftRecord.name == name).limit(2)))
        if len(matches) > 1:
            raise Conflict("skill_draft_id_required")
        if matches:
            db.info["skill_draft_id"] = matches[0]
    row = db.get(SkillDraftRecord, (tenant_id, agent_id, user_id, name, draft_id(db, name)), with_for_update=True)
    if not row:
        raise NotFound('skill_draft_not_found')
    return {'skill_md': row.skill_md, 'files': row.files, 'digest': _draft_digest(row)}


def confirm(db, tenant_id, user_id, agent_id, name, digest):
    """仅接受用户已预览的草稿，复查来源智能体与保存工具授权。"""
    from nexus_core.native import NativePolicy
    from nexus_platform.agents.access import require_agent_permission
    from nexus_platform.authz.resources import authorize_resource
    from nexus_platform.persistence.models import ResourceBindingRecord
    from nexus_platform.skills.codex import authoring_tools
    agent = _lock_agent(db, tenant_id, agent_id)
    require_agent_permission(db, tenant_id, user_id, agent, 'run')
    policy = NativePolicy(**agent.budgets.get('behavior', {}))
    binding = db.scalar(select(ResourceBindingRecord).where(
        ResourceBindingRecord.agent_id == agent_id, ResourceBindingRecord.kind == 'tool',
        ResourceBindingRecord.resource_id == 'save_skill').with_for_update())
    if (agent.status != 'active' or not binding or (binding.binding_config or {}).get('enabled') is False
            or policy.tool_access == 'read_only' or not policy.tool_groups_enabled.get('skills', True)
            or (agent.runtime_type != 'native' and (agent.runtime_type != 'codex'
                or 'save_skill' not in authoring_tools(tenant_id)))):
        raise NotFound('skill_unavailable')
    authorize_resource(db, tenant_id, 'tool', 'save_skill', source_tenant_id=binding.source_tenant_id,
                       resource_version_id=binding.resource_version_id, permission='use')
    if preview(db, tenant_id, user_id, agent_id, name)['digest'] != digest:
        raise Conflict('skill_base_changed')
    return save(db, tenant_id, user_id, name, agent_id=agent_id, profile=policy.sandbox_profile)
