"""Unified non-Run background job scheduling, monitoring and role behaviour."""
from __future__ import annotations

import threading
from datetime import timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from nexus_api.dependencies.platform import get_database_session, get_principal
from nexus_api.main import app
from nexus_core.deployment import DeploymentConfigError
from nexus_core.platform import Principal, utc_now
from nexus_platform.jobs import (BackgroundSettings, JobSpec, background_settings, cancel_background_job, claim_next,
                                enqueue, finish, heartbeat, is_cancelled, job_view, request_cancel)
from nexus_platform.persistence.models import BackgroundJobRecord
from nexus_platform.tenants.service import create_tenant

from test_platform import database  # noqa: F401 (pytest fixture)


OWNER = Principal(id="job-owner", issuer="test")
VIEWER = Principal(id="job-viewer", issuer="test")


def _spec(tenant_id: UUID, *, dedupe: str, run_at=None, payload=None) -> JobSpec:
    return JobSpec(kind="test.work", lane="maintenance", tenant_id=tenant_id,
                   payload=payload or {"value": 1}, run_at=run_at or utc_now(),
                   dedupe_key=dedupe, max_attempts=3)


def _aware(value):
    from datetime import timezone
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def test_enqueue_coalesces_an_active_dedupe_key_and_allows_a_new_job_after_terminal(database):
    with database() as db:
        tenant_id = create_tenant(db, OWNER, "Jobs").id

    with database() as db, db.begin():
        first = enqueue(db, _spec(tenant_id, dedupe="document:1", payload={"value": 1}))
        first_id = first.id
    later = utc_now() + timedelta(seconds=5)
    with database() as db, db.begin():
        same = enqueue(db, _spec(tenant_id, dedupe="document:1", run_at=later, payload={"value": 2}))
        assert same.id == first_id
    with database() as db:
        row = db.get(BackgroundJobRecord, first_id)
        assert row.payload == {"value": 2}
        assert _aware(row.run_at) == later

    claimed = claim_next(database, worker_id="worker-a", lane="maintenance", lease_seconds=60, now=later + timedelta(seconds=1))
    assert claimed is not None and claimed.id == first_id and claimed.attempts == 1
    assert finish(database, first_id, "worker-a", "succeeded")
    with database() as db, db.begin():
        replacement = enqueue(db, _spec(tenant_id, dedupe="document:1", payload={"value": 3}))
        assert replacement.id != first_id


def test_claim_heartbeat_and_expired_lease_recovery(database):
    with database() as db:
        tenant_id = create_tenant(db, OWNER, "Leases").id
    with database() as db, db.begin():
        job_id = enqueue(db, _spec(tenant_id, dedupe="lease:1")).id
    now = utc_now()
    claimed = claim_next(database, worker_id="worker-a", lane="maintenance", lease_seconds=60, now=now)
    assert claimed is not None and claimed.attempts == 1
    assert not heartbeat(database, job_id, "worker-b", 60, now=now + timedelta(seconds=10))
    assert heartbeat(database, job_id, "worker-a", 60, now=now + timedelta(seconds=10))

    recovered = claim_next(database, worker_id="worker-b", lane="maintenance", lease_seconds=60,
                           now=now + timedelta(seconds=71))
    assert recovered is not None and recovered.id == job_id and recovered.attempts == 2
    with database() as db:
        row = db.get(BackgroundJobRecord, job_id)
        assert row.lease_owner == "worker-b"


def test_cancel_pending_and_running_jobs(database):
    with database() as db:
        tenant_id = create_tenant(db, OWNER, "Cancellation").id
    with database() as db, db.begin():
        pending_id = enqueue(db, _spec(tenant_id, dedupe="cancel:pending")).id
    with database() as db, db.begin():
        row = request_cancel(db, tenant_id, pending_id)
        assert row.state == "cancelled" and row.cancellation_requested_at is not None
    assert claim_next(database, worker_id="worker", lane="maintenance", lease_seconds=60) is None

    with database() as db, db.begin():
        running_id = enqueue(db, _spec(tenant_id, dedupe="cancel:running")).id
    claimed = claim_next(database, worker_id="worker", lane="maintenance", lease_seconds=60)
    assert claimed is not None and claimed.id == running_id
    with database() as db, db.begin():
        row = request_cancel(db, tenant_id, running_id)
        assert row.state == "running" and row.cancellation_requested_at is not None
    assert is_cancelled(database, running_id)
    assert finish(database, running_id, "worker", "cancelled")


