"""个人复盘 API。快照内容去重，记录只追加。后验行情仅在已保存判断的揭晓操作内读取。"""

import hashlib
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from math import prod
from statistics import median
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg import Connection
from psycopg.errors import UndefinedColumn, UndefinedTable
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator

from ..collection.feeds_ext import CORE_INDICES
from ..market.windows import ZONE, cutoff
from ..watchlist import SymbolStr, list_symbols
from .hotspots import STOCK, THEME
from .metrics import WEIGHTS, avg
from .report import build
from .source import Source


class Scope(BaseModel, extra="forbid"):
    """完整市场须显式选取。指定清单写入快照，不使用之后的自选变动。"""

    day: date
    market: Literal["SH", "SZ", "BJ", "HK"]
    mode: Literal["lightweight", "pool", "full"] = "lightweight"
    symbols: list[SymbolStr] = Field(default_factory=list, max_length=500)
    window: Literal[5, 20, 60, 90, 120, 250] = 20
    weights: dict[str, int] | None = None
    stock_weights: dict[str, int] | None = None
    theme_weights: dict[str, int] | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if self.day > datetime.now(ZONE).date() or self.day < date(1990, 1, 1):
            raise ValueError("invalid_day")
        if bool(self.symbols) != (self.mode == "pool") or any(
            not s.startswith(self.market + ".") for s in self.symbols
        ):
            raise ValueError("invalid_scope")
        for field, defaults in (
            (self.weights, WEIGHTS),
            (self.stock_weights, STOCK),
            (self.theme_weights, THEME),
        ):
            if field is not None and (
                field.keys() != defaults.keys()
                or any(not 1 <= v <= 100 for v in field.values())
            ):
                raise ValueError("invalid_weights")
        self.symbols = sorted(set(self.symbols))
        return self


class Record(BaseModel, extra="forbid", str_strip_whitespace=True):
    """个人关注、标签、事件和保存条件。生效时间不得早于实际录入。"""

    kind: Literal["watch", "event", "tag", "filter", "note", "weights"]
    label: str = Field(min_length=1, max_length=120)
    text: str = Field(default="", max_length=4000)
    active: bool = True
    threshold: float = Field(default=0, ge=0, le=1e13)
    symbol: SymbolStr | None = None
    scheduled: date | None = None
    status: Literal["预计", "已发生", "延期", "取消", "澄清"] = "预计"
    url: str = Field(default="", max_length=1500, pattern=r"^(https?://[^\s]+)?$")
    group: str = Field(default="", max_length=100)


class Judgment(BaseModel, extra="forbid", str_strip_whitespace=True):
    """冻结样本与判断。证券必须来自本版可见对象。"""

    judgment: str = Field(min_length=1, max_length=4000)
    symbols: list[SymbolStr] = Field(min_length=1, max_length=500)
    criteria: str = Field(default="", max_length=4000)


def digest(payload):
    """按规范化 JSON 判定业务内容是否相同。"""
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


def records(db, day):
    """按录入日截断，再按标签选择最新修订，撤销不改写旧快照。"""
    rows = db.execute(
        """SELECT DISTINCT ON (kind,label) id,created_at,payload FROM review_record
        WHERE (created_at AT TIME ZONE 'Asia/Shanghai')::date<=%s ORDER BY kind,label,id DESC""",
        (day,),
    )
    return [
        dict(
            r["payload"],
            id=r["id"],
            known=r["created_at"].astimezone(ZONE).date().isoformat(),
        )
        for r in rows
    ]


