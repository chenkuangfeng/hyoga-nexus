"""PandaData 单日查询契约，不使用真实凭证。"""

from datetime import date
from unittest.mock import Mock

import pandas as pd
import pytest
from guanlan.dragon import panda_lhb
from guanlan.dragon.seat_directory import Directory, Match

DAY = date(2026, 12, 31)
ROW = {"symbol": "600000.SH", "date": "20261231"}


def test_board(monkeypatch):
    api = Mock()
    api.get_lhb_list.return_value = pd.DataFrame([ROW, ROW])
    api.get_lhb_detail.side_effect = [
        pd.DataFrame([{**ROW, "agency": a} for a in ("甲", "乙", "机构专用")]),
        pd.DataFrame([{**ROW, "agency": "丙"}]),
    ]
    api.get_stock_detail.return_value = pd.DataFrame([{**ROW, "name": "浦发银行"}])
    tag = Match("游资", "示例", "来源", 90)
    directory = Directory(
        DAY, "测试", {"甲": [tag], "乙": [tag, Match("游资", "其他", "", 90)]}
    )
    lookup = Mock(return_value=directory)
    monkeypatch.setattr(panda_lhb, "load_directory", lookup)
    board = panda_lhb.fetch_day(api, DAY)
    lookup.assert_called_once_with(DAY)
    api.get_stock_detail.assert_called_once_with(symbol=["600000.SH"], fields=["name"])
    assert board.events.stock_name.tolist() == ["浦发银行"] * 2
    assert board.seats.stock_name.tolist() == ["浦发银行"] * 4
    assert board.seats.hot_money_name.tolist() == ["示例", None, None, None]
    assert board.seats.label_conflict.tolist() == [False, True, False, False]
    assert board.seats.seat_type.tolist() == ["游资", None, "机构", None]
    assert board.seats.side.tolist() == ["buy"] * 3 + ["sell"]


def test_empty():
    api = Mock()
    api.get_lhb_list.return_value = api.get_lhb_detail.return_value = pd.DataFrame()
    assert panda_lhb.fetch_day(api, DAY).seats.empty
    api.get_stock_detail.assert_not_called()


@pytest.mark.parametrize("bad", [{"date": "20270101"}, {"side": "sell"}])
def test_bad_response(bad):
    api = Mock()
    api.get_lhb_list.return_value = pd.DataFrame([ROW])
    api.get_lhb_detail.return_value = pd.DataFrame([{**ROW, "agency": "甲", **bad}])
    with pytest.raises(ValueError):
        panda_lhb.fetch_day(api, DAY)


def test_partial_failure():
    api = Mock()
    api.get_lhb_list.return_value = pd.DataFrame([ROW])
    api.get_lhb_detail.side_effect = [pd.DataFrame(), TimeoutError()]
    with pytest.raises(TimeoutError):
        panda_lhb.fetch_day(api, DAY)
