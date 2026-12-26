"""同源个人工作台。浏览器与 MCP 分别使用不同用途的短期凭据。"""

from contextlib import asynccontextmanager
from pathlib import Path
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

from . import jobs, market, service, sync
from .background import background
from .config import Settings


class Login(BaseModel):
    password: SecretStr = Field(max_length=256)


class Credential(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    value: SecretStr = Field(min_length=1, max_length=4096)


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
                "SELECT id,kind,created,state,generation,progress,result,error FROM job ORDER BY id DESC LIMIT 30"
            ).fetchall(),
            "credentials": [
                r["name"]
                for r in db.execute("SELECT name FROM provider_secret ORDER BY name")
            ],
            "audit": db.execute(
                "SELECT action,at FROM audit ORDER BY id DESC LIMIT 10"
            ).fetchall(),
        }

    @app.get("/api/v1/market")
    def quotes(db: Connection = authenticated):
        """只读已入库的当前清单，不触发补采。"""
        return {
            "rows": market.summary(db),
            "automatic": db.execute("SELECT daily_sync FROM owner_account").fetchone()[
                "daily_sync"
            ],
        }

    @app.get("/api/v1/market/{symbol}")
    def history(symbol: str, db: Connection = authenticated):
        """展示最近 90 条实际日线；清单外不通过此入口返回历史。"""
        if not db.execute(
            "SELECT 1 FROM pool WHERE symbols ? %s", (symbol,)
        ).fetchone():
            raise HTTPException(404, "not_in_watchlist")
        return db.execute(
            """SELECT day,opening,high,low,closing,fetched_at,provider,currency,adjust
            FROM current_bar WHERE symbol=%s ORDER BY day DESC LIMIT 90""",
            (symbol,),
        ).fetchall()

    @app.put("/api/v1/daily-sync")
    def configure_sync(enabled: bool, db: Connection = authenticated):
        db.execute("UPDATE owner_account SET daily_sync=%s", (enabled,))
        service.audit(db, "daily_enabled" if enabled else "daily_disabled")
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
            "SELECT id,kind,created,state,generation,progress,result,error FROM job WHERE id=%s",
            (job_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "not_found")
        return row

    @app.post("/api/v1/jobs/{job_id}/cancel")
    def cancel(job_id: int, db: Connection = authenticated):
        row = db.execute(
            """UPDATE job SET state='cancelled',lease_until=NULL
            WHERE id=%s AND state IN ('queued','running') RETURNING id""",
            (job_id,),
        ).fetchone()
        if not row:
            raise HTTPException(409, "not_active")
        service.audit(db, "job_cancelled")
        return row

    frontend = Path("frontend/dist")
    if frontend.is_dir():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"))

        @app.get("/")
        def index():
            return FileResponse(frontend / "index.html")

    app.mount("/", transport)
    return app
