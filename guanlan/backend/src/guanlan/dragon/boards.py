"""披露日同花顺原值。仅查询本地已授权范围，不触发外部采集。"""

from datetime import date

from psycopg import Connection

from ..collection.query import browse_scope
from ..collection.relations import relations
from ..collection.tables import table_name


def board_evidence(db: Connection, symbol: str, day: date) -> list[dict]:
    """按当日详情代码和名称关联，不把个股概念当作整板名单。未匹配项保留名称。"""

    def subjects(dataset):
        scope = browse_scope(db, dataset, "", day, day, 1)
        # None 表示已授权全部目录，空数组表示没有可读项目。
        if not scope or not scope["lo"] <= day <= scope["hi"]:
            return []
        return scope["subjects"]

    result = []
    for kind in ("行业", "概念"):
        daily = "同花顺" + kind + "日线"
        boards = {}
        methods = {}
        dates = {}
        for row in relations(
            db, kind, date.min, day, latest=True, stock_code=symbol[3:]
        ):
            if row["symbol"] and row["symbol"] != symbol:
                continue
            name, code = row["subject"], row["board_code"]
            dates[name] = row["business_date"]
            if name in boards and boards[name] != code:
                boards[name] = None
                methods[name] = "conflict"
            else:
                boards[name] = code
                methods[name] = row["method"]
        if not boards:
            continue
        allowed = subjects(daily)
        quotes = {
            (row["subject"], row["board_code"]): row
            for row in db.execute(
                f"""SELECT subject,board_code,quote_code,opening,high,low,closing,volume,amount
                    FROM {table_name(daily)}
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
                    method=methods[name],
                    member_day=dates[name],
                    inflow_yi=flow.get("inflow_yi"),
                    outflow_yi=flow.get("outflow_yi"),
                    flow_net_yi=flow.get("flow_net_yi"),
                    flow_leader=flow.get("leader"),
                    **{
                        key: quote.get(key)
                        for key in (
                            "quote_code",
                            "opening",
                            "high",
                            "low",
                            "closing",
                            "volume",
                            "amount",
                        )
                    },
                )
            )
    return result
