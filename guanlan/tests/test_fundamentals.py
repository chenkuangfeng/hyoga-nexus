"""隔离库验证双市场基本面截面与原始披露边界。"""

from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection.hongkong import accounts
from guanlan.research.fundamentals import reduction_version, valuation


def test_rules_and_values():
    def version(start, end):
        return reduction_version(
            "SH", {"side": "减持", "start_date": start, "end_date": end}
        )

    assert version("2024-05-23", "2024-05-24") is None
    assert version("2024-05-24", "2025-03-26") == "2024-05-24"
    assert version("2025-03-26", "2025-03-27") is None
    assert version("2025-03-27", "2025-03-27") == "2025-03-27"
    assert (
        reduction_version(
            "HK", {"side": "减持", "start_date": "2025-04-01", "end_date": "2025-04-01"}
        )
        is None
    )
    rows = [
        {"provider": "a", "business_date": i, "body": {"pe": n, "pb": 0, "basis": b}}
        for i, (n, b) in enumerate([(2, "ttm"), (-1, "ttm"), (3, "ttm"), (1, "static")])
    ]
    assert valuation(rows)["pe"] == {"value": "2", "samples": 2, "percentile": 50}
    assert valuation(rows)["pb"]["percentile"] is None
    items = [{"item_name": "收入", "raw_value": n} for n in [0, 1]]
    assert accounts("利润表", items) == {}
    assert accounts("利润表", items[:1]) == {"revenue": "0"}


def test_snapshot(cfg):
    with cfg.db() as db:
        db.execute("""INSERT INTO job(request_key,payload,kind) VALUES ('example','{}','collection');
        INSERT INTO income_statement(market,symbol,business_date,provider,identity_key,job_id,updated_at,extra) VALUES
        ('HK','HK.00700','2024-06-30','csv','a',1,'2024-08-01','{"standard":"HKFRS","currency":"CNY","start_date":"2024-01-01","filing_date":"2024-08-10","raw_items":[{"item_name":"收入","raw_value":200}]}'),
        ('SH','SH.600000','2024-06-30','csv','b',1,'2024-08-11 00:00+08','{"currency":"CNY","filing_date":"2024-08-01"}');
        INSERT INTO balance_sheet(market,symbol,business_date,provider,identity_key,job_id,updated_at,extra,assets) VALUES
        ('HK','HK.00700','2024-06-30','csv','c',1,'2024-08-01','{"currency":"CNY","filing_date":"2024-08-10"}',100);
        INSERT INTO cashflow_statement(market,symbol,business_date,provider,identity_key,job_id,updated_at,extra,operating) VALUES
        ('HK','HK.00700','2024-06-30','csv','d',1,'2024-08-01','{"currency":"USD"}',5);
        INSERT INTO fx_rate(market,business_date,provider,identity_key,job_id,updated_at,base,quote,rate,fix_at) VALUES
        ('HK','2024-06-28','csv','f',1,'2024-06-28','HKD','CNY',0.8,'2024-06-28'),
        ('HK','2024-06-30','csv','g',1,'2024-06-30','CNY','HKD',1.15,'2024-06-30'),
        ('HK','2024-07-01','csv','h',1,'2024-07-01','CNY','HKD',2,'2024-07-01')""")
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        url = "research/fundamentals/HK.00700?report_period=2024-06-30&as_of=2024-08-"
        assert client.get(url + "09").status_code == 401
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        assert client.get(url + "09").json()["status"] == "period_not_disclosed"
        result = client.get(url + "10").json()
        row = result["reports"]["利润表"][0]
        assert row["body"]["standard"] == "HKFRS"
        assert float(row["conversion"]["amounts"]["revenue"]) == 240
        assert row["conversion"]["samples"] == 2
        balance = result["reports"]["资产负债表"][0]["conversion"]
        assert (
            balance["method"] == "closing"
            and float(balance["amounts"]["assets"]) == 115
        )
        assert result["reports"]["现金流量表"] == []
        assert result["missing_filing_dates"] == {"现金流量表": 1}
        assert (
            client.get(url.replace("06-30", "03-31") + "10").json()["status"]
            == "period_not_disclosed"
        )
        mainland = url.replace("HK.00700", "SH.600000")
        assert client.get(mainland + "10").json()["reports"]["利润表"] == []
        assert (
            client.get(mainland + "11").json()["reports"]["利润表"][0]["conversion"][
                "method"
            ]
            == "original"
        )
        assert client.get(url.replace("06-30", "12-31") + "10").status_code == 422


def test_history_across_stores(cfg):
    """实际写入估值分区，验证同日可见、截止日前不可见及外汇缺口。"""
    from datetime import datetime

    from guanlan.collection.engine import store
    from guanlan.market.windows import ZONE
    from guanlan.research.fundamentals import snapshot

    with cfg.db() as db:
        db.execute("""INSERT INTO job(request_key,payload,kind) VALUES ('valuation','{}','collection');
        INSERT INTO balance_sheet(market,symbol,business_date,provider,identity_key,job_id,updated_at,extra,assets) VALUES
        ('HK','HK.00700','2024-06-30','csv','no_rate',1,'2024-08-01','{"currency":"USD","filing_date":"2024-08-10"}',100)""")
        store(
            db,
            {"id": 1},
            "估值",
            "HK",
            "csv",
            [
                {
                    "k": "v1",
                    "d": "2024-08-10",
                    "s": "HK.00700",
                    "b": {"pe": "12", "pb": "3", "basis": "ttm"},
                }
            ],
        )
    with cfg.db() as db:
        result = snapshot(db, "HK.00700", datetime.now(ZONE).date())
        assert result["valuation"]["pe"]["samples"] == 1
        assert (
            result["reports"]["资产负债表"][0]["conversion"]["method"] == "missing_fx"
        )
        assert not snapshot(
            db, "HK.00700", datetime.fromisoformat("2024-08-11").date()
        )["history"]


def test_hk_report_aliases():
    def mapped(name, values):
        return accounts(
            name, [{"item_name": k, "raw_value": v} for k, v in values.items()]
        )

    assert mapped("利润表", {"毛利": 0, "除税后溢利": 10, "股东应占溢利": 8}) == {
        "gross_profit": "0",
        "net_income": "10",
        "parent_profit": "8",
    }
    assert mapped("资产负债表", {"少数股东权益": 2, "保留溢利(累计亏损)": -3}) == {
        "minority": "2",
        "retained_earnings": "-3",
    }
    assert mapped(
        "现金流量表",
        {
            "融资前现金净额": 13,
            "经营业务现金净额": 23,
            "投资业务现金净额": -10,
            "融资业务现金净额": 4,
        },
    ) == {"operating": "23", "investing": "-10", "financing": "4"}
    assert mapped("利润表", {"除税后溢利": 10, "年内溢利": 12}) == {}
