import logging
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from fastapi.exceptions import RequestValidationError

from nexus_api.http.platform import router as platform_router
from nexus_api.http.skills import router as skills_router
from nexus_api.http.orgs import router as orgs_router
from nexus_api.http.memberships import router as memberships_router
from nexus_api.http.shared_spaces import router as shared_spaces_router
from nexus_api.http.agent_shares import router as agent_shares_router
from nexus_platform.errors import PlatformError
from nexus_core.sandbox import SandboxError
from nexus_platform.schedule.rules import ScheduleError
from nexus_knowledge.capabilities import CapabilityPlanned
from nexus_platform.configuration import DatabaseConfigurationError
from nexus_platform.bootstrap import ensure_default_enterprise
from nexus_platform.persistence.database import create_database_engine, session_factory

logger = logging.getLogger("nexus_api.startup")


def ensure_default_space() -> None:
    """Create the default enterprise space and owner account if missing. Never stops the API from starting."""
    try:
        engine = create_database_engine()
    except DatabaseConfigurationError as exc:
        logger.warning("Default space bootstrap skipped: %s", exc)
        return
    try:
        with session_factory(engine)() as db:
            result = ensure_default_enterprise(db)
        logger.info("Default space bootstrap: space=%s owner=%s created_space=%s created_owner=%s granted_membership=%s",
                    result.space_id, result.owner_id, result.created_space, result.created_owner,
                    result.granted_membership)
    except SQLAlchemyError as exc:
        logger.warning("Default space bootstrap skipped; apply migrations first: %s", exc)
    except Exception:
        logger.exception("Default space bootstrap failed")
    finally:
        engine.dispose()


def ensure_system_space() -> None:
    """Create the system space and register builtin tools under it. Never stops the API from starting."""
    try:
        engine = create_database_engine()
    except DatabaseConfigurationError as exc:
        logger.warning("System space bootstrap skipped: %s", exc)
        return
    try:
        from nexus_platform.system import ensure_system_resources
        with session_factory(engine)() as db:
            created = ensure_system_resources(db)
        logger.info("System space ready; newly registered builtin tools: %s", created)
    except SQLAlchemyError as exc:
        logger.warning("System space bootstrap skipped; apply migrations first: %s", exc)
    except Exception:
        logger.exception("System space bootstrap failed")
    finally:
        engine.dispose()


def install_knowledge_embedder() -> None:
    """Let the retrieval test embed queries with the searcher's own key (openspec 2026-11-06-knowledge-base)."""
    from nexus_platform.knowledge.embedding import set_embedder_factory
    from nexus_worker.knowledge_index import knowledge_embedder
    set_embedder_factory(knowledge_embedder)
    from nexus_platform.knowledge.rerank import set_reranker_factory
    from nexus_worker.knowledge_index import knowledge_reranker
    set_reranker_factory(knowledge_reranker)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from nexus_platform.persistence.database import create_database_engine, session_factory
    from nexus_platform.runs.bus import deployment_settings, install_channels, reset_channels, run_event_settings
    # Read first: an invalid [deployment] or [run_events] stops start-up instead of changing behaviour silently.
    deployment, events = deployment_settings(), run_event_settings()
    from nexus_platform.runs.worker_settings import api_settings, worker_settings
    api, worker = api_settings(), worker_settings()
    # Synchronous endpoints run on this pool; each holds a database connection, so the engine below has one per thread.
    import anyio.to_thread
    anyio.to_thread.current_default_thread_limiter().total_tokens = api.threads
    ensure_default_space()
    ensure_system_space()
    install_knowledge_embedder()
    workers = worker_engine = None
    if deployment.mode == "embedded" or events.backend != "database":
        # Publishing from this process (events, cancel wake-ups) needs the channels installed here; the
        # database backend publishes nothing, so a plain split deployment skips this.
        engine = create_database_engine(pool_size=api.pool_size)
        factory = session_factory(engine)
        _app.state.database_engine, _app.state.session_factory = engine, factory
        _app.state.run_channels = install_channels(factory, events)
        if deployment.mode == "embedded":
            from nexus_worker.embedded import EmbeddedWorkers
            # The worker gets an engine of its own: a burst of API requests must not starve a Run's heartbeat.
            worker_engine = create_database_engine(pool_size=worker.pool_size)
            runs = worker.effective_runs(str(worker_engine.url))
            workers = EmbeddedWorkers(session_factory(worker_engine), deployment, worker, max_runs=runs)
            workers.start()
    async with mcp_endpoint_app.router.lifespan_context(mcp_endpoint_app):
        try:
            yield
        finally:
            if workers is not None:
                await asyncio.to_thread(workers.stop)
                worker_engine.dispose()
            reset_channels()


