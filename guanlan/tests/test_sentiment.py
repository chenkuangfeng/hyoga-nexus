"""轻量看板的触板分母、缺口与来源范围。"""

from guanlan.sentiment import boards, breadth


def test_breadth():
    row = {"up": 3, "down": 1, "flat": 1, "total": 6, "amount": None, "provider": "csv"}
    result = breadth(row)
    assert result["valid"] == 5 and result["up_ratio"] == 0.6 and result["gap"]
    assert breadth(dict(row, up=0, down=0, flat=0))["up_ratio"] is None
    assert breadth(dict(row, up=None))["valid"] is None


def test_boards():
    rows = [
        {
            "pool": "涨停" if i < 15 else "炸板",
            "security_id": f"SH.{i:06}",
            "streak": 2 if i else None,
            "prev_streak": None,
            "break_count": None,
            "amount": None,
            "provider": "csv",
            "change_pct": None,
            "industry": None,
        }
        for i in range(20)
    ]
    result = boards([*rows, rows[0]])
    assert result["seal_ratio"] == 0.75 and result["break_ratio"] == 0.25
    assert result["ladder"] == [{"level": 2, "count": 14}]
    assert result["unclassified"] == 1
    assert boards(rows[:1])["touched"] is None
    assert boards([*rows, dict(rows[0], pool="炸板")])["seal_ratio"] is None


def test_fixed_groups():
    from guanlan.sentiment.promotion import promotions

    before = [
        {"security_id": f"SH.{i:06}", "streak": 2, "pool": "涨停", "provider": "csv"}
        for i in range(10)
    ]
    today = [dict(row, streak=3, change_pct=0.1) for row in before[:3]]
    today.extend(dict(row, pool="炸板", change_pct=-0.03) for row in before[3:8])
    today.append(dict(today[0], security_id="SZ.000001"))
    result = promotions(before, today)[0]
    assert result["rate"] == 3 / 8 and result["excluded"] == 2
    assert result["broken"] == 5 and result["median"] == -0.03
    assert result["positive"] == 3 / 8 and result["samples"] == 8
    assert promotions(before, [])[0]["rate"] is None
    assert promotions(before, [today[0], dict(today[0], pool="炸板")])[0]["valid"] == 0
