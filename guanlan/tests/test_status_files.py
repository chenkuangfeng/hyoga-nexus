"""使用隔离仓库验证交易状态物理文件与逐股清单。"""

from datetime import date, timedelta
from time import monotonic

from guanlan import warehouse
from guanlan.collection import engine

DAY = date(2026, 1, 5)
SYMBOLS = [f"SH.{600000 + i}" for i in range(128)]


def seed(db):
    db.execute(
        "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','fixture','{}','succeeded')"
    )


def put(db, symbols, days=1, suspended=True, *, day=DAY):
    rows = []
    for s in symbols:
        for i in range(days):
            trade_day = day + timedelta(days=i)
            k, d, sid, body = engine.normalize(
                "交易状态",
                s[:2],
                {
                    "security_id": s,
                    "trade_date": str(trade_day),
                    "suspended": suspended,
                },
            )
            rows.append({"k": k, "d": d, "s": sid, "b": body})
    return engine.store(db, {"id": 1}, "交易状态", "SH", "baostock", rows)


def test_bulk_files(cfg, monkeypatch):
    """按同一份 128 只、14 日样本计量文件同步次数，避免依赖本机磁盘速度。"""
    with cfg.db() as db:
        seed(db)
    calls = []
    sync = warehouse.os.fsync

    def measured(fd):
        calls.append(fd)
        sync(fd)

    monkeypatch.setattr(warehouse.os, "fsync", measured)
    start = monotonic()
    for offset in range(0, 128, 32):
        with cfg.db() as db:
            assert put(db, SYMBOLS[offset : offset + 32], 14) == 448
    with cfg.db() as db:
        result = db.execute(
            "SELECT count(distinct file_id) files,sum(records) n FROM parquet_file"
        ).fetchone()
        print(result, "syncs", len(calls), "seconds", monotonic() - start)
        assert result["n"] == 1792
        assert result["files"] == 128 and len(calls) == 256


def test_single_visibility(cfg):
    """不同股票可独立提交，同股同年并发修改仍须检测版本冲突。"""
    import pytest
    from alembic import command
    from alembic.config import Config

    a, b, c = SYMBOLS[:3]
    with cfg.db() as db:
        seed(db)
        put(db, [a, b, c])

    def read(db, symbols=None):
        return {
            r["symbol"]: r["suspended"]
            for r in db.facts(
                "security_status",
                "SELECT symbol,suspended FROM security_status",
                symbols=symbols,
            )
        }

    with cfg.db() as db:
        assert read(db, [a]) == {a: True}
        assert read(db, []) == {}
        assert put(db, [a], suspended=False) == 1
        assert read(db, [b]) == {b: True}
        assert read(db) == {a: False, b: True, c: True}
    with cfg.db() as outer:
        put(outer, [a])
        with cfg.db() as db:
            db.remove("security_status", b)
    with (
        pytest.raises(RuntimeError, match="parquet_partition_changed"),
        cfg.db() as stale,
    ):
        put(stale, [a], suspended=False)
        with cfg.db() as db:
            put(db, [a], days=2, suspended=False)
    with cfg.db() as db:
        assert read(db) == {a: False, c: True}
    command.downgrade(Config("alembic.ini"), "051")
    with cfg.db() as db:
        assert (
            db.execute("select count(distinct file_id) n from parquet_file").fetchone()[
                "n"
            ]
            == 2
        )
    command.upgrade(Config("alembic.ini"), "head")
    with cfg.db() as db:
        assert read(db) == {a: False, c: True}
        assert put(db, [a, c], suspended=False) == 1
    with cfg.db() as db:
        warehouse.vacuum(db)
        assert read(db) == {a: False, c: False}
        assert read(db, [b]) == {}


def test_lease_progress_and_cancel(cfg, monkeypatch):
    """慢写期间独立续租。第一片提交后取消第二片，不发布后者的文件、水位和进度。"""
    from time import sleep

    import pytest
    from guanlan import sync
    from guanlan.collection import write_lease
    from guanlan.collection.progress import DatasetProgress

    symbols = SYMBOLS[:33]
    tracker = DatasetProgress([("交易状态", "SH", [s], s) for s in symbols])
    tracker.begin(0, {"symbol": symbols[0], "attempts": []})
    tracker.row["days_total"] = 1
    task = {"id": 1, "generation": 1, "dataset_tracker": tracker, "vendor": "baostock"}
    with cfg.db() as db:
        seed(db)
        db.execute(
            "UPDATE job SET state='running',generation=1,lease_until=now()+interval '30 seconds'"
        )

    def guard(db, task, progress):
        if not sync.heartbeat(db, task, progress):
            raise engine.Stopped

    def fetch(*args):
        for s in symbols:
            yield {"security_id": s, "trade_date": str(DAY), "suspended": True}

    original = warehouse.write_file
    seen = []

    def slow(*args):
        result = original(*args)
        with cfg.db() as db:
            current = db.execute(
                "select dataset_progress->0 as metric,lease_until from job"
            ).fetchone()
            seen.append(current["metric"])
        if len(seen) == 1:
            for _ in range(60):
                sleep(0.03)
                with cfg.db() as db:
                    if (
                        db.execute("select lease_until from job").fetchone()[
                            "lease_until"
                        ]
                        > current["lease_until"]
                    ):
                        break
            else:
                pytest.fail("写盘时未独立续租")
        elif len(seen) == 33:
            with cfg.db() as db:
                db.execute("SET LOCAL lock_timeout='1s'")
                db.execute("UPDATE job SET state='cancelled',lease_until=null")
        return result

    monkeypatch.setattr(write_lease, "RENEW_SECONDS", 0.05)
    monkeypatch.setattr(engine, "guard", guard)
    monkeypatch.setattr(engine.feeds, "baostock", fetch)
    monkeypatch.setattr(warehouse, "write_file", slow)
    with pytest.raises(engine.Stopped):
        engine._status_history(cfg, task, 10, dict.fromkeys(symbols, 1), DAY)
    assert [r["batch_done"] for r in seen] == [0] * 32 + [32]
    assert seen[-1]["step"] == "write" and seen[-1]["written"] == 32
    with cfg.db() as db:
        assert (
            db.execute("select dataset_progress->0 as metric from job").fetchone()[
                "metric"
            ]
            == seen[-1]
        )
        assert db.execute("select count(*) n from parquet_file").fetchone()["n"] == 32
        assert db.execute("select count(*) n from sync_cursor").fetchone()["n"] == 32