app = FastAPI(title="Hyoga Nexus", version="0.1.0", lifespan=lifespan)

from nexus_api.security import DevelopmentLoopbackGuard  # noqa: E402
from nexus_api.http.admin_routes import add_tenant_admin_aliases  # noqa: E402
app.add_middleware(DevelopmentLoopbackGuard)
app.include_router(platform_router)
app.include_router(skills_router)
app.include_router(orgs_router)
app.include_router(memberships_router)
app.include_router(shared_spaces_router)
app.include_router(agent_shares_router)
from nexus_api.http.agent_editor import router as agent_editor_router
app.include_router(agent_editor_router)
from nexus_api.http.sandboxes import router as sandboxes_router
app.include_router(sandboxes_router)
from nexus_api.http.model_settings import router as model_settings_router
app.include_router(model_settings_router)
from nexus_api.http.native import router as native_router
app.include_router(native_router)
from nexus_api.http.roles import router as roles_router
app.include_router(roles_router)
from nexus_api.http.auth import router as auth_router
app.include_router(auth_router)
from nexus_api.http.knowledge import (router as knowledge_router, admin_router as knowledge_admin_router,
                                      global_router as knowledge_global_router)
app.include_router(knowledge_router)
app.include_router(knowledge_admin_router)
app.include_router(knowledge_global_router)
from nexus_api.http.knowledge_wiki import router as knowledge_wiki_router
app.include_router(knowledge_wiki_router)
from nexus_api.http.admin_resources import router as admin_resources_router
app.include_router(admin_resources_router)
from nexus_api.http.runtime_settings import space_router as space_runtime_settings_router
app.include_router(space_runtime_settings_router)

from nexus_api.http.wecom_apps import admin_router as wecom_admin_router, public_router as wecom_public_router
app.include_router(wecom_admin_router)
app.include_router(wecom_public_router)
from nexus_api.http.channels import router as channels_router
app.include_router(channels_router)
from nexus_api.http.audiences import router as audiences_router
app.include_router(audiences_router)
from nexus_api.http.usage import router as usage_router
app.include_router(usage_router)
from nexus_api.http.governance import router as governance_router
app.include_router(governance_router)
from nexus_api.http.mcp import router as mcp_router
app.include_router(mcp_router)
from nexus_api.http.schedules import router as schedules_router, webhooks_router as automation_webhooks_router
app.include_router(schedules_router)
app.include_router(automation_webhooks_router)
from nexus_api.http.notifications import router as notifications_router
app.include_router(notifications_router)
from nexus_api.http.artifacts import router as artifacts_router
app.include_router(artifacts_router)
from nexus_api.http.workspace_files import router as workspace_files_router
app.include_router(workspace_files_router)
from nexus_api.http.jobs import router as jobs_router
app.include_router(jobs_router)
add_tenant_admin_aliases(
    app,
    "/api/v1/tenants/{tenant_id}/knowledge",
    "/api/v1/tenants/{tenant_id}/admin/knowledge",
)
add_tenant_admin_aliases(
    app,
    "/api/v1/tenants/{tenant_id}/agents",
    "/api/v1/tenants/{tenant_id}/admin/agents",
)
add_tenant_admin_aliases(
    app,
    "/api/v1/tenants/{tenant_id}/agent-tools",
    "/api/v1/tenants/{tenant_id}/admin/agent-tools",
)
add_tenant_admin_aliases(
    app,
    "/api/v1/tenants/{tenant_id}/tools",
    "/api/v1/tenants/{tenant_id}/admin/tools",
)
add_tenant_admin_aliases(
    app,
    "/api/v1/tenants/{tenant_id}/builtin-disabled",
    "/api/v1/tenants/{tenant_id}/admin/builtin-disabled",
)
# Stateless outbound MCP endpoint: bearer-token auth (endpoint long-lived token) runs ahead of the
# global session Auth, so external MCP clients reach the read-only tool face without a user session.
from nexus_platform.mcp.http import endpoint_app  # noqa: E402


