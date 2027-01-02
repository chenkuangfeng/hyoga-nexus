"""手动识别当前窗口的可追踪席位。只更新资料，不采集行情、不推测匿名机构。"""

from collections import Counter, defaultdict
from datetime import date, timedelta

from psycopg import Connection

from ..review.seats import anonymous_institution, window_disclosures
from ..review.source import Source
from .seat_directory import Directory, classify, key, load_directory


def recognize(db: Connection, market: str, day: date, window: int) -> dict:
    """按与席位列表相同的单日披露取样，同码多名不自动选取其中一个。"""
    source = Source(db, market, day)
    start = source.days[-window:][0]
    _, _, rows = window_disclosures(source, start)
    names = defaultdict(set)
    institutions = set()
    for row in rows:
        if row["conflict"] or row["window"] != "单日":
            continue
        if anonymous_institution(row["name"]):
            institutions.add(row["symbol"])
        elif row["code"]:
            names[row["code"]].add(key(row["name"]))
    directory = load_directory(day) if names else Directory(None, "无可识别代码", {})
    counts = update_profiles(db, names, day, directory) if names else {}
    return dict(
        market=market,
        day=day,
        start=start,
        total=len(names),
        institutions=len(institutions),
        source=directory.source,
        directory_day=directory.day,
        **counts,
    )


def update_profiles(
    db: Connection, names: dict[str, set[str]], day: date, directory: Directory
) -> dict:
    """同日更新幂等，跨日变化另建版本。人工资料优先，自动版本不得越过未来标注。"""
    # 远端读取已结束，短暂串行化写入，避免并发人工保存被自动更新覆盖。
    db.execute("LOCK TABLE dragon_seat_profile IN SHARE ROW EXCLUSIVE MODE")
    versions = defaultdict(list)
    for row in db.execute(
        """SELECT * FROM dragon_seat_profile WHERE code=ANY(%s) AND until_day>=%s
           ORDER BY automatic,since DESC""",
        (list(names), day),
    ):
        versions[row["code"]].append(row)
    counts = Counter()
    kinds = Counter()
    changes = []
    for code, values in names.items():
        history = versions[code]
        current = next((r for r in history if r["since"] <= day), None)
        if current and (
            not current["automatic"]
            or current["score"] is not None
            or current["trading_style"] is not None
        ):
            counts["protected"] += 1
            continue
        if len(values) != 1:
            counts["conflicts"] += 1
            continue
        match, conflict = classify(next(iter(values)), directory)
        if not match:
            counts["conflicts" if conflict else "unknown"] += 1
            continue
        stamp = directory.day if match.kind in ("游资", "量化") else None
        if (
            current
            and current["directory_day"]
            and stamp
            and current["directory_day"] > stamp
        ):
            counts["protected"] += 1
            continue
        kinds[match.kind] += 1
        if current and (
            current["seat_type"],
            current["seat_name"],
            current["evidence"],
        ) == (match.kind, match.name, match.evidence):
            counts["unchanged"] += 1
            continue
        end = min(
            (r["since"] - timedelta(days=1) for r in history if r["since"] > day),
            default=date.max,
        )
        changes.append(
            (
                code,
                day,
                end,
                match.kind,
                match.name,
                match.evidence,
                match.confidence,
                stamp,
            )
        )
        counts["updated" if current else "created"] += 1

    if changes:
        with db.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO dragon_seat_profile
                   (code,since,until_day,seat_type,seat_name,evidence,confidence,directory_day,automatic)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,true)
                   ON CONFLICT(code,since) DO UPDATE SET seat_type=excluded.seat_type,
                     seat_name=excluded.seat_name,evidence=excluded.evidence,
                     confidence=excluded.confidence,directory_day=excluded.directory_day,
                     until_day=excluded.until_day,updated_at=clock_timestamp()
                   WHERE dragon_seat_profile.automatic""",
                changes,
            )
    return {"counts": dict(counts), "kinds": dict(kinds)}
