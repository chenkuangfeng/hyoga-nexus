"""定时方案仅入队，使用 Worker 的同一互斥和终态约束。"""

from psycopg.types.json import Jsonb


def schedule(db, day):
    """按已收盘日期推进，停机期间只补一次，避免重复生成相同实验。"""
    for plan in db.execute(
        "SELECT * FROM quant_plan WHERE next_run<=%s FOR UPDATE", (day,)
    ).fetchall():
        if plan["params"]["learning"].get("batch"):
            from .definitions import enqueue

            # next_run 记录基准日，按真实开市日计数，停机后最多补一次。
            markets = ["SH", "SZ"] + (
                ["BJ"] if plan["params"]["rules"]["include_bj"] else []
            )
            count = db.execute(
                """SELECT count(*) n,max(business_date) last FROM (
                SELECT business_date FROM trade_calendar WHERE market=ANY(%s) AND is_open AND business_date>%s AND business_date<=%s
                GROUP BY business_date HAVING count(DISTINCT market)=%s) d""",
                (markets, plan["next_run"], day, len(markets)),
            ).fetchone()
            if count["n"] >= plan["interval_days"] and count["last"] == day:
                from fastapi import HTTPException

                try:
                    enqueue(db, plan, day)
                except HTTPException as exc:
                    if exc.status_code != 422:
                        raise
                    # 自选为空时保留到期状态，后续调度重新解析。
                    continue
                db.execute(
                    "UPDATE quant_plan SET next_run=%s WHERE name=%s",
                    (day, plan["name"]),
                )
            continue
        params = {**plan["params"], "end": str(day)}
        db.execute(
            "INSERT INTO quant_experiment(request) VALUES(%s)",
            (
                Jsonb(
                    {"params": params, "rules": params["rules"], "plan": plan["name"]}
                ),
            ),
        )
        db.execute(
            "UPDATE quant_plan SET next_run=%s::date+interval_days WHERE name=%s",
            (day, plan["name"]),
        )


def schedule_signals(db, day):
    """多个场景订阅同系列时每天仅生成一份预测；失败不无限重试。"""
    from .signals import contract

    for row in db.execute(
        """SELECT m.id,m.through,m.artifact->'learning' learning,
        m.artifact->'universe' universe,s.contract,e.request
        FROM quant_scene s JOIN quant_model m ON m.scope=s.scope AND m.active
        JOIN quant_experiment e ON e.id=m.id
        WHERE s.automatic AND m.through<%s AND NOT EXISTS(
        SELECT 1 FROM quant_experiment q WHERE q.request->'params'->>'kind'='signal'
        AND q.request->'params'->>'version'=m.id::text AND q.request->'params'->>'end'=%s)""",
        (day, str(day)),
    ).fetchall():
        if row["contract"] != contract(row):
            continue
        markets = ["SH", "SZ"] + (["BJ"] if row["universe"]["include_bj"] else [])
        if db.execute(
            """SELECT count(DISTINCT market) n FROM trade_calendar
          WHERE market=ANY(%s) AND business_date=%s AND is_open""",
            (markets, day),
        ).fetchone()["n"] != len(markets):
            continue
        params = {
            **row["request"]["params"],
            "kind": "signal",
            "end": str(day),
            "version": row["id"],
        }
        db.execute(
            """INSERT INTO quant_experiment(request) VALUES(%s) ON CONFLICT DO NOTHING""",
            (Jsonb({"params": params, "rules": params["rules"], "scheduled": True}),),
        )
