"""隔离仓库验证清单、事务、分区和 DuckDB 读取。"""

from datetime import date
from decimal import Decimal

import pytest
from guanlan import warehouse
from guanlan.collection.tables import DATASET_TABLES
from psycopg.types.json import Jsonb

DAY = date(2026, 1, 2)
CODE = "SH.600001"
SCOPE = {
    "markets": ["SH"],
    "symbols": [CODE],
    "filter": "",
    "subjects": None,
    "lo": DAY,
    "hi": DAY,
    "offset": 0,
}


def daily(db):
    db.execute(
        """INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','sample','{}','succeeded')"""
    )
    db.execute(
        """INSERT INTO daily_bar(symbol,day,fetched_at,provider,currency,adjust,opening,high,low,closing,job_id)
                   VALUES (%s,%s,now(),'csv','CNY','none',10,11,9,10.1234567890123456789,1)""",
        (CODE, DAY),
    )


def test_all_datasets(cfg):
    assert len(warehouse.TABLES) == 10
    assert not {"行情快照", "盘口快照"} & warehouse.DATASETS
    assert len(set(DATASET_TABLES) - warehouse.DATASETS) == 95
    extra = {"text": '多行\n,"', "empty": ""}
    with cfg.db() as db:
        daily(db)
        for table in warehouse.TABLES - {"daily_bar"}:
            db.execute(
                f"""INSERT INTO "{table}" (symbol,business_date,market,identity_key,provider,job_id,extra)
                           VALUES(%s,%s,'SH','test','csv',1,%s)""",
                (CODE, DAY, Jsonb(extra)),
            )
    assert len(list(cfg.warehouse_dir.rglob("*.parquet"))) == 10
    with cfg.db() as db:
        for table in warehouse.TABLES:
            assert not db.execute(f'SELECT FROM "template_{table}"').fetchone()
            assert warehouse.page(db, table, {**SCOPE, "symbols": ["SH.600002"]}) == (
                0,
                [],
            )
            n, rows = warehouse.page(db, table, SCOPE)
            assert n == 1 and rows[0]["symbol"] == CODE
            row = db.execute(f'SELECT * FROM "{table}"').fetchone()
            if table == "daily_bar":
                assert row["closing"] == Decimal("10.1234567890123456789")
            else:
                assert row["extra"] == extra == rows[0]["extra"]
    with cfg.db() as db:
        for table in warehouse.TABLES:
            db.execute(f'DELETE FROM "{table}" WHERE symbol=%s', (CODE,))
    with cfg.db() as db:
        assert not db.execute("SELECT FROM parquet_file").fetchone()
        assert warehouse.vacuum(db) == 10


def test_failure_and_conflict(cfg, monkeypatch):
    with cfg.db() as db:
        daily(db)
    with (
        pytest.raises(RuntimeError, match="parquet_partition_changed"),
        cfg.db() as stale,
    ):
        stale.execute("UPDATE daily_bar SET closing=9")
        with cfg.db() as db:
            db.execute("UPDATE daily_bar SET closing=11")

    def fail(*args):
        raise OSError("full")

    monkeypatch.setattr(warehouse, "publish", fail)
    with pytest.raises(OSError, match="full"), cfg.db() as db:
        db.execute("UPDATE daily_bar SET closing=10")
        db.execute(
            "INSERT INTO sync_cursor(dataset,market,symbol,earliest_date,latest_date,last_synced_at) VALUES('日线','SH',%s,%s,%s,now())",
            (CODE, DAY, DAY),
        )
    with cfg.db() as db:
        assert db.execute("SELECT closing FROM daily_bar").fetchone()["closing"] == 11
        assert not db.execute("SELECT FROM sync_cursor").fetchone()
        assert warehouse.vacuum(db) == 1


def test_incremental_partition_scope(cfg):
    """回补新年交易不改写上一年；同一事务扩大范围时补载旧年。"""
    from guanlan.collection.engine import store_daily

    def batch(day, closing):
        return [
            {
                "s": CODE,
                "d": day,
                "b": {"open": 10, "low": 9, "high": 11, "close": closing},
            }
        ]

    def save(db, day, closing):
        return store_daily(db, {"id": 1}, "SH", "csv", batch(day, closing))

    with cfg.db() as db:
        daily(db)
        assert save(db, "2025-12-31", 10) == 1
    with cfg.db() as db:
        old = db.execute(
            "SELECT file_id FROM parquet_file WHERE period='2025-01-01'"
        ).fetchone()
        assert save(db, "2026-01-02", 11) == 1
        assert save(db, "2026-01-02", 11) == 0
        assert db.execute("SELECT count(*) n FROM daily_bar").fetchone()["n"] == 2
    with cfg.db() as db:
        assert (
            old
            == db.execute(
                "SELECT file_id FROM parquet_file WHERE period='2025-01-01'"
            ).fetchone()
        )
        assert db.execute(
            "SELECT inserted,updated FROM parquet_stats WHERE dataset='daily_bar'"
        ).fetchone() == {"inserted": 2, "updated": 1}
