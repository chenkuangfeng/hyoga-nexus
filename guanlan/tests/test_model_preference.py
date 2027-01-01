"""验证版本研究评分只对同口径完整样本排名。"""

from guanlan.quant.preference import prioritize


def version(i, **changes):
    return {
        "id": i,
        "active": False,
        "state": "done",
        "completed": 1,
        "total": 1,
        "passed": True,
        "request": {
            "params": {
                "end": "2026-12-25",
                "learning": {
                    "series": "测试",
                    "batch": {"dataset_id": 3, "mode": "unified"},
                },
            }
        },
        "evaluation_id": "A",
        "fingerprint": "F",
        "annual_excess": 0.3,
        "drawdown": 0,
        "sharpe": 3,
        "rank_ic": 0.08,
        "icir": 1,
        "positive": 0.8,
        "top10": 0.7,
        "turnover": 0,
        "months": {},
        "periods": [],
        "blocked": 0,
        "trade_days": 120,
        **changes,
    }


def test_ranking_and_switch():
    rows = prioritize(
        [
            version(1, active=True, annual_excess=0.1),
            version(2),
            version(3),
            version(4, top10=None),
        ]
    )
    old, best, tied, incomplete = [r["preference"] for r in rows]
    assert (old["score"], old["rank"]) == (87.5, 3)
    assert best["score"] == 100 and best["rank"] == tied["rank"] == 1
    assert best["grade"] == "A" and best["active_id"] == 1 and best["comparable"]
    assert best["candidate"] and tied["candidate"] and not old["candidate"]
    assert best["reused"] and "独立验证" in best["advice"]
    assert incomplete["score"] is None and incomplete["rank"] is None
    assert incomplete["missing"] == ["top10"] and incomplete["size"] == 3
    assert [r["active"] for r in rows] == [True, False, False, False]
    current = prioritize([version(1), version(2, active=True)])[0]["preference"]
    assert current["active_id"] == 2 and "保留原版" in current["advice"]


def test_cross_group_and_legacy():
    first, second, legacy = prioritize(
        [
            version(1, active=True),
            version(2, evaluation_id="B"),
            version(3, evaluation_id=None),
        ]
    )
    assert first["preference"]["size"] == 1 and "preference" not in legacy
    assert not second["preference"]["comparable"]
    assert "不可比" in second["preference"]["advice"]
    assert second["preference"]["group_id"] != first["preference"]["group_id"]


def test_risk_overrides_score():
    p = prioritize(
        [
            version(
                1,
                drawdown=0.21,
                months={"1": 0.1, "2": 0.01, "3": -0.02},
                periods=[{"rolling": 0.08, "days": 20}, {"rolling": 0.02, "days": 20}],
            )
        ]
    )[0]["preference"]
    assert not p["candidate"]
    assert p["grade"] == "A" and len(p["risks"]) == 3
    assert "暂不推荐" in p["advice"]
    p = prioritize([version(1, drawdown=0.21)], 0.25)[0]["preference"]
    assert not p["risks"] and "模拟验证" in p["advice"]
    p = prioritize(
        [version(1, passed=False, blocked=2, annual_excess=0, trade_days=40, total=2)]
    )[0]["preference"]
    assert len(p["risks"]) == 5


def test_enabled_non_batch_is_not_silently_replaced():
    p = prioritize([version(1, live_id=9)])[0]["preference"]
    assert p["active_id"] == 9 and not p["candidate"]
    assert "不可比" in p["advice"]
