"""同源个人工作台。浏览器与 MCP 分别使用不同用途的短期凭据。"""

import logging
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import FastMCP
from psycopg import Connection, OperationalError, errors
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from . import jobs, market, purge, schedules, service, stocks, watchlist
from .background import background
from .bootstrap.runner import startup
from .collection import (
    coverage,
    engine,
    licensed,
    monitor,
    quality,
    query,
    selected_stocks,
    universe,
)
from .collection.catalog import Selection, supported
from .config import Settings
from .dragon.service import router as dragon_router
from .overview.api import router as overview_router
from .quant.api import router as quant_router
from .research.api import router as research_router
from .review.api import router as review_router
from .scoring.api import router as scoring_router
from .screening.api import router as screening_router
from .selection.api import router as selection_router
from .selection.workflows.api import router as workflow_router
from .sentiment import snapshot as sentiment_snapshot


class GapItem(BaseModel):
    """明确指定单个证券和交易日。"""

    symbol: str = Field(pattern=r"^(SH|SZ|BJ|HK)\.[0-9]{5,6}$")
    day: date


class GapBatch(BaseModel):
    """一次只允许一个计划内至多一百个缺口。"""

    items: list[GapItem] = Field(min_length=1, max_length=100)


class QualityRepair(BaseModel, extra="forbid"):
    """在当前自选和已配置监控范围内修复单个数据集。"""

    symbol: watchlist.SymbolStr
    dataset: Literal["技术指标", "估值", "资金分档", "复权因子", "股本", "指标"]


class StockSyncRequest(BaseModel):
    """明确选择采集分组，旧客户端可省略整个请求体。"""

    groups: list[str] | None = Field(default=None, min_length=1)
    plans: list[str] | None = Field(default=None, min_length=1)
    force: bool = Field(default=False, strict=True)


class Login(BaseModel):
    password: SecretStr = Field(max_length=256)


class Credential(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    value: SecretStr = Field(min_length=1, max_length=4096)


class SchedulePreviewRequest(BaseModel):
    schedule_type: Literal["daily", "interval", "cron"]
    schedule_config: dict[str, Any]


class ScheduleUpdateRequest(BaseModel, extra="forbid"):
    collection: Selection | None = None
    requests_per_minute: int | None = Field(None, strict=True, ge=6, le=200)
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=256)
    enabled: bool | None = None
    schedule_type: Literal["daily", "interval", "cron"] | None = None
    schedule_config: dict[str, Any] | None = None


def create_service() -> FastAPI:
    """serve 专用工厂，按环境配置启用后台组件。"""
    return create_app(embedded=True)


