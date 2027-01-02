"""统一计划的诊断视图及按当前授权补齐、重试。"""

from fastapi import Header, HTTPException

from . import engine, pools, recovery, universe
from .catalog import PUBLIC
from .plans import NAMES
from .public_catalog import DATASETS, DEFAULTS


def scope_label(plan, name, settings):
    """仅标注配置范围，实际名单由派发时的日历和本地数据决定。"""
    rule = plan.get("rules", {}).get(name, {})
    years = rule.get("years") or plan["years"]
    if plan["source"] == "csv":
        label = "本地 CSV"
        if plan.get("markets"):
            label += " " + "、".join(plan["markets"])
    elif plan.get("exchanges"):
        label = "全市场 " + "、".join(plan["exchanges"])
    elif name in PUBLIC:
        spec = DATASETS.get(name)
        kind = spec.scope if spec else None
        if name in universe.full_boards(plan):
            label = "全部行业" if kind in ("industry", "ths_industry") else "全部概念"
        elif kind in DEFAULTS:
            label = "、".join(plan.get("targets", {}).get(kind) or DEFAULTS[kind])
        else:
            label = "公共数据"
    elif rule.get("scope") == "market":
        label = "全市场"
    elif rule.get("scope") == "board":
        label = rule["board"]
    elif rule.get("scope") == "stocks" or plan.get("symbols"):
        label = f"指定 {len(rule.get('stocks') or plan['symbols'])} 只"
    else:
        dragon, picks, pending, watch = pools.pool_options(rule, settings)
        names = []
        if watch or rule.get("scope", "inherit") == "inherit":
            names.append("我的自选")
        if dragon:
            names.append(f"龙虎榜近 {dragon} 个交易日")
        if picks:
            names.append(f"每日精选近 {picks} 个交易日")
        if pending:
            names.append("待结算")
        label = " + ".join(names)
    return f"{label} · {years} 年"


def report(db, code, *, lock=False):
    """按当前计划的数据集授权核对最近任务和重试范围。"""
    if code not in NAMES:
        raise HTTPException(404, "not_found")
    settings = pools.settings(db)
    chosen = {}
    revisions = {}
    for row in db.execute(
        """SELECT code,dataset,updated_at,settings->'collection' plan FROM collection_dataset
           WHERE plan_code=%s ORDER BY dataset""" + (" FOR UPDATE" if lock else ""),
        (code,),
    ):
        revisions[row["code"]] = str(row["updated_at"])
        chosen[row["dataset"]] = row["code"], row["plan"]
    reports = {}
    rows = []
    for name, (key, plan) in chosen.items():
        if key not in reports:
            reports[key] = recovery.diagnose(db, key)
        info = reports[key]
        item = next(r for r in info["rows"] if r["dataset"] == name)
        rows.append(
            dict(
                item,
                dataset_key=key,
                base=info["base"],
                retryable=info["retryable"] and bool(item["failed"] or item["empty"]),
                wide=bool(plan.get("exchanges")),
                scope=scope_label(plan, name, settings),
            )
        )
    active = db.execute(
        "SELECT 1 FROM job WHERE dataset_key=ANY(%s) AND state IN ('queued','running') LIMIT 1",
        (list(reports),),
    ).fetchone()
    return {
        "snapshot": {
            "settings": settings,
            "updated": revisions,
            "jobs": {key: info["base"] for key, info in reports.items()},
        },
        "active": bool(active),
        "rows": rows,
        "retryable": any(r["retryable"] for r in rows),
        "limits": reports[chosen["六类池"][0]]["limits"]
        if "六类池" in chosen
        else None,
        "error": next((r["error"] for r in reports.values() if r["error"]), None),
    }


def register(app, authenticated):
    """读取和执行使用相同的计划数据集映射，禁止传入证券名单。"""

    @app.get("/api/v1/plans/{code}/diagnostics")
    def inspect(code: str, db=authenticated):
        return report(db, code)

    @app.post("/api/v1/plans/{code}/diagnostics", status_code=202)
    def submit(
        code: str,
        snapshot: dict,
        fill: str | None = None,

        retry: bool = False,
        retry_dataset: str | None = None,
        retry_job: int | None = None,
        idempotency_key: str = Header(min_length=1, max_length=100),
        db=authenticated,
    ):
        if retry == bool(fill):
            raise HTTPException(409, "invalid_input")
        if (retry_dataset is not None or retry_job is not None) and not (retry and retry_dataset and retry_job):
            raise HTTPException(409, "invalid_input")
        db.execute("SELECT code FROM collection_plan WHERE code=%s FOR UPDATE", (code,))
        data = report(db, code, lock=True)
        if snapshot != data["snapshot"]:
            raise HTTPException(409, "scope_changed")
        selected = {}
        for row in data["rows"]:
            if retry_dataset and (row["dataset"] != retry_dataset or row["base"] != retry_job):
                continue
            if (retry and row["retryable"]) or (
                fill == row["dataset"] and row["sources"]
            ):
                selected.setdefault(row["dataset_key"], []).append(row)
        if not selected:
            raise HTTPException(409, "scope_changed")
        ids = []
        for task, rows in selected.items():
            try:
                job = engine.enqueue(
                    db,
                    task,
                    f"diagnose:{code}:{task}:{idempotency_key}",
                    "manual",
                    fill=fill,
                    retry_from=rows[0]["base"] if retry else None,
                    plan_code=code,
                )
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            if not job:
                raise HTTPException(409, "busy_or_empty")
            ids.append(job)
        db.execute("UPDATE collection_plan SET last_run_at=now() WHERE code=%s", (code,))
        return {"ids": ids}