def mcp_session_factory():
    """The API's session factory for the endpoint middleware, created lazily like `get_database_session`."""
    factory = getattr(app.state, "session_factory", None)
    if factory is None:
        from nexus_platform.persistence.database import create_database_engine, session_factory
        from nexus_platform.runs.worker_settings import api_settings
        engine = create_database_engine(pool_size=api_settings().pool_size)
        factory = session_factory(engine)
        app.state.database_engine = engine
        app.state.session_factory = factory
    return factory


mcp_endpoint_app = endpoint_app(mcp_session_factory)
app.mount("/mcp", mcp_endpoint_app)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(PlatformError)
async def platform_error_handler(request: Request, exc: PlatformError):
    error = {"code": exc.code, "message": str(exc), "request_id": request.state.request_id}
    if exc.details:
        error["details"] = exc.details
    return JSONResponse(status_code=exc.status_code, content={"error": error})


_SANDBOX_ERROR_STATUS = {
    'workspace_path_invalid': 400, 'sandbox_path_invalid': 400,
    'workspace_not_a_directory': 400, 'workspace_is_a_directory': 400,
    'workspace_not_found': 404, 'sandbox_not_found': 404,
    'workspace_readonly': 403,
    'workspace_file_conflict': 409, 'workspace_directory_not_empty': 409, 'workspace_revision_required': 428,
    'workspace_file_too_large': 413, 'workspace_write_too_large': 413, 'workspace_quota_exceeded': 413,
}


@app.exception_handler(SandboxError)
async def sandbox_error_handler(request: Request, exc: SandboxError):
    """Stable sandbox/workspace codes, with an explicit status instead of a generic 500."""
    status = _SANDBOX_ERROR_STATUS.get(exc.code, 400)
    error = {"code": exc.code, "message": exc.detail or exc.code, "request_id": request.state.request_id}
    return JSONResponse(status_code=status, content={"error": error})


@app.exception_handler(CapabilityPlanned)
async def capability_planned_handler(request: Request, exc: CapabilityPlanned):
    # A write chose a cataloged knowledge feature that is not implemented yet (openspec 2026-11-06-knowledge-base).
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "capability_planned", "message": str(exc),
                            "details": {"group": exc.item.group, "key": exc.item.key, "stage": exc.item.stage},
                            "request_id": request.state.request_id}},
    )


_SCHEDULE_STATUS = {'schedule_not_found': 404, 'schedule_forbidden': 403, 'schedule_limit_reached': 409,
                    'schedule_run_too_soon': 429, 'schedule_agent_not_found': 404}


@app.exception_handler(ScheduleError)
async def schedule_error_handler(request: Request, exc: ScheduleError):
    # Scheduled-task rules (openspec 2026-11-07-tool-expansion 8.2a): stable codes, 4xx by kind, 422 for bad input.
    error = {"code": exc.code, "message": exc.detail or exc.code, "request_id": request.state.request_id}
    return JSONResponse(status_code=_SCHEDULE_STATUS.get(exc.code, 422), content={"error": error})


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "invalid_request", "message": str(exc), "request_id": request.state.request_id}},
    )


@app.exception_handler(HTTPException)
async def http_error_handler(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else "Request could not be completed"
    codes = {401: "unauthorized", 403: "forbidden", 404: "not_found", 503: "service_unavailable"}
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": codes.get(exc.status_code, "http_error"), "message": detail,
                            "request_id": request.state.request_id}},
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def request_validation_error_handler(request: Request, exc: RequestValidationError):
    issues = [
        {"location": [str(part) for part in error.get("loc", ())], "message": error.get("msg", "Invalid value")}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "invalid_request", "message": "Request validation failed",
                            "issues": issues, "request_id": request.state.request_id}},
    )


