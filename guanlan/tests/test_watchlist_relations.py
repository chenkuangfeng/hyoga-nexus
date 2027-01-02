"""自选板块按证券过滤，逐股变更不影响其他证券。"""

from plan_data import configure
from datetime import date, datetime, timedelta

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
        configure(db, collection=Selection(
                source="auto",
                datasets=[CONCEPT],
                years=1,
                rules={CONCEPT: {"scope": "stocks", "stocks": ["SH.600001"]}},
            ),
        )
        db.execute("INSERT INTO watchlist_item(symbol,market) VALUES ('SH.600001','SH')")
        _concept(db, "SH.600001", old, "已移除", "308760")
        _concept(db, "SH.600002", day, "未授权反查", "308761")
        _concept(db,"SH.600001",day,"保留","308762")

        def lookup(targets):
            return relations(
                db, "概念", date.min, day, latest=True, local=True, only_symbols=targets
            )

        assert lookup(set()) == []
        assert lookup({"HK.600001"}) == []
        full = lookup(None)
        assert {r["subject"] for r in full} == {"保留", "未授权反查"}
        assert lookup({"SH.600001"}) == [r for r in full if r["symbol"] == "SH.600001"]
        assert list_watchlist(db)["items"][0]["concepts"] == ["保留"]
