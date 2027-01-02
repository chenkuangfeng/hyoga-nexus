"""隔离测试库中构造确定日期的板块和成员。"""

from guanlan.collection.membership import save


def directory(db, n, source="ths"):
    save(
        db,
        1,
        "板块目录",
        source,
        [
            dict(
                name=f"板块{i}",
                board_code=str(i),
                board_type="industry",
                _d="2026-01-01",
            )
            for i in range(1, n + 1)
        ],
    )


def member(db, symbol, day, name, code=None):
    job = db.execute("SELECT min(id) id FROM job").fetchone()["id"]
    r = dict(
        _s=symbol,
        security_id=symbol,
        _d=day,
        sector_l1="一级",
        sector_l2=name,
        concepts=name,
        _extra={"original": {"概念映射": [dict(name=name, code=code)]}},
    )
    written = save(db, job, "概念成员" if code else "行业成员", "ths", [r])
    db.execute(
        """UPDATE board_membership SET created_at=%s::date::timestamp AT TIME ZONE 'Asia/Shanghai'
         WHERE symbol=%s AND board_id IN (SELECT id FROM board_master WHERE name=%s)
         AND created_at::date>%s""",
        (day, symbol, name, day),
    )
    return written
