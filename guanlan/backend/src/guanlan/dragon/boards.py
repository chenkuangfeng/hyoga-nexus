"""披露日同花顺原值。仅查询本地已授权范围，不触发外部采集。"""

from datetime import date

from psycopg import Connection

from ..collection.query import browse_scope
from ..collection.tables import table_name


def board_evidence(db: Connection, symbol: str, day: date) -> list[dict]:
    """按当日详情代码和名称关联，不把个股概念当作整板名单。未匹配项保留名称。"""

    def subjects(dataset):
        scope = browse_scope(db, dataset, "", day, day, 1)
        # None 表示已授权全部目录，空数组表示没有可读项目。
        if not scope or not scope["lo"] <= day <= scope["hi"]:
            return []
        return scope["subjects"]

    names = {}
    scope = browse_scope(db, "同花顺个股概念", symbol, day, day, 1)
    if scope and scope["lo"] <= day <= scope["hi"] and symbol in scope["symbols"]:
        for row in db.execute(
            """SELECT extra -> 'original' -> '概念映射' AS items
               FROM public_ths_stock_concepts
               WHERE provider='ths' AND symbol=%s AND business_date=%s""",
            (symbol, day),
        ):
            for item in row["items"] or []:
                names[item["name"]] = item["code"]

    industries = {}
    scope = browse_scope(db, "同花顺个股行业", symbol, day, day, 1)
    if scope and scope["lo"] <= day <= scope["hi"] and symbol in scope["symbols"]:
        for row in db.execute(
            """SELECT sector_l2 FROM public_ths_stock_industry
               WHERE provider='ths' AND symbol=%s AND business_date=%s""",
            (symbol, day),
        ):
            if row["sector_l2"]:
                industries[row["sector_l2"]] = None
        if industries and subjects("同花顺板块目录") != []:
            for row in db.execute(
                """SELECT name,min(board_code) AS code FROM public_ths_directory
                   WHERE provider='ths' AND board_type='industry' AND business_date=%s
                   AND name=ANY(%s) GROUP BY name HAVING count(DISTINCT board_code)=1""",
                (day, list(industries)),
            ):
                industries[row["name"]] = row["code"]
    result = []
    for kind in ("行业", "概念"):
        members = "同花顺" + kind + "成员"
        snapshots = "同花顺" + kind + "快照"
        allowed = subjects(members)
        boards = dict(names if kind == "概念" else industries)
        if allowed != []:
            for row in db.execute(
                f"""SELECT subject,board_code FROM {table_name(members)}
                    WHERE market='SH' AND provider='ths' AND business_date=%s AND stock_code=%s
                    AND (%s::text[] IS NULL OR subject=ANY(%s::text[]))""",
                (day, symbol[3:], allowed, allowed),
            ):
                # 同一名称的代码冲突时不合并行情。
                name, code = row["subject"], row["board_code"]
                boards[name] = code if boards.get(name) in (None, code) else None
        if not boards:
            continue
        allowed = subjects(snapshots)
        quotes = {
            (row["subject"], row["board_code"]): row
            for row in db.execute(
                f"""SELECT subject,board_code,quote_code,change_pct,gain_rank,
                           rising,falling,net_yi,amount_yi,leader
                    FROM {table_name(snapshots)}
                    WHERE market='SH' AND provider='ths' AND business_date=%s
                    AND subject=ANY(%s) AND (%s::text[] IS NULL OR subject=ANY(%s::text[]))""",
                (day, list(boards), allowed, allowed),
            )
        }
        funds = "同花顺" + kind + "资金首页"
        flows = {}
        if subjects(funds) != []:
            flows = {
                (row["name"], row["board_code"]): row
                for row in db.execute(
                    f"""SELECT name,board_code,inflow_yi,outflow_yi,flow_net_yi,leader
                        FROM {table_name(funds)}
                        WHERE market='SH' AND provider='ths' AND business_date=%s
                        AND subject='即时首页' AND name=ANY(%s)""",
                    (day, list(boards)),
                )
            }
        for name, code in sorted(
            boards.items(), key=lambda pair: (pair not in quotes, pair[0])
        ):
            flow = flows.get((name, code), {})
            quote = quotes.get((name, code), {})
            result.append(
                dict(
                    kind=kind,
                    name=name,
                    code=code,
                    inflow_yi=flow.get("inflow_yi"),
                    outflow_yi=flow.get("outflow_yi"),
                    flow_net_yi=flow.get("flow_net_yi"),
                    flow_leader=flow.get("leader"),
                    **{
                        key: quote.get(key)
                        for key in (
                            "quote_code",
                            "change_pct",
                            "gain_rank",
                            "rising",
                            "falling",
                            "net_yi",
                            "amount_yi",
                            "leader",
                        )
                    },
                )
            )
    return result
