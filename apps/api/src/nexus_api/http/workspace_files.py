"""Workspace file browser endpoints for the employee right sidebar.

The caller reaches only their own user workspace inside the requested space. Listing also shows
platform-managed directories, but the sandbox browser enforces the read-only rules server side;
the UI never decides permissions. Downloads are attachments so a browser never renders an
uploaded page or script.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus_core.platform import Principal
from nexus_core.workspace import WorkspaceLayout
from nexus_platform.authz.audit import audit
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.workspace_names import ensure_tenant_dir, ensure_user_dir
from nexus_sandbox import leases
from nexus_sandbox.transfer import MAX_FILE_BYTES
from nexus_core.sandbox import SandboxError
from nexus_platform import workspace_files as index
from nexus_platform.artifacts import service as artifacts
from nexus_sandbox.files import MAX_WRITE_BYTES
from nexus_sandbox.settings import load_config as load_sandbox_config
from nexus_sandbox.workspace_browser import BrowserEntry, BrowserFile, WorkspaceBrowser
from nexus_api.dependencies.platform import get_database_session, get_principal

router = APIRouter(prefix='/api/v1/tenants/{tenant_id}/workspace', tags=['Workspace files'])


class SaveFileInput(BaseModel):
    """Whole-file replacement bound to the revision returned by the read endpoint."""

    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=MAX_WRITE_BYTES)
    revision: str = Field(min_length=1, max_length=64)


def _browser(db: Session, principal: Principal, tenant_id: UUID) -> tuple[WorkspaceBrowser, UUID]:
    """Resolve the caller's own workspace in this space and its mutation lease."""
    user = resolve_user(db, principal)
    tenant = require_tenant(db, tenant_id)
    require_membership(db, tenant_id, user.id)
    tenant_dir = ensure_tenant_dir(db, tenant)
    user_dir = ensure_user_dir(db, user)
    db.commit()
    config = load_sandbox_config()
    root = Path(config.workspace_root).resolve()
    layout = WorkspaceLayout(root, tenant_dir, user_dir)
    profile = config.get(None)
    quota = (profile.workspace_quota_mb if profile else 512) * 1024 * 1024
    lock = (root, leases.session_name(str(tenant_id), f'user-{user_dir}'))
    import os
    if any(os.path.lexists(layout.workspace / name) for name in ('sessions', 'home', 'skills', 'tmp', 'project')):
        with leases.mutation(*lock):
            layout.migrate_legacy()
    return WorkspaceBrowser(layout.workspace, quota_bytes=quota, mutation_lock=lock), user.id


def _entry(entry: BrowserEntry) -> dict[str, Any]:
    return {
        'name': entry.name,
        'path': entry.path,
        'kind': entry.kind,
        'directory': entry.directory,
        'size': entry.size,
        'modified_at': entry.modified_at.isoformat() if entry.modified_at else None,
        'revision': entry.revision,
        'readonly': entry.readonly,
        'readonly_reason': entry.readonly_reason,
    }


def _file(file: BrowserFile) -> dict[str, Any]:
    return {
        'path': file.path,
        'content': file.content,
        'start_line': file.start_line,
        'total_lines': file.total_lines,
        'next_line': file.next_line,
        'size': file.size,
        'revision': file.revision,
        'readonly': file.readonly,
        'readonly_reason': file.readonly_reason,
        'binary': file.binary,
    }


