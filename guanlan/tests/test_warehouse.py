"""隔离仓库验证清单、事务、分区和 DuckDB 读取。"""

from datetime import date
from decimal import Decimal

import pytest
from fact_seed import bars, revise
from guanlan import warehouse
from guanlan.collection.tables import DATASET_TABLES
from psycopg.errors import UndefinedTable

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
    bars(db, CODE, DAY, 1, high=11, low=9, closing="10.1234567890123456789")


def assert_no_relations(db):
    for table in warehouse.TABLES:
        for name in (table, "template_" + table, "current_bar"):
            assert (
                db.execute("SELECT to_regclass(%s) AS rel", (name,)).fetchone()["rel"]
                is None
            )


def test_all_datasets(cfg):
    assert len(warehouse.TABLES) == 13
    assert not {"行情快照", "盘口快照"} & warehouse.DATASETS
    assert len(set(DATASET_TABLES) - warehouse.DATASETS) == 91
    extra = {"text": '多行\n,"', "empty": ""}
    with cfg.db() as db:
        daily(db)
        for table in warehouse.TABLES - {"daily_bar", "technical_score"}:
            db.merge(
                table,
                [
                    {
                        "symbol": CODE,
                        "business_date": DAY,
                        "market": "SH",
                        "identity_key": "test",
                        "provider": "csv",
                        "job_id": 1,
                        "extra": extra,
                    }
                ],
            )
        assert_no_relations(db)
    assert len(list(cfg.warehouse_dir.rglob("*.parquet"))) == 12
    with cfg.db() as db:
        for table in warehouse.TABLES - {"technical_score"}:
            assert warehouse.page(db, table, {**SCOPE, "symbols": ["SH.600002"]}) == (
                0,
                [],
            )
            n, rows = warehouse.page(db, table, SCOPE)
            assert n == 1 and rows[0]["symbol"] == CODE
            row = db.facts(table, f'SELECT * FROM "{table}"').fetchone()
            if table == "daily_bar":
                assert row["closing"] == Decimal("10.1234567890123456789")
            else:
                assert row["extra"] == extra == rows[0]["extra"]
    with cfg.db() as db:
        for table in warehouse.TABLES:
            db.remove(table, CODE)
        assert_no_relations(db)
    with cfg.db() as db:
        assert not db.execute("SELECT FROM parquet_file").fetchone()
        assert warehouse.vacuum(db) == 12


def test_failure_and_conflict(cfg, monkeypatch):
    with cfg.db() as db:
        daily(db)
    with (
        pytest.raises(RuntimeError, match="parquet_partition_changed"),
        cfg.db() as stale,
    ):
        revise(stale, "UPDATE daily_bar SET closing=9")
        with cfg.db() as db:
            revise(db, "UPDATE daily_bar SET closing=11")

    def fail(*args):
        raise OSError("full")

    with cfg.db() as db:
        before = db.execute("SELECT * FROM collection_cursor").fetchall()
    monkeypatch.setattr(warehouse, "publish", fail)
    with pytest.raises(OSError, match="full"), cfg.db() as db:
        revise(db, "UPDATE daily_bar SET closing=10")
        db.execute(
            "INSERT INTO collection_cursor(dataset,market,symbol,checked_from,checked_until,last_synced_at) VALUES('日线','SH',%s,%s,%s,now()) ON CONFLICT(dataset,market,symbol) DO UPDATE SET checked_until=excluded.checked_until+1",
            (CODE, DAY, DAY),
        )
    with cfg.db() as db:
        assert (
            db.facts("daily_bar", "SELECT closing FROM daily_bar").fetchone()["closing"]
            == 11
        )
        assert db.execute("SELECT * FROM collection_cursor").fetchall() == before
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
        assert (
            db.facts("daily_bar", "SELECT count(*) n FROM daily_bar").fetchone()["n"]
            == 2
        )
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


def test_plain_sql_rejected(cfg):
    for table in warehouse.TABLES:
        with pytest.raises(UndefinedTable), cfg.db() as db:
            db.execute(f'SELECT * FROM "{table}"')