def outcome(db, snapshot, symbols):
    """按市场日历逐期复合日涨跌幅。缺日或停牌不跳日，开盘模拟单列。"""
    day = date.fromisoformat(snapshot["spec"]["day"])
    market = snapshot["spec"]["market"]
    end = min(cutoff(datetime.now(ZONE)), day + timedelta(days=60))
    source = Source(db, market, end)
    days = [d for d in source.days if d > day]
    if day not in source.days or source.open is not True:
        calendar = {
            r["business_date"]: r["is_open"] for r in source.read("日历", start=day)
        }
        days = []
        cursor = day + timedelta(days=1)
        while cursor <= end and calendar.get(cursor) is not None and len(days) < 10:
            if calendar[cursor]:
                days.append(cursor)
            cursor += timedelta(days=1)
    full = snapshot["spec"]["mode"] == "full"
    source.days = [day, *days[:10]]
    bars = source.bars(set(symbols), full)
    benchmarks = CORE_INDICES.get(market, [])
    benchmark = benchmarks[0][1] if benchmarks else None
    closes = {
        r["business_date"]: r["close"]
        for r in source.read("指数", start=day)
        if r["index_id"] == benchmark and r["close"]
    }
    groups = defaultdict(list)
    for r in snapshot["stocks"]:
        if r["key"] in symbols:
            groups[r["key"]].extend(["角色 · " + role for role in r["roles"]])
            groups[r["key"]].extend(["题材 · " + name for name in r["themes"]])
    for r in snapshot["seats"]:
        if r["symbol"] in symbols and r["window"] == "单日" and r["code"]:
            groups[r["symbol"]].append("席位 · " + r["code"])
    samples = []
    for s in sorted(symbols):
        for n in (1, 3, 5, 10):
            path = [bars.get(d, {}).get(s) for d in days[:n]]
            reason = None
            gain = sim = None
            if len(path) < n:
                reason = "未到期或交易日历不足"
            elif any(not r or r["change_pct"] is None for r in path):
                reason = "停牌或缺少有效日线"
            else:
                factor = 1
                for row in path:
                    factor *= 1 + row["change_pct"]
                gain = factor - 1
                first = path[0]
                if (
                    first["high"] > first["low"]
                    and first["opening"]
                    and first["change_pct"] > -1
                ):
                    sim = (
                        factor
                        / (1 + first["change_pct"])
                        * first["closing"]
                        / first["opening"]
                        - 1
                    )
            base = (
                closes[days[n - 1]] / closes[day] - 1
                if len(days) >= n and day in closes and days[n - 1] in closes
                else None
            )
            adverse = low_open = None
            if path and path[0]:
                low_open = path[0].get("gap")
            if gain is not None and all(row.get("adverse") is not None for row in path):
                adverse = min(
                    prod(1 + v["change_pct"] for v in path[:j]) * (1 + row["adverse"])
                    - 1
                    for j, row in enumerate(path)
                )
            samples.append(
                {
                    "symbol": s,
                    "period": n,
                    "gain": gain,
                    "simulation": sim,
                    "benchmark": base,
                    "excess": gain - base if None not in (gain, base) else None,
                    "adverse": adverse,
                    "opening": low_open,
                    "basis": "不复权"
                    if any(row and row.get("basis") for row in path)
                    else "来源涨幅或参考价",
                    "reason": reason,
                }
            )
    strata = defaultdict(list)
    for row in samples:
        for label in ["全部", *sorted(set(groups[row["symbol"]]))]:
            strata[label, row["period"]].append(row)
    summary = []
    for (label, n), seq in sorted(
        strata.items(), key=lambda p: (p[0][0] != "全部", p[0])
    ):
        valid = [r["gain"] for r in seq if r["gain"] is not None]
        summary.append(
            {
                "group": label,
                "period": n,
                "average": avg(valid),
                "median": median(valid) if valid else None,
                "positive": avg(v > 0 for v in valid),
                "excess": avg(r["excess"] for r in seq),
                "valid": len(valid),
                "missing": len(seq) - len(valid),
                "worst": min(valid, default=None),
            }
        )
    return {"benchmark": benchmark, "samples": samples, "summary": summary}


