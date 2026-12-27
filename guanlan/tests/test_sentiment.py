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