def test_upgrade_refuses_template_data_and_round_trips(cfg):
    """误写模板时禁止删除，旧结构回退和重复升级不改变仓库数据。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    with cfg.db() as db:
        daily(db)
        db.merge(
            "minute_bar",
            [
                {
                    "symbol": CODE,
                    "business_date": DAY,
                    "market": "SH",
                    "provider": "csv",
                    "job_id": 1,
                    "identity_key": "x",
                    "interval": "1m",
                    "close": "8.91",
                }
            ],
        )
    command.downgrade(config, "020")
    with cfg.db() as db:
        db.execute(
            """INSERT INTO template_daily_bar(symbol,day,fetched_at,provider,currency,adjust,opening,high,low,closing,job_id)
            VALUES (%s,%s,now(),'csv','CNY','none',10,11,9,10,1)""",
            (CODE, DAY),
        )
    with pytest.raises(RuntimeError, match="nonempty_template_daily_bar"):
        command.upgrade(config, "head")
    with cfg.db() as db:
        assert (
            db.execute("DELETE FROM template_daily_bar RETURNING symbol").fetchone()[
                "symbol"
            ]
            == CODE
        )
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert_no_relations(db)
        assert db.facts("minute_bar", "SELECT close FROM minute_bar")[0][
            "close"
        ] == Decimal("8.91")
    command.downgrade(config, "019")
    with cfg.db() as db:
        assert db.execute("SELECT closing FROM daily_bar").fetchone()[
            "closing"
        ] == Decimal("10.1234567890123456789")
        assert (
            db.execute('SELECT "interval" FROM minute_bar').fetchone()["interval"]
            == "1m"
        )
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert_no_relations(db)
        assert db.facts("minute_bar", "SELECT close FROM minute_bar")[0][
            "close"
        ] == Decimal("8.91")


def test_postgres_calls_cannot_target_facts():
    """禁止业务代码在普通 SQL 入口重新引入旧物理表名。"""
    import ast
    import re
    from pathlib import Path

    relation = re.compile(
        r'\b(?:from|join|into|update|truncate|table)\s+"?(?:template_)?(?:current_bar|'
        + "|".join(warehouse.TABLES)
        + r")\b",
        re.IGNORECASE,
    )
    for path in Path(warehouse.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "attr", "") in {"execute", "executemany", "copy"}
                and node.args
            ):
                for value in ast.walk(node.args[0]):
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        assert not relation.search(value.value), (path, node.lineno)


def test_duckdb_indicator_windows(cfg):
    """证券隔离、跨年预热、递推和截至日应与原单股内核一致。"""
    from datetime import timedelta

    from guanlan.collection.indicators import chips, series, technical

    codes = [CODE, "SZ.000001"]
    start = date(2025, 12, 1)
    with cfg.db() as db:
        db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','calculate','{}','succeeded')"
        )
        for offset, code in enumerate(codes):
            bars(
                db,
                code,
                start,
                55,
                closing=lambda i, offset=offset: 11 + offset + i / 5,
                turnover=0.05,
            )
    with cfg.db() as db:
        for dataset, calculate in (("技术指标", technical), ("筹码分布", chips)):
            end = start + timedelta(days=48)
            results = series(db, codes, dataset, end, end)
            assert [r["symbol"] for r in results] == codes
            for offset, row in enumerate(results):
                history = [
                    {
                        "day": start + timedelta(days=i),
                        "opening": 10.0,
                        "high": 32.0,
                        "low": 5.0,
                        "closing": 11 + offset + i / 5,
                        "turnover": 0.05,
                    }
                    for i in range(49)
                ]
                expected = list(calculate(history))[-1]
                assert row["point"]["day"] == end
                for key, value in expected.items():
                    assert row["point"][key] == pytest.approx(value)
        assert_no_relations(db)


def test_history_upgrade(cfg):
    """含历史数据的三表升级、增量写入和回退均保留类型及评分版本。"""
    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "023")
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
            VALUES ('collection','sample','{}','succeeded');
            INSERT INTO valuation_daily(market,symbol,business_date,provider,identity_key,job_id,pe)
            VALUES ('SH','SH.600001','2026-01-02','csv','a',1,12.1234567890123456789);
            INSERT INTO security_status(market,symbol,business_date,provider,identity_key,job_id,suspended)
            VALUES ('SH','SH.600001','2026-01-02','csv','b',1,true);
            INSERT INTO technical_score(symbol,day,version,total,result)
            VALUES ('SH.600001','2026-01-02','v1',80.5,'{"label":"测试"}'),
                   ('SH.600001','2025-01-02','v1',NULL,'{}')""")
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert_no_relations(db)
        assert db.facts("valuation_daily", "SELECT pe FROM valuation_daily")[0][
            "pe"
        ] == Decimal("12.1234567890123456789")
        assert (
            db.facts("security_status", "SELECT suspended FROM security_status")[0][
                "suspended"
            ]
            is True
        )
        assert db.facts(
            "technical_score",
            "SELECT total,result FROM technical_score ORDER BY day DESC",
        )[0] == {"total": 80.5, "result": {"label": "测试"}}
        db.execute("INSERT INTO score_rule(version,config) VALUES ('v2','{}')")
        db.merge(
            "technical_score",
            [
                {
                    "symbol": CODE,
                    "day": DAY,
                    "version": "v2",
                    "total": 72,
                    "result": {"score": 72},
                }
            ],
        )
    command.downgrade(config, "023")
    with cfg.db() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM technical_score").fetchone()["n"] == 3
        )
        assert (
            db.execute("SELECT suspended FROM security_status").fetchone()["suspended"]
            is True
        )
        assert db.execute("SELECT pe FROM valuation_daily").fetchone()["pe"] == Decimal(
            "12.1234567890123456789"
        )


def test_history_export_failure(cfg, monkeypatch):
    """最后一张表导出失败也必须保留已有表和数据。"""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "023")
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
            VALUES ('collection','sample','{}','succeeded');
            INSERT INTO valuation_daily(market,symbol,business_date,provider,identity_key,job_id,pe)
            VALUES ('SH','SH.600001','2026-01-02','csv','a',1,12);
            INSERT INTO technical_score(symbol,day,version,total,result)
            VALUES ('SH.600001','2026-01-02','v1',80.5,'{}')""")
    replace = Path.replace

    def fail_score(path, target):
        if target.parent.name == "technical_score":
            raise OSError("score_disk_full")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_score)
    with pytest.raises(OSError, match="score_disk_full"):
        command.upgrade(config, "head")
    with cfg.db() as db:
        assert db.execute("SELECT pe FROM valuation_daily").fetchone()["pe"] == 12
        assert (
            db.execute("SELECT total FROM technical_score").fetchone()["total"] == 80.5
        )
        assert not db.execute("SELECT FROM parquet_file").fetchone()
        assert (
            db.execute("SELECT version_num FROM alembic_version").fetchone()[
                "version_num"
            ]
            == "023"
        )
