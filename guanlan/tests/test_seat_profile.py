"""隔离库验证旧标注迁移与资料版本边界。"""

from datetime import date

from alembic import command
from alembic.config import Config
from guanlan.dragon.profiles import profile_labels, save_profile


def test_profile_upgrade(cfg):
    """保留旧名称、证据和日期，迁移不产生虚构评分，未标类型保持未知。"""
    config = Config("alembic.ini")
    command.downgrade(config, "058")
    with cfg.db() as db:
        db.execute("""INSERT INTO dragon_alias(code,since,until_day,label,evidence,confidence,updated_at)
            VALUES ('A','2025-01-01','2025-12-31','游资：甲','资料一',80,'2025-01-01 08:00+08'),
                   ('A','2025-02-01','2025-03-31','机构:乙','资料二',60,now()),
                   ('B','2025-01-01','2025-12-31','待确认','资料三',40,now())""")
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    day = date(2025, 3, 1)
    with cfg.db() as db:
        assert (
            db.execute("SELECT to_regclass('dragon_alias') AS old").fetchone()["old"]
            is None
        )
        rows = db.execute(
            "SELECT * FROM dragon_seat_profile ORDER BY code,since"
        ).fetchall()
        assert [(r["seat_type"], r["seat_name"]) for r in rows] == [
            ("游资", "甲"),
            ("机构", "乙"),
            (None, "待确认"),
        ]
        assert all(r["score"] is None and r["trading_style"] is None for r in rows)
        assert rows[0]["updated_at"].timestamp() == 1735689600
        assert rows[0]["confidence"] == 80 and rows[0]["evidence"] == "资料一"
        assert profile_labels(db, day, day)[0]["label"] == "机构：乙"
        save_profile(db, "A", date(2025, 2, 1), day, "游资：丙", "修订", 90)
        assert profile_labels(db, day, day)[0]["label"] == "游资：丙"
        end = date(2025, 4, 1)
        assert [
            r["label"] for r in profile_labels(db, end, end) if r["code"] == "A"
        ] == ["游资：甲"]
    command.downgrade(config, "058")
    with cfg.db() as db:
        assert (
            db.execute(
                "SELECT label FROM dragon_alias ORDER BY since DESC LIMIT 1"
            ).fetchone()["label"]
            == "游资：丙"
        )
    command.upgrade(config, "head")
