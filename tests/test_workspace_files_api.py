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


def test_listing_migrates_legacy_runtime_and_hides_runtime_dirs(api):
    workspace = api.workspace_of(MEMBER)
    for name in ("sessions", "home", "skills", "data", "tmp", "project"):
        (workspace / name).mkdir()
    (workspace / "project" / "plan.txt").write_text("plan", encoding="utf-8")
    (workspace / "AGENTS.md").write_text("rules", encoding="utf-8")

    payload = api.get(f"{api.base}/files").json()
    by_name = {entry["name"]: entry for entry in payload["entries"]}
    assert set(by_name) == {"data", "projects", "AGENTS.md"}
    assert not by_name["data"]["readonly"] and not by_name["projects"]["readonly"]
    assert not by_name["AGENTS.md"]["readonly"] and by_name["AGENTS.md"]["readonly_reason"] is None

    # Legacy runtime directories were safely moved into sibling runtime/.
    runtime_dir = workspace.parent / "runtime"
    for name in ("sessions", "home", "skills", "tmp"):
        assert (runtime_dir / name).is_dir()
        assert not (workspace / name).exists()

    nested = api.get(f"{api.base}/files", params={"path": "/projects"}).json()
    assert nested["parent"] == "/" and nested["entries"][0]["path"] == "/projects/plan.txt"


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


def test_managed_paths_cannot_be_written_or_deleted(api):
    workspace = api.workspace_of(MEMBER)
    # Pre-create runtime/sessions so legacy workspace/sessions stays in place and is still blocked.
    (workspace.parent / "runtime" / "sessions").mkdir(parents=True, exist_ok=True)
    target = workspace / "sessions" / "s" / "outputs"
    target.mkdir(parents=True)
    (target / "report.txt").write_text("result", encoding="utf-8")
    assert api.get(f"{api.base}/files", params={"path": "/sessions"}).status_code == 404
    assert api.get(f"{api.base}/files/download", params={"path": "/sessions/s/outputs/report.txt"}).status_code == 404

    saved = api.put(f"{api.base}/files/content",
                    json={"path": "/sessions/s/outputs/report.txt", "content": "x", "revision": "1:6"})
    assert saved.status_code == 403 and saved.json()["error"]["code"] == "workspace_readonly"
    deleted = api.delete(api.base + "/files", params={"path": "/sessions/s/outputs/report.txt"})
    assert deleted.status_code == 403
    assert (target / "report.txt").read_text(encoding="utf-8") == "result"


