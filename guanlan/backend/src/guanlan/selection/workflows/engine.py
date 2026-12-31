"""规则候选、可选量化排序、事件确认与最终风险限制。"""

from datetime import datetime, time

from ...market.windows import ZONE
from ...quant.basket import values
from ..engine import Rules, diversify
from ..store import Gap, calendar, publish


def select(pool, rules, spec, quant, events):
    """仅通过专项门槛的候选用三日标签。末步统一执行行业及名额约束。"""
    keep = []
    removed = []
    for row in pool:
        s = row["symbol"]
        row["quant"] = quant.get(s)
        row["event"] = events.get(s)
        row["horizon"] = 3 if row["event"] else 5
        if row.get("screened_out"):
            row["excluded"] = "条件策略未通过"
        elif spec["factors"] and (
            not row["quant"] or row["quant"]["score"] < spec["minimum"]
        ):
            row["excluded"] = "量化分不足或缺失"
        elif spec["mode"] == "event" and not row["event"]:
            row["excluded"] = "未入龙虎榜专项精选"
        else:
            keep.append(row)
            continue
        removed.append(row)

    def order(r):
        keys = (r["horizon"], -(r["quant"] or {}).get("score", 0))
        return keys if spec.get("priority", "event") == "event" else keys[::-1]

    keep.sort(key=order)
    return diversify(keep, rules) + removed


def screen(db, day, spec, pool):
    """条件策略读保存时的快照，筛选日期随流程日移动。缺数与明确不命中分开。"""
    from ...screening.catalog import Screen
    from ...screening.engine import run

    if not spec.get("filters"):
        return
    for row in pool:
        row["matched"] = []
    for item in spec["filters"]:
        params = Screen(**item["spec"]).model_copy(update={"as_of": day})
        hits = {r["symbol"]: r for r in run(db, params)["rows"]}
        for row in pool:
            result = hits.get(row["symbol"])
            if result and (result["day"] != day or result["status"] == "missing"):
                raise Gap(f"{item['name']} 在 {row['symbol']} 缺当日输入")
            if result and result["status"] == "hit":
                row["matched"].append(item["name"])
    for row in pool:
        row["screened_out"] = len(row["matched"]) < (
            len(spec["filters"]) if spec["logic"] == "all" else 1
        )


def calculate(db, day, spec, checkpoint=None, save=None):
    """按完成的规则、事件和因子步骤恢复。各步只读该日数据，保存版本与中间结果。"""
    rules = Rules(**spec["rules"])
    state = checkpoint or {}
    if "pool" not in state:
        days = calendar(db, day, rules.include_bj)
        if days[-1] != day:
            raise Gap("非交易日")
        run = publish(db, days, rules)
        report = db.execute(
            "SELECT report FROM selection_run WHERE id=%s", (run,)
        ).fetchone()["report"]
        screen(db, day, spec, report["pool"])
        state.update(
            run=run, pool=report["pool"], counts=report["counts"], total=report["total"]
        )
        if save:
            save(state)
    if "events" not in state:
        state["events"] = event_candidates(db, day, spec, state["pool"])
        if save:
            save(state)
    if "quant" not in state:
        quant = values(db, day, rules.include_bj, spec["factors"])
        if spec["factors"] and not quant:
            raise Gap("量化截面不足")
        state["quant"] = {
            r["symbol"]: quant[r["symbol"]]
            for r in state["pool"]
            if r["symbol"] in quant
        }
        if save:
            save(state)
    items = select(state["pool"], rules, spec, state["quant"], state["events"])
    return {
        "run": state["run"],
        "items": items,
        "counts": state["counts"],
        "total": state["total"],
    }


def event_candidates(db, day, spec, pool):
    """逐市场使用当日最后一个完整专项榜，禁止沿用旧日结果。"""
    events = {}
    if spec["mode"] != "normal":
        for market in sorted({r["symbol"][:2] for r in pool}):
            row = db.execute(
                """SELECT edition,payload->'selected' items,payload->'warnings' warnings
                FROM dragon_report WHERE market=%s AND day=%s ORDER BY edition DESC LIMIT 1""",
                (market, day),
            ).fetchone()
            if not row or row["warnings"]:
                raise Gap(f"{market} 当日龙虎榜未发布或存在覆盖风险")
            for r in row["items"]:
                events[r["symbol"]] = {
                    "edition": row["edition"],
                    "score": r.get("score"),
                    "style": r.get("style"),
                }
    return events


def release(db, row):
    """只允许当日收盘后至下一交易日开盘前发布，历史运行仅供回放。"""
    day = row["day"]
    now = datetime.now(ZONE)
    if not row["spec"].get("validation"):
        raise Gap("正式发布需选择通过独立测试的策略版本")
    if now.date() > day:
        from datetime import timedelta

        dates = db.execute(
            """SELECT business_date,bool_or(is_open) opened,count(*) n FROM trade_calendar
            WHERE market=ANY(%s) AND business_date>%s AND business_date<=%s GROUP BY 1 ORDER BY 1""",
            (
                ["SH", "SZ"] + (["BJ"] if row["spec"]["rules"]["include_bj"] else []),
                day,
                now.date(),
            ),
        ).fetchall()
        expected = day + timedelta(days=1)
        for r in dates:
            if r["business_date"] != expected or r["n"] != 2 + int(
                row["spec"]["rules"]["include_bj"]
            ):
                raise Gap("缺交易日历")
            if r["opened"] and now >= datetime.combine(expected, time(9, 30), ZONE):
                raise Gap("已过发布窗口，仅允许回放")
            expected += timedelta(days=1)
        if expected <= now.date():
            raise Gap("缺交易日历")
    db.execute("LOCK TABLE pick_release IN SHARE ROW EXCLUSIVE MODE")
    if db.execute("SELECT 1 FROM pick_release WHERE id=%s", (row["id"],)).fetchone():
        return
    db.execute("UPDATE pick_release SET active=false WHERE day=%s AND active", (day,))
    db.execute(
        "INSERT INTO pick_release(id,day,run_id) VALUES(%s,%s,%s)",
        (row["id"], day, row["result"]["run"]),
    )
