"""同源个人工作台。浏览器与 MCP 分别使用不同用途的短期凭据。"""

from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import FastMCP
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from . import jobs, market, schedules, service, sync
from .background import background
from .collection import query
from .collection.catalog import Selection, approved
from .config import Settings


class Login(BaseModel):
    password: SecretStr = Field(max_length=256)


class Credential(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    value: SecretStr = Field(min_length=1, max_length=4096)


class SchedulePreviewRequest(BaseModel):
    schedule_type: Literal["daily", "interval", "cron"]
    schedule_config: dict[str, Any]


class ScheduleUpdateRequest(BaseModel):
    collection: Selection | None = None
    requests_per_minute: int | None = Field(None, strict=True, ge=6, le=200)
    scope: service.TaskScope | None = None
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=256)
    enabled: bool | None = None
    schedule_type: Literal["daily", "interval", "cron"] | None = None
    schedule_config: dict[str, Any] | None = None


def create_service() -> FastAPI:
    """serve 专用工厂，按环境配置启用后台组件。"""
    return create_app(embedded=True)


def create_app(settings: Settings | None = None, *, embedded: bool = False) -> FastAPI:
    """构建独立 API，挂载受服务令牌保护的无状态 Streamable HTTP 探针。"""
    cfg = settings or Settings()
    mcp = FastMCP("guanlan", stateless_http=True, json_response=True)
    mcp.tool(name="get_capabilities")(service.capabilities)
    transport = mcp.streamable_http_app()
    if cfg.master_key and cfg.master_key.get_secret_value():
        Fernet(cfg.master_key.get_secret_value())  # 启动时校验部署密钥格式

    @asynccontextmanager
    async def lifespan(_):
        async with mcp.session_manager.run(), background(cfg, embedded) as states:
            app.state.background = states
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)

    def probe(token: str) -> bool:
        with cfg.db() as db:
            return service.authorized(db, token, "probe")

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        trace = uuid4().hex
        if request.url.path.startswith("/mcp"):
            auth = request.headers.get("authorization", "")
            if not auth.startswith("Bearer ") or not await run_in_threadpool(
                probe, auth[7:]
            ):
                return JSONResponse(
                    {"detail": "invalid_token", "request_id": trace}, 401
                )
        elif (
            request.method not in {"GET", "HEAD"}
            and request.headers.get("x-guanlan") != "1"
        ):
            return JSONResponse({"detail": "csrf", "request_id": trace}, 403)
        response = await call_next(request)
        response.headers["X-Request-Id"] = trace
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(_, exc):
        return JSONResponse({"detail": "invalid_input"}, 422)

    def session(request: Request):
        with cfg.db() as db:
            if not service.authorized(
                db, request.cookies.get("guanlan", ""), "browser"
            ):
                raise HTTPException(401, "login_required")
            yield db

    authenticated = Depends(session, scope="function")

    @app.get("/health")
    def health():
        with cfg.db() as db:
            db.execute("SELECT 1 FROM owner_account")
        return (
            {"status": "ok", "background": app.state.background}
            if embedded
            else {"status": "ok"}
        )

    @app.post("/api/v1/login")
    def login(data: Login, response: Response):
        with cfg.db() as db:
            token = service.login(db, data.password.get_secret_value())
        if not token:
            raise HTTPException(401, "invalid_login")
        response.set_cookie(
            "guanlan",
            token,
            httponly=True,
            samesite="strict",
            secure=cfg.secure_cookie,
            max_age=43200,
        )
        return {"ok": True}

    @app.post("/api/v1/logout")
    def logout(request: Request, response: Response, db: Connection = authenticated):
        db.execute(
            "DELETE FROM access_key WHERE digest=%s",
            (service.digest(request.cookies["guanlan"]),),
        )
        service.audit(db, "logout")
        response.delete_cookie("guanlan")
        return {"ok": True}

    @app.get("/api/v1/capabilities")
    def capabilities(db: Connection = authenticated):
        return service.capabilities()

    @app.get("/api/v1/workspace")
    def workspace(db: Connection = authenticated):
        return {
            "pools": db.execute("SELECT * FROM pool ORDER BY id DESC").fetchall(),
            "jobs": db.execute(
                """SELECT id,kind,schedule_code,trigger_type,created,finished_at,
                          state,generation,progress,result,error
                   FROM job ORDER BY id DESC LIMIT 30"""
            ).fetchall(),
            "schedules": schedules.list_tasks(db),
            "credentials": [
                r["name"]
                for r in db.execute("SELECT name FROM provider_secret ORDER BY name")
            ],
            "audit": db.execute(
                "SELECT action,at FROM audit ORDER BY id DESC LIMIT 10"
            ).fetchall(),
        }

    @app.get("/api/v1/datasets")
    def datasets(db: Connection = authenticated):
        return query.catalog(cfg.verified_feeds)

    @app.get("/api/v1/datasets/{dataset}")
    def dataset_records(
        dataset: str,
        symbol: str = "",
        lower: date | None = None,
        upper: date | None = None,
        page: int = 1,
        history: bool = False,
        db: Connection = authenticated,
    ):
        return query.records(db, dataset, symbol, lower, upper, page, history)

    @app.get("/api/v1/market")
    def quotes(db: Connection = authenticated):
        """只读已入库的当前日线范围，不触发补采。"""
        return {
            "rows": market.summary(db),
            "automatic": db.execute("SELECT daily_sync FROM owner_account").fetchone()[
                "daily_sync"
            ],
        }

    @app.get("/api/v1/market/{symbol}")
    def history(symbol: str, db: Connection = authenticated):
        """展示最近 90 条实际日线；任务范围外不通过此入口返回历史。"""
        if symbol not in service.daily_symbols(db):
            raise HTTPException(404, "not_in_watchlist")
        return db.execute(
            """SELECT day,opening,high,low,closing,fetched_at,provider,currency,adjust
            FROM current_bar WHERE symbol=%s ORDER BY day DESC LIMIT 90""",
            (symbol,),
        ).fetchall()

    @app.put("/api/v1/daily-sync")
    def configure_sync(enabled: bool, db: Connection = authenticated):
        schedules.sync_daily_enabled(db, enabled)
        return {"automatic": enabled}

    @app.post("/api/v1/daily-sync", status_code=202)
    def submit_daily(
        idempotency_key: str = Header(min_length=1, max_length=100),
        db: Connection = authenticated,
    ):
        job_id = sync.enqueue(db, "sync:manual:" + idempotency_key)
        if not job_id:
            raise HTTPException(409, "busy_or_empty")
        return {"id": job_id}

    @app.post("/api/v1/pools")
    def pool(data: service.Pool, db: Connection = authenticated):
        row = db.execute(
            "INSERT INTO pool(name,mode,symbols) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id",
            (data.name, data.mode, Jsonb(sorted(set(data.symbols)))),
        ).fetchone()
        if not row:
            raise HTTPException(409, "duplicate_pool")
        service.audit(db, "pool_created")
        return row

    @app.delete("/api/v1/pools/{pool_id}")
    def remove(pool_id: int, db: Connection = authenticated):
        if not db.execute("DELETE FROM pool WHERE id=%s", (pool_id,)).rowcount:
            raise HTTPException(404, "not_found")
        service.audit(db, "pool_deleted")
        return {"ok": True}

    @app.post("/api/v1/credentials")
    def credential(data: Credential, db: Connection = authenticated):
        if not cfg.master_key or not cfg.master_key.get_secret_value():
            raise HTTPException(503, "missing_master_key")
        encrypted = Fernet(cfg.master_key.get_secret_value()).encrypt(
            data.value.get_secret_value().encode()
        )
        db.execute(
            """INSERT INTO provider_secret VALUES(%s,%s)
          ON CONFLICT(name) DO UPDATE SET encrypted=excluded.encrypted""",
            (data.name, encrypted),
        )
        service.audit(db, "credential_saved")
        return {"ok": True}

    @app.post("/api/v1/jobs", status_code=202)
    def enqueue(
        idempotency_key: str = Header(min_length=1, max_length=100),
        db: Connection = authenticated,
    ):
        return {"id": jobs.submit(db, "manual:" + idempotency_key)}

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(job_id: int, db: Connection = authenticated):
        """独立按 ID 查询进度，断线或任务离开最近列表后仍可读取。"""
        row = db.execute(
            """SELECT id,kind,schedule_code,trigger_type,created,finished_at,
                      state,generation,progress,result,error
               FROM job WHERE id=%s""",
            (job_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "not_found")
        return row

    @app.post("/api/v1/jobs/{job_id}/cancel")
    def cancel(job_id: int, db: Connection = authenticated):
        row = db.execute(
            """UPDATE job SET state='cancelled',lease_until=NULL,finished_at=now()
            WHERE id=%s AND state IN ('queued','running') RETURNING id""",
            (job_id,),
        ).fetchone()
        if not row:
            raise HTTPException(409, "not_active")
        service.audit(db, "job_cancelled")
        return row

    @app.get("/api/v1/schedules")
    def list_schedules(db: Connection = authenticated):
        """返回所有计划任务的调度配置、运行状态与未来触发预览。"""
        return schedules.list_tasks(db)

    @app.post("/api/v1/schedules/preview")
    def preview_schedule(data: SchedulePreviewRequest, db: Connection = authenticated):
        """校验频率配置并计算未来 3 次预计执行时间（Asia/Shanghai）。"""
        try:
            normalized = schedules.validate_schedule(
                data.schedule_type, data.schedule_config
            )
            runs = schedules.next_runs(
                data.schedule_type, normalized, after=datetime.now(UTC), count=3
            )
        except schedules.ScheduleError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "valid": True,
            "schedule_type": data.schedule_type,
            "schedule_config": normalized,
            "schedule_summary": schedules.describe_schedule(
                data.schedule_type, normalized
            ),
            "next_runs": [dt.isoformat() for dt in runs],
        }

    @app.patch("/api/v1/schedules/{code}")
    def update_schedule(
        code: str, data: ScheduleUpdateRequest, db: Connection = authenticated
    ):
        """更新计划任务名称、说明、启停状态或执行频率。"""
        try:
            updated = schedules.update_task(
                db,
                code,
                requests_per_minute=data.requests_per_minute,
                collection=data.collection,
                scope=data.scope,
                name=data.name,
                description=data.description,
                enabled=data.enabled,
                schedule_type=data.schedule_type,
                schedule_config=data.schedule_config,
            )
        except schedules.ScheduleError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not updated:
            raise HTTPException(404, "not_found")
        selection = updated.get("collection")
        if (
            selection
            and updated["enabled"]
            and not approved(selection, cfg.verified_feeds)
        ):
            raise HTTPException(409, "unverified_source")
        return updated

    @app.post("/api/v1/schedules/{code}/run", status_code=202)
    def run_schedule(
        code: str,
        idempotency_key: str = Header(min_length=1, max_length=100),
        db: Connection = authenticated,
    ):
        """立即手动触发指定计划任务。"""
        try:
            row = db.execute(
                "SELECT schedule_config FROM schedule_task WHERE code=%s FOR UPDATE",
                (code,),
            ).fetchone()
            selection = row and row["schedule_config"].get("collection")
            if selection and not approved(selection, cfg.verified_feeds):
                raise HTTPException(409, "unverified_source")
            job_id = jobs.run_schedule_now(db, code, idempotency_key)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if job_id is None:
            raise HTTPException(404, "not_found")
        return {"id": job_id}

    @app.post("/api/v1/schedules/{code}/stop")
    def stop_schedule(code: str, db: Connection = authenticated):
        """停止指定计划任务当前所有排队或运行中的在途实例。"""
        cancelled = schedules.stop_active(db, code)
        if cancelled is None:
            raise HTTPException(404, "not_found")
        if not cancelled:
            raise HTTPException(409, "not_active")
        return {"cancelled": cancelled}

    @app.get("/api/v1/schedules/{code}/logs")
    def schedule_logs(code: str, limit: int = 30, db: Connection = authenticated):
        """按计划任务查看历史执行日志。"""
        rows = schedules.list_logs(db, code, limit=limit)
        if rows is None:
            raise HTTPException(404, "not_found")
        return rows

    frontend = Path("frontend/dist")
    if frontend.is_dir():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"))

        @app.get("/")
        def index():
            return FileResponse(frontend / "index.html")

    app.mount("/", transport)
    return app
