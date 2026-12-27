"""使用真实 BaoStock 游标和离线报文验证分页及证券基础资料。"""

import json
from types import SimpleNamespace

import pytest
from baostock.data import resultset
from guanlan.collection import bao_worker

STOCK = ["sh.600519", "样本", "2001-08-27", "", "1", "1"]
END = "2025-01-03"


def master(monkeypatch, records, tail):
    """缩小 SDK 页容量，替换续页传输，保留 SDK 自身的 next 逻辑。"""
    cons = resultset.cons
    monkeypatch.setattr(cons, "BAOSTOCK_PER_PAGE_COUNT", 2)
    result = resultset.ResultData()
    result.error_code = "0"
    result.fields = ["code", "code_name", "ipoDate", "outDate", "type", "status"]
    result.data = records
    result.cur_page_num = "1"
    result.msg_type = cons.MESSAGE_TYPE_QUERYSTOCKBASIC_REQUEST
    result.msg_body = cons.MESSAGE_SPLIT.join(["query_stock_basic", "test", "1", "2"])

    def receive(_request):
        if tail is None:
            return None
        body = cons.MESSAGE_SPLIT.join(
            [
                "0",
                "",
                "query_stock_basic",
                "test",
                "2",
                "2",
                json.dumps({"record": tail}),
            ]
        )
        header = resultset.msgheader.to_message_header(
            cons.MESSAGE_TYPE_QUERYSTOCKBASIC_RESPONSE, len(body)
        )
        return header + body + "\n"

    monkeypatch.setattr(resultset.sock, "send_msg", receive)
    sdk = SimpleNamespace(query_stock_basic=lambda code: result)
    return bao_worker.query(sdk, "证券", "SH", "", "2024-01-01", END)


@pytest.mark.parametrize(
    "size,tail,count", [(1, None, 1), (2, [], 2), (2, [STOCK], 3), (3, None, 3)]
)
def test_complete_pages(monkeypatch, size, tail, count):
    records = [[f"sh.60000{i}", *STOCK[1:]] for i in range(size)]
    rows = list(master(monkeypatch, records, tail))
    assert len(rows) == count
    assert rows[0]["list_date"] == "2001-08-27"
    assert rows[0]["delist_date"] is None
    assert rows[0]["valid_from"] == END and rows[0]["observation_only"]


def test_listing_dates(monkeypatch):
    retired = ["sh.600001", "退市样本", "", "2010-01-01", "1", "0"]
    (row,) = master(monkeypatch, [retired], None)
    assert row["list_date"] is None and row["delist_date"] == "2010-01-01"
    retired[2] = "2011-01-01"
    with pytest.raises(ValueError, match="invalid_listing_dates"):
        list(master(monkeypatch, [retired], None))


def test_interrupted_page(monkeypatch):
    with pytest.raises(ValueError, match="incomplete"):
        list(master(monkeypatch, [STOCK, ["sz.000001", *STOCK[1:]]], None))


def test_status_by_day():
    """SDK 一次按日期返回多只证券，不调用单股 K 线接口。"""
    calls = []

    def query_all_stock(day):
        calls.append(day)
        result = resultset.ResultData()
        result.error_code = "0"
        result.day = day
        result.fields = ["code", "tradeStatus", "code_name"]
        result.data = [["sh.600001", "1", "甲"], ["sz.000002", "0", "乙"]]
        return result

    sdk = SimpleNamespace(query_all_stock=query_all_stock)
    rows = list(bao_worker.query(sdk, "全市场交易状态", "", "", END, END))
    assert calls == [END]
    assert [(r["security_id"], r["suspended"]) for r in rows] == [
        ("SH.600001", False), ("SZ.000002", True)
    ]
