"""Workspace file browser endpoints for the employee right sidebar.

The caller reaches only their own user workspace inside the requested space. Listing also shows
platform-managed directories, but the sandbox browser enforces the read-only rules server side;
the UI never decides permissions. Downloads are attachments so a browser never renders an
uploaded page or script.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nexus_core.platform import Principal
from nexus_core.workspace import WorkspaceLayout
from nexus_platform.authz.audit import audit
from nexus_platform.identity.service import require_membership, require_tenant, resolve_user
from nexus_platform.workspace_names import ensure_tenant_dir, ensure_user_dir
from nexus_sandbox import leases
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
