"""从本地榜单识别事件，不遍历证券字典，不发起个股请求。"""

from datetime import date, timedelta

from psycopg import Connection
from psycopg.types.json import Jsonb

from .models import Options, Rule


def candidates(db: Connection, today: date, name: str, rule: Rule):
    """仅当日榜单可产生新事件。取当日真实快照，回采任务不扩池。"""
    if name == "关注席位":
        sql = """SELECT DISTINCT e.symbol FROM lhb_event e JOIN lhb_seat s
                 ON s.event_id=e.event_id AND s.business_date=e.business_date
                 JOIN job j ON j.id=e.job_id
                 WHERE e.business_date=%s AND s.dept_code=ANY(%s)"""
        value = rule.values
    elif name == "人气":
        sql = """SELECT DISTINCT r.symbol FROM hot_rank r JOIN job j ON j.id=r.job_id
                 WHERE r.business_date=%s AND r.rank<=%s"""
        value = rule.threshold
    else:
        condition, value = {
            "连板": ("p.pool='涨停' AND p.streak>=%s", rule.threshold),
            "重点题材": ("p.pool='涨停' AND p.industry=ANY(%s)", rule.values),
            "异动": ("abs(p.change_pct)>=%s", rule.threshold),
        }[name]
        sql = f"""SELECT DISTINCT p.symbol FROM limit_pool p JOIN job j ON j.id=p.job_id
                  WHERE p.business_date=%s AND {condition}"""
    return db.execute(
        sql + " AND NOT (j.payload ? 'snapshot') ORDER BY 1", (today, value)
    ).fetchall()


def calendar(db: Connection, today: date) -> dict:
    """按市场读取已知日期，只有连续已知的自然日区间才能用于授权。"""
    result = {}
    for r in db.execute(
        """SELECT market,calendar_date,is_open FROM trade_calendar
                        WHERE calendar_date<=%s AND is_open IS NOT NULL ORDER BY calendar_date DESC""",
        (today,),
    ):
        result.setdefault(r["market"], {})[r["calendar_date"]] = r["is_open"]
    return result


def active_hits(
    db: Connection, options: Options, today: date, *, update=False
) -> list[dict]:
    """保留未到期成员，按优先级填充剩余名额。事件主键防止重放续期。"""
    if update:
        for name, rule in options.rules.items():
            if not rule.enabled:
                continue
            for row in candidates(db, today, name, rule):
                if row["symbol"]:
                    db.execute(
                        """INSERT INTO research_hit(rule,symbol,day,settings)
                        VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (name, row["symbol"], today, Jsonb(rule.model_dump())),
                    )
    hits = db.execute("SELECT * FROM research_hit ORDER BY day DESC, symbol").fetchall()
    if not hits:
        return []
    calendars = calendar(db, today)
    admitted = set()
    members = {}

    def order(hit):
        rule = options.rules.get(hit["rule"])
        return (
            not hit["admitted"],
            -(rule.priority if rule else 0),
            hit["created_at"],
            hit["symbol"],
        )

    for h in sorted(hits, key=order):
        name, symbol, day = h["rule"], h["symbol"], h["day"]
        rule = options.rules.get(name)
        if not rule or not rule.enabled:
            h["status"] = "disabled"
            continue
        days = calendars.get(symbol[:2], {})
        count = sum(v for d, v in days.items() if day <= d <= today)
        h["elapsed"] = count
        if count > h["settings"]["lifetime"]:
            h["status"] = "expired"
            continue
        if (
            day > today
            or not days.get(day)
            or sum(day <= d <= today for d in days) != (today - day).days + 1
        ):
            h["status"] = "calendar_missing"
        elif count == h["settings"]["lifetime"] and not days[today]:
            h["status"] = "expired"
        elif symbol not in admitted and len(admitted) >= options.cap:
            h["status"] = "global_limit"
        elif (
            symbol not in members.setdefault(name, set())
            and len(members[name]) >= rule.limit
        ):
            h["status"] = "rule_limit"
        else:
            admitted.add(symbol)
            members[name].add(symbol)
            h["status"] = "active"
            if update and not h["admitted"]:
                db.execute(
                    "UPDATE research_hit SET admitted=true WHERE rule=%s AND symbol=%s AND day=%s",
                    (name, symbol, day),
                )
                h["admitted"] = True
            history = h["settings"]["history"]
            start = today
            while start in days:
                history -= int(days[start])
                if not history:
                    break
                start -= timedelta(days=1)
            h["start"] = start if not history else None
    return hits