@app.exception_handler(IntegrityError)
async def integrity_error_handler(request: Request, exc: IntegrityError):
    return JSONResponse(
        status_code=409,
        content={"error": {"code": "constraint_conflict", "message": "The requested change conflicts with stored data",
                            "request_id": request.state.request_id}},
    )


@app.exception_handler(SQLAlchemyError)
async def database_error_handler(request: Request, exc: SQLAlchemyError):
    return JSONResponse(
        status_code=503,
        content={"error": {"code": "database_unavailable", "message": "Platform storage is unavailable",
                            "request_id": request.state.request_id}},
    )

@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "hyoga-nexus"}


@app.get("/api/v1/ready")
def ready():
    from sqlalchemy import text

    engine = getattr(app.state, "database_engine", None)
    if engine is None:
        try:
            engine = create_database_engine()
        except DatabaseConfigurationError:
            return JSONResponse(status_code=503, content={"status": "not_ready", "reason": "database_not_configured"})
        app.state.database_engine = engine
        app.state.session_factory = session_factory(engine)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(status_code=503, content={"status": "not_ready", "reason": "database_unavailable"})
    body = {"status": "ready", "database": "ok"}
    held = getattr(app.state, "run_channels", None)
    if held is not None and held.bus.name != "database":
        # A bus outage degrades live streaming (viewers fall back to the database) but does not stop Runs,
        # so it is reported, not treated as not-ready.
        body["run_event_bus"] = "ok" if held.bus.ping() else "degraded"
    return body

@app.get("/api/v1/capabilities")
def capabilities():
    return {
        "runtimes": [{"name": "自研 Native", "status": "requires_configuration"},
                     {"name": "Codex", "status": "requires_configuration"},
                     *[{"name": name, "status": "planned"} for name in ["Claude Code", "DeepSeek Harness"]]],
        "channels": [{"name": "Web", "status": "available"},
                     *[{"name": name, "status": "planned"} for name in ["企业微信", "微信", "QQ"]]],
        "applications": [{"name": "观澜 Guanlan", "status": "planned"}],
    }


@app.get("/api/v1/runtime-capabilities")
def runtime_capabilities():
    from nexus_core.deployment import DeploymentConfigError
    from nexus_platform.configuration import CodexSettings, codex_settings
    from nexus_runtimes.adapters.codex import probe_codex_cli_sync
    from nexus_runtimes.capabilities import CODEX_SUPPORTED_PLATFORM_TOOLS, NATIVE_CAPABILITY_MATRIX

    try:
        codex_cfg = codex_settings()
    except DeploymentConfigError:
        codex_cfg = CodexSettings(enabled=False)
    probe = probe_codex_cli_sync(codex_cfg.codex_bin)
    codex_matrix = probe.capabilities(mcp_bridge_configured=codex_cfg.enabled, steer_verified=codex_cfg.steer)

    return {
        "native": {
            "status": "implemented",
            "configuration_required": True,
            "model_protocols": ["openai_chat_completions", "openai_responses", "anthropic_messages"],
            "streaming": True,
            "sequential_tools": True,
            "waiting_input": True,
            "cancellation": True,
            "working_checkpoint": True,
            "memory_drafts": True,
            "tools": ["ask_user", "save_checkpoint", "propose_memory_draft"],
            "capability_matrix": NATIVE_CAPABILITY_MATRIX.to_dict(),
        },
        "codex": {
            "status": "implemented",
            "enabled": codex_cfg.enabled,
            "configuration_required": True,
            "cli_available": probe.available,
            "model_protocols": ["openai_chat_completions", "openai_responses", "anthropic_messages"],
            "cli_version": probe.version_text,
            "cli_version_supported": probe.version_supported,
            "reason": probe.reason,
            "sandbox_mode": "workspace-write",
            "mcp_bridge_tools": sorted(CODEX_SUPPORTED_PLATFORM_TOOLS),
            "capability_matrix": codex_matrix.to_dict(),
        },
        "sandbox": {
            "status": "unavailable",
            "reason": "isolated_backend_not_configured",
            "code_execution": False,
            "shell": False,
            "host_files": False,
            "arbitrary_network": False,
            "file_artifacts": False,
        },
    }
