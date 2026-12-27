"""最新行情快照迁移、写入顺序和自选行情来源。"""

from datetime import date

from alembic import command
from alembic.config import Config
from fact_seed import bars
from guanlan.collection.engine import normalize, store
from guanlan.watchlist import list_watchlist

CODE = "SH.600519"


def test_latest_quote(cfg):
    """旧快照按报价时间去重，标准列优先，跨日迟到的旧报价不得覆盖。"""
    config = Config("alembic.ini")
    command.downgrade(config, "021")
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
                      VALUES ('collection','quote','{}','succeeded')""")
        db.execute("""INSERT INTO quote_snapshot
            (market,symbol,business_date,provider,identity_key,job_id,quote_at,last,cum_volume,extra)
            VALUES ('SH','SH.600519','2026-01-08','csv','a',1,'2026-01-08 10:00+08',11,100,
              '{"volume":200,"amount":1100,"raw_volume":1,"pe_ttm":"12","pb":0,"name":"甲","vendor":"x"}'),
            ('SH','SH.600519','2026-01-07','csv','b',1,'2026-01-07 15:00+08',10,10,'{}')""")
    command.upgrade(config, "head")
    with cfg.db() as db:
        (q,) = db.execute("SELECT * FROM quote_snapshot").fetchall()
        assert q["last"] == 11 and q["name"] == "甲"
        assert q["cum_volume"] == 100 and q["cum_amount"] == 1100
        assert q["pe_ttm"] == 12 and q["pb"] == 0 and q["extra"] == {"vendor": "x"}

        def write(day):
            k, d, s, b = normalize(
                "行情快照",
                "SH",
                {
                    "security_id": CODE,
                    "quote_at": f"2026-01-{day}T11:00:00+08:00",
                    "last": "13",
                    "volume": 0,
                    "amount": 0,
                },
            )
            assert k == q["identity_key"]
            return store(
                db,
                {"id": 1},
                "行情快照",
                "SH",
                "csv",
                [{"k": k, "d": d, "s": s, "b": b}],
            )

        assert write("07") == 0
        assert write("09") == 1
        assert write("09") == 0
        assert write("08") == 0
        (q,) = db.execute("SELECT * FROM quote_snapshot").fetchall()
        assert q["business_date"] == date(2026, 1, 9)
        assert q["pe_ttm"] is None and q["extra"] == {}
        assert q["cum_volume"] == q["cum_amount"] == 0


def test_no_quote_fallback(cfg):
    """即使已有日线与估值，缺快照时列表价格与估值也为空。"""
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload,state)
                      VALUES ('collection','sample','{}','succeeded')""")
        db.execute(
            "INSERT INTO watchlist_item(symbol,market,alias) VALUES ('SH.600519','SH','甲')"
        )
        bars(db, CODE, date(2026, 1, 8), 1, high=11, low=9, closing=10)
        db.merge(
            "valuation_daily",
            [
                {
                    "market": "SH",
                    "symbol": CODE,
                    "business_date": "2026-01-08",
                    "provider": "csv",
                    "identity_key": "a",
                    "job_id": 1,
                    "pe": 12,
                    "pb": 3,
                }
            ],
        )
        (item,) = list_watchlist(db)["items"]
        assert item["latest_close"] is item["pe_ttm"] is item["pb"] is None