def publish(db: Connection, data: Scope):
    """手动及自动复盘共享版本和提醒幂等键，调用者管理事务。"""
    # JSONB 读取后字段顺序可能变化。始终按公式的固定顺序生成版本和分项。
    data = data.model_copy(
        update={
            "weights": WEIGHTS | (data.weights or {}),
            "stock_weights": STOCK | (data.stock_weights or {}),
            "theme_weights": THEME | (data.theme_weights or {}),
        }
    )
    payload = jsonable_encoder(build(db, data, records(db, data.day)))
    if payload["blocked"]:
        return {"id": None, "payload": payload}
    key = digest(payload)
    args = (data.market, data.day, data.mode, key)
    result = db.execute(
        """INSERT INTO review_snapshot(market,day,scope,digest,payload)
       VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
        (*args, Jsonb(payload)),
    ).fetchone()
    if not result:
        result = db.execute(
            "SELECT id FROM review_snapshot WHERE market=%s AND day=%s AND scope=%s AND digest=%s",
            args,
        ).fetchone()
    else:
        for alert in payload["alerts"]:
            message = f"{data.day} {alert['code']} · {alert['symbol']} · {', '.join(alert['reasons'])} · 净额 {alert['net']}"
            db.execute(
                """INSERT INTO review_alert(snapshot_id,event_key,message) VALUES(%s,%s,%s)
                ON CONFLICT DO NOTHING""",
                (result["id"], digest([str(data.day), alert]), message),
            )
    return {"id": result["id"], "payload": payload}


def router(authenticated):
    """挂载于浏览器专用会话，数据归独立工作台唯一 owner。"""
    api = APIRouter(prefix="/api/v1/reviews")

    @api.get("")
    def index(db: Connection = authenticated):
        """缺表或缺列时提示核对迁移，保持事务回滚，不将异常当成空目录。"""
        try:
            return {
                "symbols": list_symbols(db),
                "weights": WEIGHTS,
                "stock_weights": STOCK,
                "theme_weights": THEME,
                "records": records(db, datetime.now(ZONE).date()),
                "versions": db.execute(
                    """SELECT id,market,day,scope,created_at,payload->'spec'->'symbols' AS symbols FROM review_snapshot ORDER BY id DESC LIMIT 200"""
                ).fetchall(),
                "cases": db.execute(
                    "SELECT id,snapshot_id,judgment,symbols,criteria,revealed_at FROM review_case ORDER BY id DESC LIMIT 200"
                ).fetchall(),
                "alerts": db.execute(
                    "SELECT * FROM review_alert ORDER BY id DESC LIMIT 100"
                ).fetchall(),
            }
        except (UndefinedTable, UndefinedColumn) as exc:
            raise HTTPException(503, "review_schema_unavailable") from exc

    @api.post("/records")
    def save(data: Record, db: Connection = authenticated):
        return db.execute(
            "INSERT INTO review_record(kind,label,payload) VALUES(%s,%s,%s) RETURNING id",
            (data.kind, data.label, Jsonb(data.model_dump(mode="json"))),
        ).fetchone()

    @api.post("/generate")
    def generate(data: Scope, db: Connection = authenticated):
        return publish(db, data)

    @api.get("/{version}")
    def read(version: int, db: Connection = authenticated):
        row = db.execute(
            "SELECT id,payload FROM review_snapshot WHERE id=%s", (version,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "review_missing")
        return row

    @api.post("/{version}/cases")
    def judge(version: int, data: Judgment, db: Connection = authenticated):
        snapshot = read(version, db)["payload"]
        allowed = {r["key"] for r in snapshot["stocks"]} | {
            r["symbol"] for r in snapshot["seats"]
        }
        if not set(data.symbols) <= allowed:
            raise HTTPException(422, "invalid_input")
        return db.execute(
            """INSERT INTO review_case(snapshot_id,judgment,symbols,criteria)
             VALUES(%s,%s,%s,%s) RETURNING id""",
            (version, data.judgment, sorted(set(data.symbols)), Jsonb(data.criteria)),
        ).fetchone()

    @api.post("/cases/{case_id}/reveal")
    def reveal(case_id: int, db: Connection = authenticated):
        row = db.execute(
            "SELECT * FROM review_case WHERE id=%s FOR UPDATE", (case_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "review_missing")
        if row["outcome"] is not None and all(
            item["gain"] is not None for item in row["outcome"]["samples"]
        ):
            return row["outcome"]
        result = outcome(db, read(row["snapshot_id"], db)["payload"], row["symbols"])
        db.execute(
            "UPDATE review_case SET revealed_at=coalesce(revealed_at,clock_timestamp()),outcome=%s WHERE id=%s",
            (Jsonb(result), case_id),
        )
        return result

    return api
