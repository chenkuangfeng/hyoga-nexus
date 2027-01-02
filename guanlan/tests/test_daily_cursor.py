"""日线水位迁移及自选、归档与证券主表的名称解析。"""

from datetime import date

from alembic import command
from alembic.config import Config
from guanlan import watchlist
from guanlan.market.repository import record_request


def test_migrate_cursor_and_names(cfg):
    """合并时保留独立区间，保留未知别名，主表更名无需更新自选及归档。"""
    config = Config("alembic.ini")
    command.downgrade(config, "022")
    with cfg.db() as db:
        db.execute("""
          INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','sample','{}','succeeded');
          INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name)
          VALUES ('SH','SH.600001','2025-01-01','csv','s1',1,'旧名');
          INSERT INTO watchlist_item(symbol,market,name) VALUES
          ('SH.600001','SH','旧名'),('HK.00700','HK','个人标签');
          INSERT INTO daily_source VALUES
          ('SH.600001','旧名','2025-10-01','2021-01-01'),
          ('HK.00700','腾讯控股','2025-10-01','2023-01-01');
          INSERT INTO sync_cursor(dataset,market,symbol,earliest_date,latest_date,last_synced_at)
          VALUES ('日线','SH','SH.600001','2024-01-01','2025-09-28','2025-09-29')
        """)
    command.upgrade(config, "head")
    with cfg.db() as db:
        assert (
            db.execute("SELECT to_regclass('daily_source') AS old").fetchone()["old"]
            is None
        )
        (c,) = db.execute("SELECT * FROM collection_cursor WHERE market='SH'").fetchall()
        assert c["requested_from"] == date(2021, 1, 1)
        assert c["checked_from"] == date(2024, 1, 1)
        assert c["checked_until"] == date(2025, 9, 28)
        assert c["last_synced_at"].date() == date(2025, 10, 1)
        record_request(db, "SH.600001", date(2024, 1, 1))
        record_request(db, "HK.00700", date(2020, 1, 1))
        rows = {i["symbol"]: i for i in watchlist.list_watchlist(db)["items"]}
        assert rows["SH.600001"]["alias"] == ""
        assert rows["HK.00700"]["alias"] == "个人标签"
        assert watchlist.search_securities(db, "00700")[0]["symbol"] == "HK.00700"
        assert watchlist.remove_item(db, "SH.600001")
        db.execute("""INSERT INTO security_master(market,symbol,business_date,provider,identity_key,job_id,name)
           VALUES ('SH','SH.600001','2025-02-01','csv','s2',1,'新名')""")
        assert watchlist.list_archived(db)[0]["name"] == "新名"
        assert watchlist.search_securities(db, "新名")[0]["symbol"] == "SH.600001"
        watchlist.add_items(db, watchlist.WatchlistAddRequest(symbols=["SH.600001"]))
        assert {i["name"] for i in watchlist.list_watchlist(db)["items"]} == {
            "新名",
            "个人标签",
        }
    command.downgrade(config, "022")
    with cfg.db() as db:
        old = db.execute("SELECT * FROM daily_source ORDER BY symbol").fetchall()
        assert [r["requested_from"] for r in old] == [
            date(2020, 1, 1),
            date(2021, 1, 1),
        ]
    command.upgrade(config, "head")