@router.get('/files')
def list_files(tenant_id: UUID, path: str = Query('/', max_length=1024),
               principal: Principal = Depends(get_principal),
               db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """List one workspace directory. Managed and protected entries stay visible but read-only."""
    browser, _ = _browser(db, principal, tenant_id)
    listing = browser.list(path)
    return {
        'path': listing.path,
        'parent': listing.parent,
        'readonly': listing.readonly,
        'readonly_reason': listing.readonly_reason,
        'truncated': listing.truncated,
        'entries': [_entry(entry) for entry in listing.entries],
    }


@router.get('/files/content')
def read_file(tenant_id: UUID, path: str = Query(..., min_length=1, max_length=1024),
              start_line: int = Query(1, ge=1),
              max_lines: int = Query(2000, ge=1, le=5000),
              principal: Principal = Depends(get_principal),
              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Read a text window. Binary files return an empty body marked ``binary``."""
    browser, _ = _browser(db, principal, tenant_id)
    return _file(browser.read(path, start_line=start_line, max_lines=max_lines))


@router.put('/files/content')
def save_file(tenant_id: UUID, body: SaveFileInput, principal: Principal = Depends(get_principal),
              db: Session = Depends(get_database_session)) -> dict[str, Any]:
    """Replace one writable text file after checking the revision the caller read."""
    browser, user_id = _browser(db, principal, tenant_id)
    revision = browser.save(body.path, body.content, revision=body.revision)
    audit(db, tenant_id, user_id, 'workspace_file.saved', 'workspace_file', body.path,
          {'bytes': len(body.content.encode('utf-8'))})
    db.commit()
    return {'path': body.path, 'revision': revision}


@router.delete('/files', status_code=204)
def delete_file(tenant_id: UUID, path: str = Query(..., min_length=1, max_length=1024),
                principal: Principal = Depends(get_principal),
                db: Session = Depends(get_database_session)) -> Response:
    """Delete one writable regular file; directories and read-only paths are refused."""
    browser, user_id = _browser(db, principal, tenant_id)
    browser.delete(path)
    if record := index.lookup(db, tenant_id, user_id, path):
        db.delete(record)
    audit(db, tenant_id, user_id, 'workspace_file.deleted', 'workspace_file', path)
    db.commit()
    return Response(status_code=204)


@router.get('/files/download')
def download_file(tenant_id: UUID, path: str = Query(..., min_length=1, max_length=1024),
                  principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)) -> FileResponse:
    """Download file bytes as an attachment; the download is audited."""
    browser, user_id = _browser(db, principal, tenant_id)
    host, name = browser.download_path(path)
    audit(db, tenant_id, user_id, 'workspace_file.downloaded', 'workspace_file', path)
    db.commit()
    return FileResponse(host, media_type='application/octet-stream', filename=name,
                        headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store'})


class FileOperation(BaseModel):
    """文件操作使用虚拟目标路径，移动和复制还需要源修订。"""
    action: Literal["create", "mkdir", "copy", "move", "favorite", "visit"]
    path: str = Field(min_length=2, max_length=1024)
    source: str = Field(default="", max_length=1024)
    revision: str = Field(default="", max_length=64)
    favorite: bool = True


class SaveArtifact(BaseModel):
    """产物 ID 标识一次不可变登记版本。"""
    artifact_id: UUID
    path: str = Field(min_length=2, max_length=1024)


@router.get("/overview")
def overview(tenant_id: UUID, category: Literal["recent", "favorites", "search", "saved", "usage"],
             q: str = Query("", max_length=255), offset: int = Query(0, ge=0),
             principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """分页查询，过期收藏及已被改写的产物副本不作为有效结果。"""
    browser, user = _browser(db, principal, tenant_id)
    if category == "usage":
        return browser.usage()
    if category == "search":
        items = [_entry(row) for row in browser.search(q, offset, 51)]
    else:
        items = []
        for row in index.entries(db, tenant_id, user, category):
            try:
                entry = browser.inspect(row.path, row.revision or "" if category == "saved" else "")
            except (SandboxError, OSError):
                continue
            if offset:
                offset -= 1
                continue
            items.append({**_entry(entry), "artifact_id": row.artifact_id, "favorite": row.favorite})
            if len(items) > 50:
                break
    return {"entries": items[:50], "more": len(items) > 50}


@router.post("/files/actions")
def organize(tenant_id: UUID, body: FileOperation, principal: Principal = Depends(get_principal),
             db: Session = Depends(get_database_session)):
    """服务端校验源、目标和修订号，移动后同步个人索引。"""
    browser, user = _browser(db, principal, tenant_id)
    if body.action in ("favorite", "visit"):
        entry = browser.inspect(body.path, body.revision)
        index.track(db, tenant_id, user, body.path, favorite=body.favorite if body.action == "favorite" else None)
        db.flush()
        favorite = index.lookup(db, tenant_id, user, body.path).favorite
        revision = entry.revision
    else:
        if body.action in ("copy", "move") and not body.source:
            raise SandboxError("workspace_path_invalid")
        revision = browser.create(body.path, directory=body.action == "mkdir",
                                 source=body.source if body.action in ("copy", "move") else "",
                                 revision=body.revision, move=body.action == "move")
        if revision:
            index.track(db, tenant_id, user, body.path, revision=revision,
                        source=body.source if body.action == "move" else "")
        favorite = False
    if body.action != "visit":
        audit(db, tenant_id, user, "workspace_file." + body.action, "workspace_file", index.key(body.path),
              {"source": body.source, "target": body.path})
    db.commit()
    return {"path": body.path, "revision": revision, "favorite": favorite}


@router.post("/files/upload")
def upload(tenant_id: UUID, file: UploadFile, path: str = Query(..., max_length=1024),
           auto_rename: bool = Query(False),
           principal: Principal = Depends(get_principal), db: Session = Depends(get_database_session)):
    """上传到个人业务目录，超过上限时不发布部分内容；开启 auto_rename 时在租约内原子去重命名。"""
    browser, user = _browser(db, principal, tenant_id)
    final_path, revision = browser.create_with_path(
        path, data=file.file.read(MAX_FILE_BYTES + 1), auto_rename=auto_rename,
    )
    index.track(db, tenant_id, user, final_path, revision=revision)
    audit(db, tenant_id, user, "workspace_file.upload", "workspace_file", index.key(final_path), {"path": final_path})
    db.commit()
    return _entry(browser.inspect(final_path, revision))


@router.post("/files/save-artifact")
def save_artifact(tenant_id: UUID, body: SaveArtifact, principal: Principal = Depends(get_principal),
                  db: Session = Depends(get_database_session)):
    """按原下载权限读取固定版本并验证摘要，清理并发时只发布完整文件。"""
    browser, user = _browser(db, principal, tenant_id)
    view, stored = artifacts.open_artifact(db, principal, tenant_id, body.artifact_id)
    try:
        with stored.open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise SandboxError("workspace_not_found") from exc
    if len(data) > MAX_FILE_BYTES:
        raise SandboxError("workspace_write_too_large")
    if index.sha256(data).hexdigest() != view["sha256"]:
        raise SandboxError("workspace_file_conflict")
    revision = browser.create(body.path, data=data)
    index.track(db, tenant_id, user, body.path, artifact=body.artifact_id, revision=revision)
    audit(db, tenant_id, user, "workspace_file.save_artifact", "artifact", str(body.artifact_id),
          {"path": body.path, "revision": revision})
    db.commit()
    return _entry(browser.inspect(body.path, revision))


def resolve_references(db: Session, principal: Principal, tenant_id: UUID, session_id: UUID, refs) -> list[dict]:
    """提交前解析本人工作区修订或授权产物。绝不采用客户端提供的宿主路径。"""
    from nexus_platform.sessions.service import get_session_for_user
    from nexus_platform.persistence.models import AgentRecord
    from nexus_platform.runs.tool_gates import deployment_gate_facts, unavailable_groups
    from nexus_platform.errors import Forbidden
    session = get_session_for_user(db, principal, tenant_id, session_id)
    browser, user = _browser(db, principal, tenant_id)
    if session.owner_user_id != user or session.runtime_type not in ("native", "codex"):
        raise Forbidden("Workspace references unavailable")
    if session.runtime_type == "native":
        agent = db.get(AgentRecord, session.agent_id)
        profile = (agent.budgets.get("behavior") or {}).get("sandbox_profile")
        if "sandbox" in unavailable_groups(deployment_gate_facts(db, profile)):
            raise Forbidden("Workspace tools unavailable")
    runtime = session.runtime_type
    db.commit()
    resolved = {}
    for ref in refs:
        if ref.artifact_id and not ref.path and not ref.revision:
            if runtime != "native":
                raise Forbidden("Save this artifact to your workspace before referencing it")
            view = artifacts.get_artifact(db, principal, tenant_id, ref.artifact_id)
            virtual = "/references/" + str(ref.artifact_id)
            item = {"artifact_id": str(ref.artifact_id), "name": view["name"], "revision": view["sha256"]}
        elif not ref.artifact_id and ref.path and ref.revision:
            entry = browser.inspect(ref.path, ref.revision)
            virtual = "/workspace" + entry.path
            item = {"name": entry.name, "path": entry.path, "revision": entry.revision}
        else:
            raise SandboxError("workspace_path_invalid")
        resolved[virtual] = {**item, "virtual": virtual}
    return list(resolved.values())