def test_empty_directory_delete_and_non_empty_conflict(api):
    assert api.post(f"{api.base}/files/actions", json={"action": "mkdir", "path": "/temp_dir"}).status_code == 200
    assert api.delete(f"{api.base}/files", params={"path": "/temp_dir"}).status_code == 204

    assert api.post(f"{api.base}/files/actions", json={"action": "mkdir", "path": "/busy_dir"}).status_code == 200
    assert api.post(f"{api.base}/files/actions", json={"action": "create", "path": "/busy_dir/a.txt"}).status_code == 200
    conflict = api.delete(f"{api.base}/files", params={"path": "/busy_dir"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "workspace_directory_not_empty"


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


def test_personal_upload_organization_and_favorites(api):
    url = api.base + "/files"
    upload = api.post(url + "/upload", params={"path": "/uploads/a.txt"}, files={"file": ("a.txt", b"abc")})
    assert upload.status_code == 200, upload.text
    rev = upload.json()["revision"]
    def action(action, path, **extra):
        return api.post(url + "/actions", json=dict(action=action, path=path, **extra))
    assert action("mkdir", "/projects/X").is_success
    assert action("favorite", "/uploads/a.txt").json()["favorite"]
    assert action("copy", "/home/x", source="/uploads/a.txt", revision=rev).status_code == 403
    assert action("move", "/projects/X/a.txt", source="/uploads/a.txt", revision="old").status_code == 409
    assert action("move", "/projects/X/a.txt", source="/uploads/a.txt", revision=rev).is_success
    assert action("create", "/projects/X/a.txt").status_code == 409
    assert action("copy", "/files/b.txt", source="/projects/X/a.txt", revision=rev).is_success
    assert api.get(url + "/download", params={"path": "/files/b.txt"}).content == b"abc"
    overview = api.base + "/overview?category="
    assert api.get(overview + "favorites").json()["entries"][0]["path"] == "/projects/X/a.txt"
    assert len(api.get(overview + "search&q=.txt").json()["entries"]) == 2
    assert api.get(overview + "usage").json()["used"] == 6
    api.as_(OTHER_MEMBER)
    assert api.get(overview + "favorites").json()["entries"] == []
    assert api.get(overview + "recent").json()["entries"] == []


def test_organize_blocks_aliases_and_traversal(api):
    root = api.workspace_of(MEMBER)
    (root.parent / "runtime" / "home").mkdir(parents=True, exist_ok=True)
    (root / "home").mkdir()
    (root / "alias").symlink_to(root / "home", target_is_directory=True)
    for path in ("/alias/x", "/x/../oops", "/skills/notes", "/sessions/a/x"):
        assert api.post(api.base + "/files/actions", json={"action": "create", "path": path}).status_code in (400, 403)
    assert not (root / "home/x").exists()
    # Owner can create and edit AGENTS.md inside their own workspace.
    created = api.post(api.base + "/files/actions", json={"action": "create", "path": "/AGENTS.md"})
    assert created.status_code == 200


def test_my_skill_files_readonly_endpoint(api):
    from nexus_core.platform import new_id, utc_now
    from nexus_platform.persistence.models import (
        AgentRecord, SkillRecord, SkillVersionFileRecord, SkillVersionRecord,
    )
    now = utc_now()
    with api.factory() as db, db.begin():
        user = resolve_user(db, MEMBER)
        agent = db.query(AgentRecord).filter_by(tenant_id=api.tenant_id).first()
        assert agent is not None
        agent_name = agent.name
        skill = SkillRecord(
            id=new_id(), tenant_id=api.tenant_id, agent_id=agent.id, name="stock-check",
            source="private", owner_user_id=user.id, created_by=user.id, created_at=now,
        )
        db.add(skill)
        db.flush()
        version = SkillVersionRecord(
            id=new_id(), skill_id=skill.id, tenant_id=api.tenant_id, version=1, content_hash="h1",
            description="Check stocks", skill_md="---\nname: stock-check\n---\nBody", body="Body",
            tools=[], trust="user", scan={"verdict": "clean"},
            build_state="failed", build_error="missing package foo",
            created_by=user.id, created_at=now,
        )
        db.add(version)
        db.flush()
        db.add(SkillVersionFileRecord(version_id=version.id, path="scripts/run.py", content="print('ok')\n"))
        skill_id = skill.id

    res = api.get(f"/api/v1/tenants/{api.tenant_id}/my-skills/{skill_id}/files")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["name"] == "stock-check"
    assert body["agent_name"] == agent_name
    assert body["version"] == 1
    assert body["build_state"] == "failed"
    assert body["build_error"] == "missing package foo"
    assert "Body" in body["skill_md"]
    assert body["files"] == {"scripts/run.py": "print('ok')\n"}

    api.as_(OTHER_MEMBER)
    assert api.get(f"/api/v1/tenants/{api.tenant_id}/my-skills/{skill_id}/files").status_code == 404


def test_reference_reader_allows_live_edit_for_workspace_files(api):
    from nexus_worker.file_references import ReferenceReader
    root = api.workspace_of(MEMBER)
    target = root / "projects" / "app.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("v1\n", encoding="utf-8")
    with api.factory() as db:
        user = resolve_user(db, MEMBER)
        user_id = user.id
    ctx = SimpleNamespace(
        principal=MEMBER,
        principal_id=user_id,
        tenant_id=api.tenant_id,
        file_refs=({"name": "app.py", "path": "/projects/app.py", "revision": "1:3", "virtual": "/workspace/projects/app.py"},),
    )
    reader = ReferenceReader(api.factory, ctx, root)
    reader.check()
    # Modifying the file in-turn must NOT cause ReferenceReader to block read_file with a stale revision error.
    target.write_text("v2\n", encoding="utf-8")
    assert reader.read("/workspace/projects/app.py", 1, 50) is None


def test_upload_auto_rename_and_explicit_conflict_semantics(api):
    url = api.base + "/files/upload"
    first = api.post(url, params={"path": "/uploads/report.pdf"}, files={"file": ("report.pdf", b"v1")})
    assert first.status_code == 200, first.text
    assert first.json()["path"] == "/uploads/report.pdf"

    # Explicit upload without auto_rename keeps 409 workspace_file_conflict.
    conflict = api.post(url, params={"path": "/uploads/report.pdf"}, files={"file": ("report.pdf", b"v2")})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "workspace_file_conflict"
    assert api.get(api.base + "/files/download", params={"path": "/uploads/report.pdf"}).content == b"v1"

    # auto_rename=true creates incremental non-colliding filenames under the lease.
    second = api.post(
        url,
        params={"path": "/uploads/report.pdf", "auto_rename": "true"},
        files={"file": ("report.pdf", b"v2")},
    )
    assert second.status_code == 200, second.text
    assert second.json()["path"] == "/uploads/report (1).pdf"
    assert second.json()["name"] == "report (1).pdf"
    assert second.json()["size"] == 2

    third = api.post(
        url,
        params={"path": "/uploads/report.pdf", "auto_rename": "true"},
        files={"file": ("report.pdf", b"v3")},
    )
    assert third.status_code == 200, third.text
    assert third.json()["path"] == "/uploads/report (2).pdf"

    # Original file stays untouched; renamed files keep their own bytes.
    assert api.get(api.base + "/files/download", params={"path": "/uploads/report.pdf"}).content == b"v1"
    assert api.get(api.base + "/files/download", params={"path": "/uploads/report (1).pdf"}).content == b"v2"
    assert api.get(api.base + "/files/download", params={"path": "/uploads/report (2).pdf"}).content == b"v3"

    # Extensionless files also rename cleanly.
    r1 = api.post(url, params={"path": "/uploads/README", "auto_rename": "true"}, files={"file": ("README", b"a")})
    r2 = api.post(url, params={"path": "/uploads/README", "auto_rename": "true"}, files={"file": ("README", b"b")})
    assert r1.status_code == 200 and r1.json()["path"] == "/uploads/README"
    assert r2.status_code == 200 and r2.json()["path"] == "/uploads/README (1)"

    # Managed paths and traversal are still rejected with auto_rename=true.
    assert api.post(
        url, params={"path": "/sessions/evil.txt", "auto_rename": "true"}, files={"file": ("evil.txt", b"x")}
    ).status_code == 403
    assert api.post(
        url, params={"path": "/../evil.txt", "auto_rename": "true"}, files={"file": ("evil.txt", b"x")}
    ).status_code == 400

    # Audit log records the final persisted renamed paths.
    with api.factory() as db:
        upload_paths = [
            row.metadata_json.get("path")
            for row in db.query(AuditRecord).filter(AuditRecord.action == "workspace_file.upload").all()
        ]
    assert "/uploads/report (1).pdf" in upload_paths
    assert "/uploads/report (2).pdf" in upload_paths


def test_upload_auto_rename_concurrent_under_lease(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from nexus_sandbox import leases
    from nexus_sandbox.workspace_browser import WorkspaceBrowser

    root = tmp_path / "workspace"
    root.mkdir()
    lock = (tmp_path, leases.session_name("t1", "user-u1"))

    def upload_one(idx: int) -> str:
        browser = WorkspaceBrowser(root, quota_bytes=1024 * 1024, mutation_lock=lock)
        final_path, _ = browser.create_with_path("/uploads/same.txt", data=f"body-{idx}".encode(), auto_rename=True)
        return final_path

    with ThreadPoolExecutor(max_workers=6) as pool:
        paths = list(pool.map(upload_one, range(12)))

    assert len(set(paths)) == 12
    assert "/uploads/same.txt" in paths
    assert "/uploads/same (11).txt" in paths
