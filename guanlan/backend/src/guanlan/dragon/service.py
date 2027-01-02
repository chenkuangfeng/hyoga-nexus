"""龙虎榜历史报告、手动回放、实验与席位标注。"""

import json
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from ..config import Settings
from ..market.names import security_names
from ..market.windows import ZONE, cutoff
from ..review.source import Source
from .profiles import profile_labels, save_profile
from .radar import latest_day, listing_days, snapshot, trading_days
from .recognition import recognize
from .study import research, stats

Market = Literal["SH", "SZ", "BJ"]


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


class Follow(BaseModel, extra="forbid"):
    """工作台关注的公开席位代码，不参与预测与排名。"""
    code: str=Field(min_length=1,max_length=100)
    enabled:bool


class RecognitionScope(BaseModel, extra="forbid"):
    """只接受当前市场、截止日和列表支持的统计窗口。"""

    market: Market
    day: date
    window: Literal[5, 20, 60, 120, 250]


class Alias(BaseModel):
    """用户研究标注，只作为带来源的显示层，永不合并席位样本。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=60)
    evidence: str = Field(min_length=1, max_length=300)
    confidence: int = Field(ge=0, le=100)
    since: date
    until_day: date


def _label_stocks(db: Connection, records: list[dict]) -> None:
    """批量补齐响应中的股票标识，只修改本次查询结果，不回写历史快照。"""
    symbols = {r["symbol"] for r in records if r.get("symbol")}
    names = security_names(db, list(symbols))
    for record in records:
        if symbol := record.get("symbol"):
            name = names.get(symbol) or record.get("stock_name") or record.get("name") or "名称缺失"
            record["stock_label"] = f"{name} {symbol}"


def router(authenticated, cfg: Settings) -> APIRouter:
    """个人登录后可回放或读取已发布报告；模型解释仅连接本机。"""
    api = APIRouter(prefix="/api/v1/dragon")

    @api.get("/radar")
    def radar(
        market: Market | None = None,
        day: date | None = None,
        start: date | None = None,
        overview: bool = False,
        db: Connection = authenticated,
    ):
        """总览按交易日或闭区间读取，追踪保留原观察日窗口。"""
        today = datetime.now(ZONE).date()
        if (day and (day > today or day.toordinal() <= 551)) or (
            start and (not day or start > day)
        ):
            raise HTTPException(422, "invalid_input")
        markets = [market] if market else ["SH", "SZ", "BJ"]
        days = trading_days(db, markets, today) if overview else []
        end = day or (days[-1] if days else today)
        result = snapshot(db, markets, end, not overview and day is None, start)
        if overview:
            result["days"] = days
        return result

    @api.get("/listing-days")
    def listing_history(symbol: str, db: Connection = authenticated):
        """个股抽屉按本地上榜日导航。"""
        from ..watchlist import is_valid_symbol

        if not is_valid_symbol(symbol) or not symbol.startswith(("SH.", "SZ.", "BJ.")):
            raise HTTPException(422, "invalid_input")
        return listing_days(db, symbol, datetime.now(ZONE).date())

    @api.get("/boards")
    def boards(symbol: str, day: date, db: Connection = authenticated):
        """查询 A 股上榜股指定日期的同花顺板块观测。"""
        from ..watchlist import is_valid_symbol
        from .boards import board_evidence

        if not is_valid_symbol(symbol) or not symbol.startswith(("SH.", "SZ.", "BJ.")):
            raise HTTPException(422, "invalid_input")
        return board_evidence(db, symbol, day)

    @api.get("/board-members")
    def board_members(
        day: date,
        kind: Literal["行业", "概念"],
        subject: str,
        code: str | None = None,
        db: Connection = authenticated,
    ):
        """读取指定日可见的成员和采集方向，不触发联网请求。"""
        from ..collection.relations import member_snapshot

        if (
            not subject.strip()
            or len(subject) > 80
            or (code and not (len(code) == 6 and code.isascii() and code.isdigit()))
        ):
            raise HTTPException(422,"invalid_input")
        return member_snapshot(db,kind,subject,day,code)

    @api.get("/following")
    def following(db:Connection=authenticated):
        """关注与样本期独立，历史上暂缺的席位仍能取消。"""
        return [r["code"] for r in db.execute("SELECT code FROM dragon_follow ORDER BY added_at DESC")]

    @api.put("/following")
    def set_follow(data:Follow,db:Connection=authenticated):
        """只保存席位代码，不推断个人真实身份。"""
        if data.enabled:
            db.execute("INSERT INTO dragon_follow(code) VALUES(%s) ON CONFLICT DO NOTHING",(data.code,))
        else:
            db.execute("DELETE FROM dragon_follow WHERE code=%s",(data.code,))
        return {"ok":True}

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

    @api.post("/recognize")
    def recognize_seats(scope: RecognitionScope, db: Connection = authenticated):
        """识别已授权本地席位，返回写入、冲突和跳过计数。"""
        if scope.day > cutoff(datetime.now(ZONE)):
            raise HTTPException(422, "invalid_input")
        return recognize(db, **scope.model_dump())

    @api.put("/alias")
    def annotate(data: Alias, db: Connection = authenticated):
        """相同席位和起始日可人工修订，重叠期间优先取有效的人工资料。"""
        if data.since > data.until_day or data.code in ("0", "-", "--", "99999"):
            raise HTTPException(422, "无效席位或日期")
        save_profile(db, **data.model_dump())
        return data

    @api.get("/aliases")
    def aliases(day: date, db: Connection = authenticated):
        """同一代码的人工资料优先，同类取有效期起始最近的资料。"""
        result = {}
        for row in profile_labels(db, day, day):
            result.setdefault(row["code"], row)
        return result

    @api.get("")
    def directory(market: Market, db: Connection = authenticated):
        rows = db.execute(
            """SELECT day,edition,created_at,settlement,
            jsonb_array_length(payload->'selected') AS n,payload->'warnings' AS warnings,
            payload->'model'->>'name' AS model FROM dragon_report WHERE market=%s ORDER BY day DESC,edition LIMIT 500""",
            (market,),
        ).fetchall()
        _label_stocks(db, [s for row in rows for s in row["settlement"] or []])
        return {
            "rows": rows,
            "performance": performance(rows),
            "latest": latest_day(db, [market], cutoff(datetime.now(ZONE))),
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
            row = {"payload": research(Source(db, market, day))}
        else:
            row = db.execute(
                "SELECT * FROM dragon_report WHERE market=%s AND day=%s AND edition=%s",
                (market, day, edition),
            ).fetchone()
            if not row:
                raise HTTPException(404, "未发布")
        payload = row["payload"]
        selected = payload.get("selected") or []
        _label_stocks(db, [
            *selected,
            *(case for item in selected for case in item.get("cases") or []),
            *(payload.get("observations") or []),
            *(row.get("settlement") or []),
        ])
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
        from .assistant import local

        return local(
            cfg.dragon_model,
            "用中文逐股概述研究依据、历史样本局限和风险。仅引用给定数值，不建议交易。win、gain、risk 单位为百分数，risk 为亏损至少5%的比例。"
            + json.dumps(facts, ensure_ascii=False),
        )

    return api
