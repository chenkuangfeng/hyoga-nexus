"""每日研究发布、独立结算和只读历史回放。"""

import json
from datetime import date, datetime, time
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from ..config import Settings
from ..market.windows import ZONE, cutoff
from ..review.source import Source
from .data import auction, outcome, prices
from .study import research, stats

Market = Literal["SH", "SZ", "BJ"]


def publish(source: Source, edition: str) -> None:
    """按固定截止点冻结；重复轮询不能覆盖任何旧结果。"""
    at = datetime.combine(source.day, time.fromisoformat(edition), ZONE)
    report = research(source, at)
    report.update(cutoff=at)
    source.db.execute(
        """INSERT INTO dragon_report(market,day,edition,payload)
        VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (source.market, source.day, edition, Jsonb(jsonable_encoder(report))),
    )


def refresh(source: Source, after: bool) -> None:
    """只使用连续日历，晚到的竞价和日线允许补齐。"""
    db = source.db
    reports = db.execute(
        """SELECT day,edition,payload->'selected' AS items,auction FROM dragon_report
        WHERE market=%s AND day BETWEEN %s AND %s AND settlement IS NULL
        AND jsonb_array_length(payload->'selected')>0 ORDER BY day DESC""",
        (source.market, source.lower, source.day),
    ).fetchall()
    for r in reports:
        if r["day"] not in source.days:
            continue
        days = source.days[source.days.index(r["day"]) :]
        key = (source.market, r["day"], r["edition"])
        if len(days) == 2 and not r["auction"]:
            result = auction(source, r["items"])
            if result:
                db.execute(
                    "UPDATE dragon_report SET auction=%s WHERE market=%s AND day=%s AND edition=%s",
                    (Jsonb(result), *key),
                )
        if not after or len(days) < 3:
            continue
        bars = prices(source, {x["symbol"] for x in r["items"]}, days[0])
        rows = [
            dict(
                symbol=x["symbol"],
                prediction=x["estimate"]["win"],
                **outcome(bars, x["symbol"], days),
            )
            for x in r["items"]
        ]
        if len(days) < 8 and any(x["status"] == "缺行情" for x in rows):
            continue
        db.execute(
            "UPDATE dragon_report SET settlement=%s WHERE market=%s AND day=%s AND edition=%s",
            (Jsonb(rows), *key),
        )


def tick(cfg: Settings, now: datetime | None = None) -> None:
    """北京时间每分钟检查发布时点，缺失主版本允许独立补充。"""
    now = (now or datetime.now(ZONE)).astimezone(ZONE)
    if not (time(9, 25) <= now.time() < time(9, 31) or now.hour >= 18):
        return
    for market in ("SH", "SZ", "BJ"):
        with cfg.db() as db:
            if not db.execute(
                "SELECT pg_try_advisory_xact_lock(7022,hashtext(%s)) AS ok", (market,)
            ).fetchone()["ok"]:
                continue
            editions = {
                r["edition"]
                for r in db.execute(
                    "SELECT edition FROM dragon_report WHERE day=%s AND market=%s",
                    (now.date(), market),
                )
            }
            if "18:15" in editions and now.minute % 15:
                continue
            source = Source(db, market, now.date())
            if not source.open:
                continue
            if now.hour >= 18:
                for edition in ("18:00", "18:15"):
                    if edition not in editions and now.time() >= time.fromisoformat(
                        edition
                    ):
                        publish(source, edition)
            refresh(source, now.hour >= 18)


def performance(rows: list) -> list:
    """按方法和发布时点分别对账，无法成交的记录单列，避免重复汇总两个版本。"""
    groups = {}
    for row in rows:
        if not row["settlement"]:
            continue
        key = row["edition"] + " · " + row["model"]
        groups.setdefault(key, []).extend(row["settlement"])
    result = []
    for key, items in groups.items():
        scores = [
            (x["prediction"] / 100 - int(x["profit"] > 0)) ** 2
            for x in items
            if "profit" in x and "prediction" in x
        ]
        result.append(
            dict(
                group=key,
                excluded=len(items) - sum("profit" in x for x in items),
                brier=round(sum(scores) / len(scores), 4) if scores else None,
                **stats(items),
            )
        )
    return result


class Alias(BaseModel):
    """用户研究标注，只作为带来源的显示层，永不合并席位样本。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=60)
    evidence: str = Field(min_length=1, max_length=300)
    confidence: int = Field(ge=0, le=100)
    since: date
    until_day: date


