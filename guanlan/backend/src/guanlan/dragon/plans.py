"""北京时间研究调度。每个市场独立事务，失败不阻断其他市场。"""

import logging
from datetime import time
from traceback import walk_tb

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..review.source import Source
from .factors import GROUPS

logger = logging.getLogger(__name__)


class Options(BaseModel, extra="forbid"):
    """每日版次的截止点固定，模型评估按周运行。"""

    enabled: bool
    auction: bool = True
    supplement: bool = True
    weekday: int = Field(default=5, ge=0, le=6)
    at: str = Field(default="02:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    omit: str = "A"


def register(api, authenticated, cfg):
    """挂载登录后可访问的计划和近期日志。"""

    @api.get("/plans")
    def plans(db=authenticated):
        return {
            "plans": db.execute(
                "SELECT * FROM dragon_schedule ORDER BY code"
            ).fetchall(),
            "groups": {k: v[0] for k, v in GROUPS.items()},
            "logs": db.execute("""SELECT * FROM (SELECT *,row_number() OVER(
            PARTITION BY code ORDER BY updated_at DESC) n FROM dragon_run
            WHERE %s=0 OR updated_at>=now()-make_interval(days=>%s))
            r WHERE n<=9 ORDER BY updated_at DESC""",
            (cfg.job_detail_days, cfg.job_detail_days)).fetchall(),
        }

    @api.post("/plans/{code}/run")
    def manual(code: str, db=authenticated):
        """按当前时间执行一次，盘中不提前生成收盘预测。"""
        from datetime import datetime

        from ..market.windows import ZONE
        from .service import publish, refresh

        if code not in ("daily", "evaluation"):
            raise HTTPException(404, "not_found")
        run_due(cfg, datetime.now(ZONE), publish, refresh, manual=code)
        return {"ok": True}

    @api.put("/plans/{code}")
    def save(code: str, data: Options, db=authenticated):
        if code not in ("daily", "evaluation") or data.omit not in GROUPS:
            raise HTTPException(422, "invalid_input")
        keys = (
            {"auction", "supplement"} if code == "daily" else {"at", "weekday", "omit"}
        )
        return db.execute(
            "UPDATE dragon_schedule SET enabled=%s,options=%s WHERE code=%s RETURNING *",
            (data.enabled, Jsonb(data.model_dump(include=keys)), code),
        ).fetchone()


def evaluate(db, market, now, options):
    """休市日回溯到最近已收盘交易日，沿用手动实验的并发锁和结果表。"""
    from ..market.windows import cutoff
    from .experiments import VERSION, run

    if not db.execute("SELECT pg_try_advisory_xact_lock(7023,1) ok").fetchone()["ok"]:
        return None
    day = db.execute(
        "SELECT max(business_date) AS day FROM trade_calendar WHERE market=%s AND is_open AND business_date<=%s",
        (market, cutoff(now)),
    ).fetchone()["day"]
    if not day:
        return "无交易日历"
    # 手动和定时计划共享已完成的评估。数据不足时仍允许下次检查晚到样本。
    previous = db.execute(
        """SELECT result FROM dragon_experiment WHERE market=%s AND day=%s
           AND result->>'omit'=%s AND result->>'version'=%s
           ORDER BY created_at DESC,id DESC LIMIT 1""",
        (market, day, options["omit"], VERSION),
    ).fetchone()
    if previous and previous["result"].get("comparison"):
        return str(day) + " · 已有有效评估"
    result = run(Source(db, market, day), options["omit"])
    encoded = jsonable_encoder(result)
    if not previous or previous["result"] != encoded:
        db.execute(
            "INSERT INTO dragon_experiment(market,day,result) VALUES(%s,%s,%s)",
            (market, day, Jsonb(encoded)),
        )
    return str(day) + " · " + (result["reason"] or "滚动验证完成")


def _failure(key, stage, exc):
    """记录失败阶段，界面仅展示应用内位置，不写入 SQL、路径或原始业务数据。"""
    location = ""
    for frame, line in walk_tb(exc.__traceback__):
        module = frame.f_globals.get("__name__", "")
        if module.startswith("guanlan."):
            location = (
                f" · {module.removeprefix('guanlan.')}.{frame.f_code.co_name}:{line}"
            )
    detail = f"{stage} · {type(exc).__name__}{location}"
    logger.exception("研究任务失败 %s %s", key, detail)
    return detail


def _daily(db, key, now, editions, publish, refresh):
    """市场锁内逐步补跑。单个保存点失败时仍可发布其他版本、结算旧报告。"""
    _, _, market = key
    source = Source(db, market, now.date())
    if not source.open:
        return "完成", "休市或缺日历"
    after = now.hour >= 18
    failures = []
    if after:
        saved = {
            r["edition"]
            for r in db.execute(
                "SELECT edition FROM dragon_report WHERE day=%s AND market=%s",
                (now.date(), market),
            )
        }
        for edition in editions:
            if edition in saved:
                continue
            try:
                with db.transaction():
                    publish(source, edition)
            except Exception as exc:  # noqa: BLE001 -- 由 _failure 记录堆栈，隔离后台任务故障。
                failures.append(_failure(key, f"发布 {edition}", exc))
    try:
        with db.transaction():
            refresh(source, after)
    except Exception as exc:  # noqa: BLE001 -- 由 _failure 记录堆栈，隔离后台任务故障。
        failures.append(_failure(key, "竞价与结算" if after else "竞价回填", exc))
    if failures:
        return "失败", "；".join(failures)
    return "完成", "已检查报告及结算" if after else "已检查竞价"


def run_due(cfg, now, publish, refresh, manual=None):
    """按交易日和版次幂等发布，晚到结算仍每十五分钟重查。"""
    with cfg.db() as db:
        plans = db.execute(
            "SELECT * FROM dragon_schedule WHERE (enabled AND %s::text IS NULL) OR code=%s ORDER BY code",
            (manual, manual),
        ).fetchall()
    for plan in plans:
        code, opt = plan["code"], plan["options"]
        after = now.hour >= 18
        if code == "daily":
            if (
                not manual
                and not after
                and not (opt["auction"] and time(9, 25) <= now.time() < time(9, 31))
            ):
                continue
            editions = ["18:00"]
            if opt["supplement"] and now.time() >= time(18, 15):
                editions.append("18:15")
            phase = editions[-1] if after else "竞价"
        else:
            if not manual and (
                now.weekday() != opt["weekday"]
                or now.time() < time.fromisoformat(opt["at"])
            ):
                continue
            phase = opt["at"]
        slot = (
            f"{now.date()} {phase}"
            if not manual
            else now.strftime("%Y-%m-%d %H:%M:%S 手动")
        )
        for market in ("SH", "SZ", "BJ"):
            with cfg.db() as db:
                if not db.execute(
                    "SELECT pg_try_advisory_xact_lock(7022,hashtext(%s)) ok", (market,)
                ).fetchone()["ok"]:
                    continue
                key = (code, slot, market)
                done = db.execute(
                    "SELECT state FROM dragon_run WHERE code=%s AND slot=%s AND market=%s",
                    key,
                ).fetchone()
                if (
                    done
                    and done["state"] == "完成"
                    and (code != "daily" or (after and now.minute % 15))
                ):
                    continue
                state = "完成"
                try:
                    with db.transaction():
                        if code == "evaluation":
                            detail = evaluate(db, market, now, opt)
                            if detail is None:
                                continue
                        else:
                            state, detail = _daily(
                                db, key, now, editions, publish, refresh
                            )
                except Exception as exc:  # noqa: BLE001 -- 由 _failure 记录堆栈，隔离后台任务故障。
                    stage = "模型评估" if code == "evaluation" else "读取日历与报告"
                    state, detail = "失败", _failure(key, stage, exc)
                db.execute(
                    """INSERT INTO dragon_run(code,slot,market,state,detail) VALUES(%s,%s,%s,%s,%s)
                    ON CONFLICT(code,slot,market) DO UPDATE SET state=excluded.state,detail=excluded.detail,updated_at=now()""",
                    (*key, state, detail),
                )