def test_status_gaps(cfg):
    """同片不同股票的空洞不得互相填充，随后补报只追加对应日期。"""
    from guanlan.collection.status_history import _advance_received

    a, b = SYMBOLS[:2]
    middle = DAY + timedelta(days=1)
    last = DAY + timedelta(days=2)
    with cfg.db() as db:
        _advance_received(
            db, "SH", [a, b], {a: [(DAY, None), (last, None)], b: [(middle, None)]}
        )
        assert [
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM sync_cursor WHERE covered_dates @> %s::date",
                (middle,),
            )
        ] == [b]
        _advance_received(db, "SH", [a], {a: [(middle, None)]})
        assert [
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM sync_cursor WHERE covered_dates @> daterange(%s,%s,'[]')",
                (DAY, last),
            )
        ] == [a]


def test_shared_backup(tmp_path, monkeypatch):
    """共享文件备份与恢复只复制一次，每条清单仍需通过摘要验证。"""
    from hashlib import sha256

    import pytest

    from scripts import parquet_backup

    root = tmp_path / "root"
    store = "a" * 32
    file_id = "b" * 32
    rel = store + "/security_status/" + file_id + ".parquet"
    path = root / rel
    path.parent.mkdir(parents=True)
    path.write_bytes(b"shared")
    dump = tmp_path / "sample.dump"
    digest = sha256(b"shared").hexdigest()
    manifest = [
        {"dataset": "security_status", "file_id": file_id, "checksum": digest}
        for _ in range(2)
    ]
    monkeypatch.setattr(
        parquet_backup,
        "rows",
        lambda dump, name: [{"id": store}] if name == "parquet_store" else manifest,
    )
    monkeypatch.setenv("GUANLAN_WAREHOUSE_DIR", str(root))
    parquet_backup.copy_files("backup", dump)
    restored = tmp_path / "restored"
    monkeypatch.setenv("GUANLAN_WAREHOUSE_DIR", str(restored))
    parquet_backup.copy_files("restore", dump)
    assert (restored / rel).read_bytes() == b"shared"
    manifest[1]["checksum"] = "bad"
    monkeypatch.setenv("GUANLAN_WAREHOUSE_DIR", str(tmp_path / "invalid"))
    with pytest.raises(ValueError, match="checksum"):
        parquet_backup.copy_files("restore", dump)


def test_split_legacy_status(cfg):
    """模拟 052 的共享文件，升级后每股每年独占，原单股文件不改写。"""
    from alembic import command
    from alembic.config import Config

    a, b, c = SYMBOLS[:3]
    with cfg.db() as db:
        seed(db)
        put(db, [a, b, c], 2)
        put(db, [a], day=DAY.replace(year=2025))
    command.downgrade(Config("alembic.ini"), "052")
    with cfg.db() as db:
        root = (
            cfg.warehouse_dir
            / db.execute("SELECT id FROM parquet_store").fetchone()["id"]
            / "security_status"
        )
        ids = [
            r["file_id"]
            for r in db.execute(
                "SELECT file_id FROM parquet_file WHERE symbol=ANY(%s) AND period='2026-01-01'",
                ([a, b],),
            )
        ]
        before = db.execute(
            "SELECT file_id FROM parquet_file WHERE symbol=%s", (c,)
        ).fetchone()
        with warehouse.engine() as con:
            data = con.read_parquet([str(root / f"{key}.parquet") for key in ids])
            shared, size, digest = warehouse.write_file(con, root, data, 4)
        db.execute(
            "UPDATE parquet_file SET file_id=%s,bytes=%s,checksum=%s WHERE file_id=ANY(%s)",
            (shared, size // 2, digest, ids),
        )
    command.upgrade(Config("alembic.ini"), "head")
    with cfg.db() as db:
        assert (
            db.execute(
                "SELECT file_id FROM parquet_file WHERE symbol=%s", (c,)
            ).fetchone()
            == before
        )
        assert (
            db.execute("SELECT count(distinct file_id) n FROM parquet_file").fetchone()[
                "n"
            ]
            == 4
        )
        assert (
            db.facts(
                "security_status", "SELECT count(*) n FROM security_status", symbols=[a]
            ).fetchone()["n"]
            == 3
        )
        assert (
            db.facts(
                "security_status", "SELECT count(*) n FROM security_status"
            ).fetchone()["n"]
            == 7
        )
