"""逐来源、数据集、市场核对已登记能力和实际采集证据，禁止隐式联网。"""

from psycopg import Connection

from . import catalog, licensed


def routes():
    """枚举显式可选的采集入口。自动择源是策略，衍生数据只归本地或导入。"""
    for dataset in sorted(catalog.PRIMARY_PLAN):
        providers = ("local",) if dataset in catalog.DERIVED else catalog.FEEDS
        for provider in (*providers, "csv"):
            for market in catalog.markets(provider, dataset):
                yield provider, dataset, market


def report(db: Connection) -> list[dict]:
    """仅统计保留的尝试。多来源子项无独立实收计数时不推断由哪个入口返回。"""
    credentials = {r["name"] for r in db.execute("SELECT name FROM provider_secret")}
    disabled = set(
        db.execute("SELECT options FROM collection_sources")
        .fetchone()["options"]
        .get("disabled", [])
    )
    rows = {}

    def entry(key):
        if key not in rows:
            provider, ds, market = key
            state = "已登记"
            if provider in disabled:
                state = "已禁用"
            elif provider in licensed.NAMES and provider not in credentials:
                state = "缺凭据"
            elif provider == "baostock" and not catalog.HAS_BAOSTOCK:
                state = "缺依赖"
            rows[key] = {
                "provider": provider,
                "name": catalog.SOURCES.get(
                    provider, "本地计算" if provider == "local" else provider
                ),
                "dataset": ds,
                "market": market,
                "configuration": state,
                "attempts": 0,
                "failed": 0,
                "empty": 0,
                "received": 0,
                "latest": None,
                "error": None,
            }
        return rows[key]

    snapshot = db.execute(
        "SELECT checked_at,metrics FROM source_quality_snapshot"
    ).fetchone()
    metrics = snapshot["metrics"] if snapshot else {}
    for key in routes():
        row = entry(key)
        ds = key[1]
        row["checked_at"] = (
            snapshot["checked_at"] if snapshot and ds in metrics else None
        )
        row["check"] = (
            "未检查"
            if ds not in metrics
            else "检查失败"
            if metrics[ds] is None
            else "无记录"
        )
    for ds, groups in metrics.items():
        for group in groups or []:
            provider = group["provider"]
            key = (
                "tencent" if provider == "tencent_web" else provider,
                ds,
                group["venue"],
            )
            if key not in rows:
                entry(key)["configuration"] = "目录外记录"
            row = rows[key]
            for field in ("records", "invalid"):
                row[field] = row.get(field, 0) + group[field]
            row["checked_at"] = snapshot["checked_at"]
            row["check"] = "缺必填项" if row["invalid"] else "必填齐全"
            if group.get("boundary_mismatch") or group.get("calendar_gaps"):
                row["progress_issue"] = "实收边界超出本地范围" if group.get("boundary_mismatch") else ""
                if group.get("missing_members"):
                    row["progress_issue"] = f"已有采集进度但缺少成员关系的股票 {group['missing_members']} 只"
                if group.get("calendar_gaps"):
                    row["progress_issue"] += f" 日历缺 {group['calendar_gaps']} 天"
                row["check"] = "进度异常"
            for field, choose in (("first_day", min), ("last_day", max)):
                if group[field]:
                    row[field] = choose(row.get(field, group[field]), group[field])

    for job in db.execute("""SELECT id,finished_at,result FROM job
          WHERE kind='collection' AND finished_at IS NOT NULL
          ORDER BY finished_at DESC,id DESC LIMIT 100"""):
        for item in reversed(job["result"] or []):
            attempts = item.get("attempts") or []
            for attempt in reversed(attempts):
                provider = attempt["provider"]
                key = (
                    "tencent" if provider == "tencent_web" else provider,
                    item.get("dataset") or "未归属",
                    item.get("market") or "—",
                )
                if key not in rows:
                    entry(key)["configuration"] = "目录外记录"
                row = rows[key]
                row["attempts"] += 1
                error = attempt.get("error")
                count = attempt.get(
                    "received", item.get("received") if len(attempts) == 1 else None
                )
                if error == "no_data" or (not error and count == 0):
                    row["empty"] += 1
                elif error:
                    row["failed"] += 1
                elif count is not None and count > 0:
                    row["received"] += 1
                if not row["latest"]:
                    row["latest"] = job["finished_at"]
                    row["job"] = job["id"]
                if error and not row["error"]:
                    row["error"] = error
    return sorted(
        rows.values(),
        key=lambda r: (
            -r["failed"],
            -r["empty"],
            -r["attempts"],
            r["dataset"],
            r["provider"],
            r["market"],
        ),
    )