def create_app(settings: Settings | None = None, *, embedded: bool = False) -> FastAPI:
    """构建独立 API，挂载受服务令牌保护的探针与独立研究 MCP 服务。"""
    cfg = settings or Settings()
    mcp = FastMCP("guanlan", stateless_http=True, json_response=True)
    mcp.tool(name="get_capabilities")(service.capabilities)
    from .quant.agent import server

    research_mcp = server(cfg)
    research_transport = research_mcp.streamable_http_app()
    transport = mcp.streamable_http_app()
    if cfg.master_key and cfg.master_key.get_secret_value():
        Fernet(cfg.master_key.get_secret_value())  # 启动时校验部署密钥格式

    @asynccontextmanager
    async def lifespan(_):
        await run_in_threadpool(startup, cfg)
        async with (
            mcp.session_manager.run(),
            research_mcp.session_manager.run(),
            background(cfg, embedded) as states,
        ):
            app.state.background = states
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)

    def authorize_mcp(token: str, scope: str) -> bool:
        with cfg.db() as db:
            return service.authorized(db, token, scope)

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        trace = uuid4().hex
        if request.url.path.startswith("/mcp"):
            auth = request.headers.get("authorization", "")
            if not auth.startswith("Bearer ") or not await run_in_threadpool(
                authorize_mcp,
                auth[7:],
                "quant" if request.url.path == "/mcp/quant" else "probe",
            ):
                return JSONResponse(
                    {"detail": "invalid_token", "request_id": trace}, 401
                )
        elif (
            request.method not in {"GET", "HEAD"}
            and request.headers.get("x-guanlan") != "1"
        ):
            return JSONResponse({"detail": "csrf", "request_id": trace}, 403)
        try:
            response = await call_next(request)
        except Exception as exc:
            if not request.url.path.startswith("/api/v1/"):
                raise
            # 捕获发生在路由依赖退出、事务回滚之后。只记录路由模板与代码位置，
            # 避免数据库报错、URL 参数和用户输入进入日志或响应。
            detail, status = "internal_error", 500
            if isinstance(exc, (errors.UndefinedTable, errors.UndefinedColumn)):
                detail, status = "database_schema_unavailable", 503
            elif isinstance(exc, OperationalError) and (
                not exc.sqlstate or exc.sqlstate.startswith("08")
            ):
                detail, status = "database_unavailable", 503
            frame = exc.__traceback__
            while frame and frame.tb_next:
                frame = frame.tb_next
            logging.getLogger(__name__).error(
                "request_id=%s route=%s error=%s at=%s:%s",
                trace,
                getattr(request.scope.get("route"), "path", "unknown"),
                type(exc).__name__,
                Path(frame.tb_frame.f_code.co_filename).name if frame else "?",
                frame.tb_lineno if frame else 0,
            )
            response = JSONResponse({"detail": detail, "request_id": trace}, status)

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
    app.include_router(research_router(authenticated, cfg))
    app.include_router(review_router(authenticated))
    from .collection import plans
    plans.register(app, authenticated, cfg.job_detail_days)
    app.include_router(dragon_router(authenticated, cfg))
    app.include_router(screening_router(authenticated))
    app.include_router(selection_router(authenticated))
    app.include_router(workflow_router(authenticated))
    app.include_router(overview_router(authenticated))
    app.include_router(quant_router(authenticated))
    app.include_router(scoring_router(authenticated))

    @app.get("/api/v1/sentiment/{day}")
    def sentiment(day: date, market: Literal["SH", "SZ", "BJ", "HK"], db: Connection = authenticated):
        """读取指定交易所单日轻量情绪，不启动采集任务。"""
        return sentiment_snapshot(db, market, day)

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
        watch_symbols = watchlist.list_symbols(db)
        return {
            "watchlist_symbols": watch_symbols,
            "watchlist_markets": watchlist.list_markets(db),
            "jobs": plans.recent_jobs(db, days=cfg.job_detail_days),
            "schedules": schedules.list_tasks(db),
            "credentials": [
                r["name"]
                for r in db.execute("SELECT name FROM provider_secret ORDER BY name")
            ],
            "audit": db.execute(
                "SELECT action,at FROM audit ORDER BY id DESC LIMIT 10"
            ).fetchall(),
        }

    @app.post("/api/v1/stocks/search")
    def search_stocks(data: stocks.StockQuery, db: Connection = authenticated):
        """按本地 A 股名录查询最新报价和分类，不触发外部请求。"""
        return stocks.search(db, data)

    @app.post("/api/v1/selected-stocks/run", status_code=202)
    def run_selected(data: selected_stocks.StockBatch, idempotency_key: str = Header(min_length=1, max_length=100), db=authenticated):
        """只为所选龙虎榜或自选证券派发适用的个股采集任务。"""
        return {"ids": selected_stocks.enqueue(db, data, idempotency_key)}

    @app.post("/api/v1/selected-stocks/{job_id}/run", status_code=202)
    def restart_selected(
        job_id: int, idempotency_key: str = Header(min_length=1, max_length=100), db=authenticated
    ):
        """重新提交所选股票的单一指标。"""
        return {"ids": selected_stocks.restart(db, job_id, idempotency_key)}

    @app.get("/api/v1/watchlist")
    def get_watchlist(db: Connection = authenticated):
        """返回我的自选列表与自定义分组统计。"""
        return watchlist.list_watchlist(db)

    @app.get("/api/v1/watchlist/archived")
    def archived_watchlist(db: Connection = authenticated):
        """返回已归档自选及本地日线日期。"""
        return watchlist.list_archived(db)

    @app.delete("/api/v1/watchlist/archived/{symbol}")
    def purge_archived_stock(symbol: watchlist.SymbolStr, archived_at: datetime, db: Connection = authenticated):
        """永久清理匹配该次移出的股票，旧页面不能删除新归档。"""
        if archived_at.tzinfo is None:
            raise HTTPException(422, "invalid_input")
        try:
            if not purge.purge_archive(db, symbol, archived_at):
                raise HTTPException(409, "archive_changed")
        except purge.ArchiveBusy as exc:
            raise HTTPException(409, "archive_busy") from exc
        return {"ok": True}

    @app.post("/api/v1/watchlist/refresh", status_code=202)
    def refresh_watchlist_quotes(
        data: watchlist.QuoteRefreshRequest | None = None, db: Connection = authenticated
    ):
        """无请求体时手动刷新全部，指定代码时仅补取自选内对应快照。"""
        from .research import sources
        if not sources.allowed(db, "tencent"):
            raise HTTPException(409, "source_disabled")
        return engine.enqueue_quotes(db, data.symbols if data else None, f"watchlist:refresh:{uuid4().hex}")

    @app.post("/api/v1/watchlist/items", status_code=201)
    def add_watchlist_items(
        data: watchlist.WatchlistAddRequest, db: Connection = authenticated
    ):
        """批量添加自选股，并自动纳入后续个股类采集范围。"""
        return watchlist.add_items(db, data)

    @app.get("/api/v1/watchlist/items/{symbol}/plans")
    def stock_plans(symbol: str, db: Connection = authenticated):
        """只读预览自选股可用的六项计划及每项生效的采集参数。"""
        if not db.execute("SELECT 1 FROM watchlist_item WHERE symbol=%s", (symbol,)).fetchone():
            raise HTTPException(404, "not_found")
        return list(engine.stock_plans(db, symbol).values())

    @app.post("/api/v1/watchlist/items/{symbol}/collect", status_code=202)
    def collect_stock(
        symbol: str, data: StockSyncRequest | None = None, db: Connection = authenticated
    ):
        """提交单股联网采集，返回新建或复用的任务编号。"""
        try:
            if data and bool(data.groups) == bool(data.plans):
                raise ValueError("invalid_stock_groups")
            result = engine.enqueue_stock(
                db, symbol, f"stock:{uuid4()}", set(data.groups) if data and data.groups else None,
                plan_codes=set(data.plans) if data and data.plans else None,
                force=data.force if data else False,
            )
        except ValueError as exc:
            raise HTTPException(422, "invalid_stock_groups") from exc
        except engine.StockSyncConflict as exc:
            raise HTTPException(409, "stock_sync_conflict") from exc
        if not result:
            raise HTTPException(404, "not_found")
        return result

    @app.patch("/api/v1/watchlist/items/{symbol}")
    def update_watchlist_item(
        symbol: str,
        data: watchlist.WatchlistItemUpdateRequest,
        db: Connection = authenticated,
    ):
        """调整自选股分组归属、备注或自定义名称。"""
        updated = watchlist.update_item(db, symbol, data)
        if not updated:
            raise HTTPException(404, "not_found")
        return updated

    @app.delete("/api/v1/watchlist/items/{symbol}")
    def remove_watchlist_item(symbol: str, db: Connection = authenticated):
        """将证券移出自选。"""
        if not watchlist.remove_item(db, symbol):
            raise HTTPException(404, "not_found")
        return {"ok": True}

    @app.post("/api/v1/watchlist/groups", status_code=201)
    def create_watchlist_group(
        data: watchlist.WatchlistGroupRequest, db: Connection = authenticated
    ):
        """新建自选自定义分组。"""
        try:
            return watchlist.create_group(db, data.name)
        except watchlist.DuplicateGroupError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.patch("/api/v1/watchlist/groups/{group_id}")
    def rename_watchlist_group(
        group_id: int,
        data: watchlist.WatchlistGroupRequest,
        db: Connection = authenticated,
    ):
        """重命名自选自定义分组。"""
        try:
            updated = watchlist.rename_group(db, group_id, data.name)
        except watchlist.DuplicateGroupError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not updated:
            raise HTTPException(404, "not_found")
        return updated

    @app.delete("/api/v1/watchlist/groups/{group_id}")
    def delete_watchlist_group(group_id: int, db: Connection = authenticated):
        """删除自定义分组（保留分组下的自选股）。"""
        if not watchlist.delete_group(db, group_id):
            raise HTTPException(404, "not_found")
        return {"ok": True}

    @app.get("/api/v1/watchlist/search")
    def search_watchlist_securities(
        q: str = "", limit: int = 20, db: Connection = authenticated
    ):
        """检索本地已入库的证券名录，用于添加自选时快速筛选。"""
        return watchlist.search_securities(db, q, limit=limit)

    @app.get("/api/v1/analysis/stocks/{symbol}/capital")
    def stock_capital(
        symbol: str,
        dataset: Literal["资金分档", "两融", "南向持股", "大宗交易"],
        days: int = Query(5, ge=1, le=60),
        until: date | None = None,
        db: Connection = authenticated,
    ):
        """查询指定资金分类的完整业务日区间，仅使用当前工作台本地记录。"""
        rows = watchlist.stock_capital(db, symbol, dataset, days, until)
        if rows is None:
            raise HTTPException(404, "not_in_watchlist")
        return rows

    @app.get("/api/v1/analysis/stocks/{symbol}")
    def stock_analysis_overview(symbol: str, db: Connection = authenticated):
        """返回单只股票基于本地已抓取多维数据的综合概览。"""
        overview = watchlist.stock_overview(db, symbol)
        if not overview:
            raise HTTPException(404, "not_in_watchlist")
        from .overview.research import price_scales, research

        day = overview["daily"]["summary"]["latest_day"]
        if day:
            overview["research"] = research(db, symbol.upper(), day)
            overview["research"]["scales"] = price_scales(
                db, symbol.upper(), overview["daily"]["bars"]
            )
        return overview

    @app.get("/api/v1/datasets")
    def datasets(db: Connection = authenticated):
        return query.catalog(db)

    @app.get("/api/v1/datasets/{dataset}")
    def dataset_records(
        dataset: str,
        symbol: str = "",
        lower: date | None = None,
        upper: date | None = None,
        page: int = 1,
        history: bool = False,
        effective_on: date | None = None,
        universe: bool = False,
        db: Connection = authenticated,
    ):
        return query.records(
            db, dataset, symbol, lower, upper, page, history, effective_on, universe
        )

    @app.get("/api/v1/datasets/{dataset}/coverage")
    def dataset_coverage(
        dataset: str,
        symbol: str = "",
        lower: date | None = None,
        upper: date | None = None,
        page: int = 1,
        universe: bool = False,
        db: Connection = authenticated,
    ):
        """按数据浏览范围返回本地实收分布和单股日线疑似缺口。"""
        return coverage.report(db, dataset, symbol, lower, upper, page, universe)

    @app.post("/api/v1/market/{symbol}/repair/{day}/run", status_code=202)
    def repair_daily(
        symbol: str, day: date, idempotency_key: str = Header(min_length=1, max_length=100),
        db: Connection = authenticated,
    ):
        """仅提交计划范围内的单日缺口，重复请求复用同一任务。"""
        job_id = engine.enqueue(
            db, "prices", f"repair:{symbol}:{day}:{idempotency_key}", "manual",
            repair=(symbol, day),
        )
        if not job_id:
            raise HTTPException(409, "gap_unavailable")
        return {"id": job_id}

    @app.post("/api/v1/members/{day}/run", status_code=202)
    def collect_members(
        day: date, idempotency_key: str = Header(min_length=1, max_length=100),
        db: Connection = authenticated,
    ):
        """限定在基础计划的回溯范围内，按一个日期请求固定指数与行业名单。"""
        job_id = engine.enqueue(
            db, "reference", f"members:{day}:{idempotency_key}", "manual", snapshot=("历史成分", day)
        )
        if not job_id:
            raise HTTPException(409, "members_unavailable")
        return {"id": job_id}

    @app.post("/api/v1/limit-pools/{day}/run", status_code=202)
    def collect_pools(
        day: date, idempotency_key: str = Header(min_length=1, max_length=100),
        db: Connection = authenticated,
    ):
        """仅按指定日期采集沪深京六类池，不展开同组其他任务。"""
        job_id = engine.enqueue(
            db, "flows", f"limit-pools:{day}:{idempotency_key}", "manual", snapshot=("六类池", day)
        )
        if not job_id:
            raise HTTPException(409, "pools_unavailable")
        return {"id": job_id}

    @app.get("/api/v1/market")
    def quotes(db: Connection = authenticated):
        """只读已入库的当前日线范围，不触发补采。"""
        return {
            "rows": market.summary(db),
            "automatic": db.execute(
                """SELECT CASE WHEN p.managed THEN p.enabled AND coalesce(s.schedule_config->'collection'->'datasets' ? '日线',false)
                    ELSE s.enabled END AS enabled FROM schedule_task s CROSS JOIN collection_plan p
                    WHERE s.code='prices' AND p.code='close'"""
            ).fetchone()["enabled"],
        }

    @app.get("/api/v1/market/{symbol}")
    def history(symbol: str, db: Connection = authenticated):
        """展示最近 90 条实际日线（读取本地 Parquet）；任务范围外不通过此入口返回历史。"""
        if symbol not in service.daily_symbols(db):
            raise HTTPException(404, "not_in_watchlist")
        return watchlist.merged_daily_bars(db, symbol, limit=90)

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
        if data.name in licensed.NAMES:
            db.execute("DELETE FROM research_probe WHERE provider=%s", (data.name,))
        service.audit(db, "credential_saved")
        return {"ok": True}

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(job_id: int, db: Connection = authenticated):
        """独立按 ID 查询进度，断线或任务离开最近列表后仍可读取。"""
        row = db.execute(
            """SELECT id,kind,schedule_code,payload->>'stock_symbol' AS stock_symbol,payload ? 'quote_members' AS watchlist_refresh,trigger_type,created,finished_at,
                      state,generation,progress,dataset_progress,result,error
               FROM job WHERE id=%s AND (kind<>'collection' OR %s=0 OR finished_at IS NULL
               OR finished_at>=now()-make_interval(days=>%s))""",
            (job_id, cfg.job_detail_days, cfg.job_detail_days),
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

    @app.post("/api/v1/schedules/estimate")
    def estimate_scope(data: Selection, db: Connection = authenticated):
        """只读取本地授权范围与水位，不创建任务。"""
        from .collection.pools import estimate

        return estimate(db, data.model_dump(), datetime.now(market.ZONE).date())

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
            and not supported(selection)
        ):
            raise HTTPException(409, "unsupported_source")
        return updated

    @app.get("/api/v1/monitor")
    def monitor_tables(db: Connection = authenticated):
        """按业务表汇总本地数据与采集表现。"""
        return monitor.report(db)

    @app.get("/api/v1/monitor/sources")
    def monitor_sources(db: Connection = authenticated):
        """读取全部采集入口的配置及近期尝试，不触发检查或探测。"""
        from .collection import source_audit

        return source_audit.report(db)

    @app.get("/api/v1/monitor/quality")
    def monitor_quality(
        market: str = "",
        watch: bool = False,
        sector: str = "",
        db: Connection = authenticated,
    ):
        """质量快照与任务执行状态，读取不会触发联网。"""
        return quality.overview(db, market, watch, sector)

    from .collection import quality_runs

    quality_runs.register(app, authenticated)

    @app.post("/api/v1/monitor/check", status_code=202)
    def check_quality(
        background_tasks: BackgroundTasks, incremental: bool = False, db: Connection = authenticated
    ):
        """仅在后台核对本地数据。已有检查时由数据库会话锁合并。"""
        if incremental:
            background_tasks.add_task(quality.scan, cfg, incremental=True)
        else:
            background_tasks.add_task(quality.scan, cfg)
        return {"accepted": True}

    @app.post("/api/v1/monitor/repair/run", status_code=202)
    def repair_quality(
        item: QualityRepair,
        db: Connection = authenticated,
    ):
        """复用自选单股队列。只执行指定数据集，仍需在执行时复核自选成员。"""
        scope = quality.scope_for(db)
        if not scope or item.symbol not in scope["limits"][item.dataset]:
            raise HTTPException(409, "scope_changed")
        try:
            result = engine.enqueue_stock(
                db, item.symbol, f"quality:{uuid4()}", dataset=item.dataset
            )
        except ValueError as exc:
            raise HTTPException(422, "unsupported_source") from exc
        except engine.StockSyncConflict as exc:
            raise HTTPException(409, "stock_sync_conflict") from exc
        if not result:
            raise HTTPException(409, "scope_changed")
        return result

    @app.get("/api/v1/daily-data")
    def daily_data(
        keyword: str = "",
        page: int = 1,
        symbol: str = "",
        market: str = "",
        watch: bool = False,
        issue: str = "",
        worst: bool = False,
        sector: str = "",
        hit: date | None = None,
        lower: date | None = None,
        upper: date | None = None,
        db: Connection = authenticated,
    ):
        """按计划与本地名录核对日线，指定证券时返回日线明细。"""
        return monitor.daily(
            db,
            keyword,
            page,
            symbol,
            lower,
            upper,
            market,
            watch,
            issue,
            worst,
            sector,
            hit,
        )

    @app.post("/api/v1/daily-data/repair/run", status_code=202)
    def repair_batch(
        batch: GapBatch, idempotency_key: str = Header(min_length=1, max_length=100),
        db: Connection = authenticated,
    ):
        """原子校验整批缺口，重试使用相同幂等键。"""
        pairs = sorted({(item.symbol, item.day) for item in batch.items})
        job_id = engine.enqueue(
            db, "universe", f"gaps:universe:{idempotency_key}", "manual", repairs=pairs,
        )
        if not job_id:
            raise HTTPException(409, "gap_unavailable")
        return {"id": job_id}

    @app.get("/api/v1/market-coverage")
    def market_coverage(db: Connection = authenticated):
        """只读共享日线实收率及含索引的物理容量。"""
        end = market.cutoff(datetime.now(market.ZONE))
        return {
            "end": end,
            "markets": universe.status(db, ["SH", "SZ", "BJ"], end),
            **db.execute(
                "SELECT pg_size_pretty((SELECT coalesce(sum(bytes),0)::bigint FROM parquet_file WHERE dataset='daily_bar')) AS bars,pg_size_pretty(pg_database_size(current_database())) AS database"
            ).fetchone(),
        }

    @app.get("/api/v1/schedules/{code}/diagnostics")
    def diagnostics(code: str, db: Connection = authenticated):
        """按计划读取最近执行明细，诊断期间不访问行情源。"""
        from .collection.recovery import diagnose

        result = diagnose(db, code)
        if result is None:
            raise HTTPException(404, "not_found")
        return result

    @app.post("/api/v1/schedules/{code}/run", status_code=202)
    def run_schedule(
        code: str,
        initialize: bool = False,
        retry_from: int | None = None,
        fill: str | None = None,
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
            if selection and not supported(selection):
                raise HTTPException(409, "unsupported_source")
            job_id = jobs.run_schedule_now(
                db, code, idempotency_key, initialize=initialize, retry_from=retry_from, fill=fill
            )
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
        rows = schedules.list_logs(db, code, limit=limit, days=cfg.job_detail_days)
        if rows is None:
            raise HTTPException(404, "not_found")
        return rows

    frontend = Path("frontend/dist")
    if frontend.is_dir():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"))

        @app.get("/")
        def index():
            return FileResponse(frontend / "index.html")

    async def dispatch(scope, receive, send):
        target = research_transport if scope["path"] == "/mcp/quant" else transport
        await target(scope, receive, send)

    app.mount("/", dispatch)
    return app