def test_job_view_redacts_credentials_from_payload_and_errors(database):
    with database() as db:
        tenant_id = create_tenant(db, OWNER, "Redaction").id
    with database() as db, db.begin():
        row = enqueue(db, _spec(tenant_id, dedupe="redact:1", payload={
            "document_id": "doc-1", "api_key": "top-secret", "nested": {"access_token": "also-secret"}}))
        row.last_error = "request failed: Authorization: Bearer abcdefghijk api_key=sk-live-secret password=hunter2"
        row.state, row.finished_at = "failed", utc_now()
        view = job_view(row, detail=True)
    assert view["payload"] == {"document_id": "doc-1", "api_key": "***", "nested": {"access_token": "***"}}
    assert "abcdefghijk" not in view["last_error"]
    assert "sk-live-secret" not in view["last_error"]
    assert "hunter2" not in view["last_error"]


def test_background_settings_reads_lanes_and_legacy_knowledge_fallback(tmp_path):
    path = tmp_path / "nexus.toml"
    path.write_text(
        "[background]\nknowledge_concurrency = 3\ngraph_concurrency = 2\nlease_seconds = 90\nheartbeat_seconds = 30\n",
        encoding="utf-8",
    )
    settings = background_settings(path)
    assert (settings.knowledge_concurrency, settings.graph_concurrency) == (3, 2)
    assert settings.lease_seconds == 90 and settings.heartbeat_seconds == 30

    path.write_text("[knowledge]\nindex_concurrency = 4\n", encoding="utf-8")
    assert background_settings(path).knowledge_concurrency == 4
    path.write_text(
        "[knowledge]\nindex_concurrency = 4\n[background]\nknowledge_concurrency = 1\nheartbeat_seconds = 60\nlease_seconds = 30\n",
        encoding="utf-8",
    )
    with pytest.raises(DeploymentConfigError):
        background_settings(path)


def test_background_once_does_not_claim_a_run(monkeypatch):
    import nexus_worker.__main__ as worker
    import nexus_worker.background as background

    calls: list[str] = []
    monkeypatch.setattr(worker, "run_once", lambda *args, **kwargs: calls.append("run") or True)
    monkeypatch.setattr(background, "run_once", lambda *args, **kwargs: calls.append("background") or True)
    worker.run_loop(None, "worker", threading.Event(), epoch=1, watchdog=None, once=True,
                    run_enabled=False, background=True, background_settings=BackgroundSettings())
    assert calls == ["background"]


def test_background_once_runs_even_when_a_run_is_available(monkeypatch):
    import nexus_worker.__main__ as worker
    import nexus_worker.background as background

    calls: list[str] = []
    monkeypatch.setattr(worker, "run_once", lambda *args, **kwargs: calls.append("run") or True)
    monkeypatch.setattr(background, "run_once", lambda *args, **kwargs: calls.append("background") or False)
    worker.run_loop(None, "worker", threading.Event(), epoch=1, watchdog=None, once=True,
                    run_enabled=True, background=True, background_settings=BackgroundSettings())
    assert calls == ["run", "background"]


def test_job_admin_api_lists_details_cancels_and_rejects_non_admin(database):
    app.state.session_factory = database
    current = {"principal": OWNER}

    def override_db():
        with database() as db:
            yield db

    app.dependency_overrides[get_database_session] = override_db
    app.dependency_overrides[get_principal] = lambda: current["principal"]
    try:
        with TestClient(app) as client:
            tenant_id = client.post("/api/v1/tenants", json={"name": "Job API"}).json()["id"]
            with database() as db, db.begin():
                job_id = enqueue(db, _spec(UUID(tenant_id), dedupe="api:1", payload={
                    "document_id": "doc-1", "client_secret": "hidden"})).id

            listed = client.get(f"/api/v1/tenants/{tenant_id}/admin/jobs", params={"lane": "maintenance"})
            assert listed.status_code == 200, listed.text
            assert listed.json()["total"] == 1
            assert listed.json()["items"][0]["id"] == str(job_id)

            detail = client.get(f"/api/v1/tenants/{tenant_id}/admin/jobs/{job_id}")
            assert detail.status_code == 200, detail.text
            assert detail.json()["job"]["payload"]["client_secret"] == "***"

            added = client.post(f"/api/v1/tenants/{tenant_id}/members",
                                json={"issuer": "test", "subject": VIEWER.id, "role": "contributor"})
            assert added.status_code == 201, added.text
            current["principal"] = VIEWER
            denied = client.get(f"/api/v1/tenants/{tenant_id}/admin/jobs")
            assert denied.status_code == 403

            current["principal"] = OWNER
            cancelled = client.post(f"/api/v1/tenants/{tenant_id}/admin/jobs/{job_id}/cancel")
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["job"]["state"] == "cancelled"
    finally:
        app.dependency_overrides.clear()
        app.state.session_factory = None
