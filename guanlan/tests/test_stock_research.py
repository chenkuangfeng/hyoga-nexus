"""个股页按生效日过滤信号，禁止将未发布模型和未来结果带回截面。"""

from datetime import date

from guanlan.overview.research import research
from guanlan.quant.training import install
from psycopg.types.json import Jsonb


def test_stock_research(cfg):
    day = date(2026, 1, 5)
    symbol = "SH.600001"
    with cfg.db() as db:

        def save(kind, result):
            return db.execute(
                """INSERT INTO quant_experiment(request,state,result)
              VALUES(%s,'done',%s) RETURNING id""",
                (Jsonb({"params": {"kind": kind}}), Jsonb(result)),
            ).fetchone()["id"]

        version = save("market", {"passed": True})
        install(db, version, "market", day, {}, {})
        db.execute("UPDATE quant_model SET active=true WHERE id=%s", (version,))
        save(
            "signal",
            {
                "day": str(day),
                "version": version,
                "values": {
                    symbol: {"total": 3},
                    "SH.600002": {"total": 3},
                    "SH.600003": {"total": 1},
                },
            },
        )
        for stamp in (str(day), "2026-01-06"):
            save("pick", {"day": stamp, "picks": [{"symbol": symbol, "score": 2}]})
        for i in range(1, 31):
            db.execute(
                "INSERT INTO composite_score VALUES(%s,%s,'v2',%s,%s)",
                (
                    f"SH.{600000 + i}",
                    day,
                    str(i),
                    Jsonb({"raw": {"pe": i}, "scores": {"技术": 55}}),
                ),
            )
        result = research(db, symbol, day)
        pick, signal = result["signals"]
        assert pick["rank"] == 1 and signal["percentile"] == 75
        assert result["ranks"]["pe"] == [0, None]
        db.execute("UPDATE quant_model SET active=false WHERE id=%s", (version,))
        assert research(db, symbol, day)["signals"] == [pick]


def test_scales_stop_at_gap():
    from guanlan.overview.research import price_scales

    class Calendar:
        def execute(self, *args):
            return self

        def fetchall(self):
            return [{"business_date": i} for i in [5, 4, 3, 2]]

    bars = [{"day": d, "closing": 10.0, "reference_price": 5.0} for d in [5, 4, 2]]
    assert price_scales(Calendar(), "SH.600001", bars) == [1, 0.5]
