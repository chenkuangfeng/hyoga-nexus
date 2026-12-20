"""Workspace file endpoints behind the employee right sidebar."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_api.main import app
from nexus_core.workspace import WorkspaceLayout
from nexus_platform.identity.service import resolve_user
from nexus_platform.persistence.models import AuditRecord, TenantRecord
from test_platform import database  # noqa: F401  (fixture)
from test_schedule_rest_service import MEMBER, OTHER_MEMBER, OWNER, STRANGER, world  # noqa: F401  (fixtures and people)


class _SandboxConfig:
    def __init__(self, root: Path) -> None:
        self.workspace_root = str(root)
        self.default_profile = "local"
        self.profiles = {"local": SimpleNamespace(workspace_quota_mb=64)}

    def get(self, name: str | None = None):
        return self.profiles.get(name or self.default_profile)


@pytest.fixture
def api(world, monkeypatch, tmp_path):  # noqa: F811
    factory, tenant_id, _ = world
    sandbox_root = tmp_path / "workspaces"
    monkeypatch.setattr("nexus_api.http.workspace_files.load_sandbox_config",
                        lambda: _SandboxConfig(sandbox_root))

    def session():
        with factory() as db:
            yield db

    who = [MEMBER]
    app.dependency_overrides[get_database_session] = session
    app.dependency_overrides[get_principal] = lambda: who[0]
    try:
        with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
            client.base = f"/api/v1/tenants/{tenant_id}/workspace"
            client.factory = factory
            client.tenant_id = tenant_id
            client.sandbox_root = sandbox_root
            client.as_ = lambda principal: who.__setitem__(0, principal)
            # The first listing lazily persists the stable directory names.
            first = client.get(f"{client.base}/files")
            assert first.status_code == 200, first.text
            client.workspace_of = lambda principal: _workspace_of(client, principal)
            yield client
    finally:
        app.dependency_overrides.clear()


def _workspace_of(client, principal) -> Path:
    from nexus_platform.workspace_names import ensure_tenant_dir, ensure_user_dir
    with client.factory() as db:
        user = resolve_user(db, principal)
        tenant = db.get(TenantRecord, client.tenant_id)
        path = WorkspaceLayout(client.sandbox_root, ensure_tenant_dir(db, tenant),
                               ensure_user_dir(db, user)).workspace
        db.commit()
        path.mkdir(parents=True, exist_ok=True)
        return path


def versions(api):
    with api.factory() as db:
        return [row.action for row in db.query(AuditRecord).order_by(AuditRecord.created_at)]


def test_listing_marks_managed_directories_read_only(api):
    workspace = api.workspace_of(MEMBER)
    for name in ("sessions", "home", "skills", "data", "tmp", "project"):
        (workspace / name).mkdir()
    (workspace / "project" / "plan.txt").write_text("plan", encoding="utf-8")
    (workspace / "AGENTS.md").write_text("rules", encoding="utf-8")

    payload = api.get(f"{api.base}/files").json()
    by_name = {entry["name"]: entry for entry in payload["entries"]}
    assert set(by_name) == {"sessions", "home", "skills", "data", "tmp", "project", "AGENTS.md"}
    assert by_name["sessions"]["readonly"] and by_name["sessions"]["readonly_reason"] == "managed"
    assert by_name["home"]["readonly"] and by_name["skills"]["readonly"]
    assert not by_name["data"]["readonly"] and not by_name["tmp"]["readonly"]
    assert by_name["AGENTS.md"]["readonly"] and by_name["AGENTS.md"]["readonly_reason"] == "protected"

    nested = api.get(f"{api.base}/files", params={"path": "/project"}).json()
    assert nested["parent"] == "/" and nested["entries"][0]["path"] == "/project/plan.txt"


def test_read_save_conflict_delete_and_download(api):
    workspace = api.workspace_of(MEMBER)
    (workspace / "notes.txt").write_text("one\ntwo\n", encoding="utf-8")

    read = api.get(f"{api.base}/files/content", params={"path": "/notes.txt"}).json()
    assert read["content"] == "one\ntwo" and read["binary"] is False and read["readonly"] is False

    saved = api.put(f"{api.base}/files/content",
                    json={"path": "/notes.txt", "content": "one\ntwo\nthree\n", "revision": read["revision"]})
    assert saved.status_code == 200 and saved.json()["revision"] != read["revision"]
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "one\ntwo\nthree\n"

    stale = api.put(f"{api.base}/files/content",
                    json={"path": "/notes.txt", "content": "stale", "revision": read["revision"]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "workspace_file_conflict"

    downloaded = api.get(f"{api.base}/files/download", params={"path": "/notes.txt"})
    assert downloaded.status_code == 200 and downloaded.content == b"one\ntwo\nthree\n"
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in downloaded.headers["content-disposition"]

    assert api.delete(api.base + "/files", params={"path": "/notes.txt"}).status_code == 204
    assert not (workspace / "notes.txt").exists()
    assert {"workspace_file.saved", "workspace_file.deleted", "workspace_file.downloaded"} <= set(versions(api))


def test_managed_paths_are_readable_but_never_mutable(api):
    workspace = api.workspace_of(MEMBER)
    target = workspace / "sessions" / "s" / "outputs"
    target.mkdir(parents=True)
    (target / "report.txt").write_text("result", encoding="utf-8")
    read = api.get(f"{api.base}/files/content", params={"path": "/sessions/s/outputs/report.txt"}).json()
    assert read["content"] == "result" and read["readonly"] and read["readonly_reason"] == "managed"
    assert api.get(f"{api.base}/files/download", params={"path": "/sessions/s/outputs/report.txt"}).status_code == 200

    saved = api.put(f"{api.base}/files/content",
                    json={"path": "/sessions/s/outputs/report.txt", "content": "x", "revision": read["revision"]})
    assert saved.status_code == 403 and saved.json()["error"]["code"] == "workspace_readonly"
    deleted = api.delete(api.base + "/files", params={"path": "/sessions/s/outputs/report.txt"})
    assert deleted.status_code == 403
    assert (target / "report.txt").read_text(encoding="utf-8") == "result"


def test_paths_cannot_escape_and_binary_files_are_marked(api):
    workspace = api.workspace_of(MEMBER)
    (workspace / "image.bin").write_bytes(b"\x00\x01")
    outside = api.sandbox_root / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    assert api.get(f"{api.base}/files", params={"path": "/../outside.txt"}).status_code == 400
    assert api.get(f"{api.base}/files/content", params={"path": "/../outside.txt"}).status_code == 400
    binary = api.get(f"{api.base}/files/content", params={"path": "/image.bin"}).json()
    assert binary["binary"] is True and binary["content"] == ""


def test_each_member_only_sees_their_own_workspace(api):
    mine = api.workspace_of(MEMBER)
    (mine / "mine.txt").write_text("bob", encoding="utf-8")
    api.as_(OTHER_MEMBER)
    theirs = api.workspace_of(OTHER_MEMBER)
    assert theirs != mine
    assert api.get(f"{api.base}/files").json()["entries"] == []
    (theirs / "theirs.txt").write_text("dave", encoding="utf-8")
    assert [entry["name"] for entry in api.get(f"{api.base}/files").json()["entries"]] == ["theirs.txt"]

    api.as_(STRANGER)
    assert api.get(f"{api.base}/files").status_code == 404


def test_save_requires_a_revision(api):
    workspace = api.workspace_of(MEMBER)
    (workspace / "notes.txt").write_text("one", encoding="utf-8")
    missing = api.put(f"{api.base}/files/content", json={"path": "/notes.txt", "content": "x"})
    assert missing.status_code == 422  # Pydantic requires the field
