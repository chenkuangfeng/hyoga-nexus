"""自选板块按证券过滤，最新整板移除优先于旧个股反查。"""

from datetime import date, datetime, timedelta

from guanlan import schedules
from guanlan.collection.catalog import Selection
from guanlan.collection.relations import relations
from guanlan.market.windows import ZONE
from guanlan.watchlist import list_watchlist
from test_ths_relations import CONCEPT, _concept, _setup


def test_targeted_boards(cfg):
    day = datetime.now(ZONE).date()
    old = day - timedelta(days=1)
    with cfg.db() as db:
        _setup(db, old)
        schedules.update_task(
            db,
            "boards",
            collection=Selection(
                source="auto",
                datasets=[CONCEPT],
                years=1,
                rules={CONCEPT: {"scope": "stocks", "stocks": ["SH.600001"]}},
            ),
        )
        db.execute("INSERT INTO watchlist_item(symbol,market) VALUES ('SH.600001','SH')")
        _concept(db, "SH.600001", old, "已移除", "308760")
        _concept(db, "SH.600002", day, "未授权反查", "308761")
        db.execute(
            """INSERT INTO public_ths_concept_members
            (market,business_date,provider,identity_key,job_id,subject,stock_code)
            VALUES ('SH',%s,'ths','a',1,'已移除','600001'),
                   ('SH',%s,'ths','b',1,'已移除','600002'),
                   ('SH',%s,'ths','c',1,'保留','600001')""",
            (old, day, day),
        )

        def lookup(targets):
            return relations(
                db, "概念", date.min, day, latest=True, local=True, only_symbols=targets
            )

        assert lookup(set()) == []
        assert lookup({"HK.600001"}) == []
        full = lookup(None)
        assert {r["subject"] for r in full} == {"保留", "已移除"}
        assert lookup({"SH.600001"}) == [r for r in full if r["symbol"] == "SH.600001"]
        assert list_watchlist(db)["items"][0]["concepts"] == ["保留"]