def router(authenticated, cfg: Settings) -> APIRouter:
    """个人登录后可回放或读取已发布报告；模型解释仅连接本机。"""
    api = APIRouter(prefix="/api/v1/dragon")

    @api.post("/experiments")
    def experiment(
        market: Market, day: date, omit: str, db: Connection = authenticated
    ):
        """每次仅运行一个因子或组，事务锁阻止重复并发训练。"""
        from .experiments import run
        from .factors import CATALOG, GROUPS

        if day > cutoff(datetime.now(ZONE)) or omit not in {
            *GROUPS,
            *(c["id"] for c in CATALOG),
        }:
            raise HTTPException(422, "invalid_input")
        if not db.execute("SELECT pg_try_advisory_xact_lock(7023,1) AS ok").fetchone()[
            "ok"
        ]:
            raise HTTPException(409, "训练中")
        result = run(Source(db, market, day), omit)
        return db.execute(
            """INSERT INTO dragon_experiment(market,day,result)
          VALUES(%s,%s,%s) RETURNING id,created_at,result""",
            (market, day, Jsonb(jsonable_encoder(result))),
        ).fetchone()

    @api.get("/experiments")
    def history(market: Market, day: date, db: Connection = authenticated):
        """返回当前研究日最近二十次实验，历史报告不联动修改。"""
        return db.execute(
            """SELECT id,created_at,result FROM dragon_experiment
             WHERE market=%s AND day=%s ORDER BY id DESC LIMIT 20""",
            (market, day),
        ).fetchall()

    @api.put("/alias")
    def annotate(data: Alias, db: Connection = authenticated):
        """相同席位、起始日期可修订。重叠期间由最近起始日优先。"""
        if data.since > data.until_day or data.code in ("0", "-", "--"):
            raise HTTPException(422, "无效席位或日期")
        db.execute(
            """INSERT INTO dragon_alias(code,since,until_day,label,evidence,confidence)
          VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(code,since) DO UPDATE SET
          until_day=excluded.until_day,label=excluded.label,evidence=excluded.evidence,
          confidence=excluded.confidence,updated_at=clock_timestamp()""",
            (
                data.code,
                data.since,
                data.until_day,
                data.label,
                data.evidence,
                data.confidence,
            ),
        )
        return data

    @api.get("/aliases")
    def aliases(day: date, db: Connection = authenticated):
        return {
            r["code"]: r
            for r in db.execute(
                """SELECT DISTINCT ON(code) * FROM dragon_alias
          WHERE %s BETWEEN since AND until_day ORDER BY code,since DESC""",
                (day,),
            )
        }

    @api.get("")
    def directory(market: Market, db: Connection = authenticated):
        rows = db.execute(
            """SELECT day,edition,created_at,settlement,
            jsonb_array_length(payload->'selected') AS n,payload->'warnings' AS warnings,
            payload->'model'->>'name' AS model FROM dragon_report WHERE market=%s ORDER BY day DESC,edition LIMIT 500""",
            (market,),
        ).fetchall()
        return {
            "rows": rows,
            "performance": performance(rows),
            "llm": bool(cfg.dragon_model),
        }

    @api.get("/report")
    def report(
        market: Market,
        day: date,
        edition: Literal["18:00", "18:15", "replay"],
        db: Connection = authenticated,
    ):
        if day > cutoff(datetime.now(ZONE)):
            raise HTTPException(422, "尚未到收盘研究时间")
        if edition == "replay":
            return {"payload": research(Source(db, market, day))}
        row = db.execute(
            "SELECT * FROM dragon_report WHERE market=%s AND day=%s AND edition=%s",
            (market, day, edition),
        ).fetchone()
        if not row:
            raise HTTPException(404, "未发布")
        return row

    @api.post("/explain")
    def explain(
        market: Market,
        day: date,
        edition: Literal["18:00", "18:15"],
        db: Connection = authenticated,
    ):
        if not cfg.dragon_model:
            raise HTTPException(409, "未配置本机模型")
        items = report(market, day, edition, db)["payload"]["selected"]
        if not items:
            raise HTTPException(409, "无入选股票")
        facts = [
            {k: x[k] for k in ("symbol", "factors", "estimate", "neighbors", "style")}
            for x in items
        ]
        try:
            with httpx.Client(trust_env=False, timeout=60) as client:
                res = client.post(
                    "http://127.0.0.1:11434/api/generate",
                    json={
                        "model": cfg.dragon_model,
                        "stream": False,
                        "prompt": "用中文逐股概述研究依据、历史样本局限和风险。仅引用给定数值，不建议交易。win、gain、risk 单位为百分数，risk 为亏损至少5%的比例。"
                        + json.dumps(facts, ensure_ascii=False),
                    },
                )
                return res.raise_for_status().json()["response"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise HTTPException(502, "本机模型不可用") from exc

    return api
