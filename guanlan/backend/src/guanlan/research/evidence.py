"""按公开时间或系统观测时间切片，冻结不可变的修订 ID 清单。"""

from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, Field

from ..collection.catalog import OWNER, PUBLIC, SCHEMA
from ..collection.query import browse_scope
from ..collection.tables import strategy_of
from ..market.windows import ZONE
from ..watchlist import SymbolStr
from . import cache, planner
from .models import Options


class Query(BaseModel, extra="forbid"):
    """每次限定单个市场、一个数据集及日期范围。"""

    dataset: str
    market: Literal["SH", "SZ", "BJ", "HK"]
    symbol: SymbolStr | None = None
    start: date
    end: date
    as_of: AwareDatetime
    mode: Literal["public", "system"]
    limit: int = Field(default=100, ge=1, le=500)


def check(db, q, *, replay=False):
    """查询和重读都检查当前计划/授权，不把已撤销的池外权限变成永久读权。"""
    now = datetime.now(ZONE)
    if (
        q.dataset not in OWNER
        or q.start > q.end
        or q.as_of > now
        or q.end > q.as_of.astimezone(ZONE).date()
        or (q.symbol and q.symbol[:2] != q.market)
        or (q.dataset not in PUBLIC and not q.symbol)
    ):
        raise HTTPException(422, "invalid_input")
    if (
        not replay
        and strategy_of(q.dataset) == "daily_latest"
        and q.dataset != "六类池"
        and q.as_of.astimezone(ZONE).date() < now.date()
    ):
        raise HTTPException(409, "no_historical_snapshot")
    scope = browse_scope(db, q.dataset, q.symbol or "", q.start, q.end, 1)
    if (
        scope
        and q.market in scope["markets"]
        and scope["lo"] <= q.start
        and scope["hi"] >= q.end
        and (not scope["symbols"] or q.symbol in scope["symbols"])
    ):
        return
    windows, *_ = planner.needs(
        db, Options.model_validate(planner.control(db)["options"]), now
    )
    for (symbol, ds, _), ranges in windows.items():
        if (
            q.symbol == symbol
            and q.dataset == ds
            and any(a <= q.start and b >= q.end for a, b in ranges)
        ):
            return
    raise HTTPException(403, "scope_changed")


def release(r):
    """无时分秒的公告保守到次日生效。更正不得沿用首次公告时间。"""
    doc = r["body"]
    extra = doc.get("extra", {})
    observed = r["observed"]
    if r["removed"]:
        return observed
    published = doc.get("published_at") or extra.get("published_at")
    filing = doc.get("filing_date") or extra.get("filing_date")
    try:
        if published:
            stamp = datetime.fromisoformat(str(published))
            if stamp.tzinfo and (r["previous"] is None or stamp > r["previous"]):
                return stamp
        if r["previous"] is not None:
            return observed
        if filing:
            return datetime.combine(
                date.fromisoformat(str(filing)[:10]) + timedelta(days=1), time.min, ZONE
            )
        if r["dataset"] == "日线":
            return datetime.combine(r["day"], time(18), ZONE)
    except (ValueError, OverflowError):
        pass
    return observed


def freeze(db, q):
    """先按时点筛选再选各业务键最后版本，删除标记防止旧事实复活。"""
    check(db, q)
    selected = {}
    sql = """WITH history AS (
          SELECT *,lag(observed) OVER(PARTITION BY market,identity_key ORDER BY id) AS previous
          FROM research_revision WHERE dataset=%s AND market=%s AND (%s='' OR symbol=%s))
          SELECT * FROM history WHERE day<=%s OR previous IS NOT NULL ORDER BY id"""
    with db.cursor(name="research_read") as cursor:
        cursor.execute(
            sql, (q.dataset, q.market, q.symbol or "", q.symbol or "", q.end)
        )
        for r in cursor:
            if q.mode == "system" and r["observed"] > q.as_of:
                continue
            if release(r) > q.as_of:
                continue
            key = r["identity_key"]
            if r["removed"] or not q.start <= r["day"] <= q.end:
                selected.pop(key, None)
            else:
                selected[key] = (r["day"], r["id"])
    ids = [i for _, i in sorted(selected.values(), reverse=True)[: q.limit]]
    spec = q.model_dump(mode="json")
    spec["matched"] = len(selected)
    # 尝试结果可能在任务结束后改变。快照内固化当前的降级信息。
    notes = {}
    for item in db.execute(
        """SELECT r.id,r.symbol,r.market,j.result FROM research_revision r
                  JOIN job j ON j.id=(r.body->>'job_id')::bigint WHERE r.id=ANY(%s::bigint[])""",
        (ids,),
    ):
        notes[str(item["id"])] = [
            a["error"]
            for part in item["result"] or []
            if part.get("dataset", q.dataset) == q.dataset
            and (
                part.get("symbol") == item["symbol"]
                or part.get("market") == item["market"]
            )
            for a in part.get("attempts", [])
            if a.get("error")
        ]
    row = db.execute(
        "INSERT INTO research_snapshot(query,evidence,notes) VALUES(%s,%s,%s) RETURNING id",
        (Jsonb(spec), ids, Jsonb(notes)),
    ).fetchone()
    cache.protect(db, row["id"], ids)
    return read(db, row["id"])


def read(db, identifier):
    """从固定 ID 清单返回输入和来源，不用当前行情替换证据。"""
    snap = db.execute(
        "SELECT * FROM research_snapshot WHERE id=%s", (identifier,)
    ).fetchone()
    if not snap:
        raise HTTPException(404, "not_found")
    params = dict(snap["query"])
    params.pop("matched")
    q = Query.model_validate(params)
    check(db, q, replay=True)
    notes = snap.pop("notes")
    rows = []
    for r in db.execute(
        """SELECT r.* FROM unnest(%s::bigint[]) WITH ORDINALITY u(id,n)
        JOIN research_revision r ON r.id=u.id ORDER BY n""",
        (snap.pop("evidence"),),
    ):
        doc = r["body"]
        facts = {**doc.pop("extra", {}), **doc}
        if q.dataset == "日线":
            facts.update(
                open=doc["opening"],
                close=doc["closing"],
                security_id=r["symbol"],
                trade_date=r["day"],
            )
        errors = notes.get(str(r["id"]), [])
        # 只投影字典字段，第三方正文与 CSV 未知列不能进入对外证据。
        facts = {
            key: facts[key]
            for key in (
                *SCHEMA[q.dataset]["fields"],
                "filing_date",
                "published_at",
                "currency",
                "adjust",
            )
            if key in facts
        }
        rows.append(
            {
                "evidence_id": r["id"],
                "provider": doc["provider"],
                "market": r["market"],
                "symbol": r["symbol"],
                "as_of": q.as_of,
                "day": r["day"],
                "filing_date": facts.get("filing_date"),
                "fetched_at": doc.get("fetched_at") or doc.get("updated_at"),
                "currency": facts.get("currency"),
                "adjust": facts.get("adjust"),
                "is_degraded": bool(errors),
                "errors": errors,
                "missing": [
                    k for k in SCHEMA[q.dataset]["fields"] if facts.get(k) is None
                ],
                "facts": facts,
            }
        )
    snap["rows"] = rows
    # 仅有空结果不能断言发行人没有披露。已确认的缺季标志来自具体来源。
    snap["reason"] = None if rows else "no_visible_data"
    return snap
