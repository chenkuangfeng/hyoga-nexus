"""年度可比性、困境模型、企业价值口径及本地快照回归。"""

from datetime import date

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection.engine import store
from guanlan.research.financial_health import annuals, health
from guanlan.research.valuation import Scenario, dcf

BASE = {
    "fcff": 100,
    "shares": 100,
    "growth": 0,
    "terminal": 0,
    "wacc": 0.1,
    "net_debt": 150,
    "minority": 50,
}


def test_models():
    current = {
        "assets": 120,
        "equity": 60,
        "liabilities": 60,
        "current_assets": 50,
        "current_liabilities": 20,
        "retained_earnings": 15,
        "ebit": 16,
        "revenue": 130,
        "net_income": 12,
        "operating": 14,
        "long_term_debt": 10,
        "cost": 70,
        "equity_issued": 0,
    }
    prior = {
        "assets": 100,
        "equity": 40,
        "net_income": 7,
        "current_assets": 30,
        "current_liabilities": 20,
        "revenue": 80,
        "cost": 50,
        "long_term_debt": 20,
    }
    years = [{"values": r} for r in (current, prior, {"assets": 90})]
    result = health(years, 200, True)
    assert result["f"] == 9
    current["gross_profit"] = 0
    assert health(years, 200, True)["tests"]["毛利率改善"] is False
    current.pop("gross_profit")
    assert result["dupont"]["roe"] == pytest.approx(0.24)
    assert result["z"] == pytest.approx(
        (1.2 * 30 + 1.4 * 15 + 3.3 * 16 + 130) / 120 + 0.6 * 200 / 60
    )
    assert health(years, 200, False)["z"] is None
    current.pop("equity_issued")
    current.update(equity=0, operating=-1)
    partial = health(years[:2], None, True)
    assert partial["f"] is None and partial["tests"]["未发行普通股"] is None
    assert partial["z_missing"] == ["market_cap"] and partial["risks"]


def test_annual_scope():
    rows = [
        {
            "business_date": date(y, 12, 31),
            "provider": "csv",
            "id": y,
            "fetched_at": "sample",
            "body": {
                "currency": "HKD",
                "standard": "HKFRS",
                "period": "年报",
                "revenue": y,
            },
        }
        for y in (2025, 2024, 2023)
    ]
    assert len(annuals({"利润表": rows}, True)) == 3
    rows[1]["body"]["standard"] = "IFRS"
    assert len(annuals({"利润表": rows}, True)) == 1
    rows[0]["body"]["period"] = "中期"
    assert annuals({"利润表": rows}, True)[0]["day"].year == 2024


def test_discount():
    r = dcf(Scenario(**BASE), 800)
    assert float(r["enterprise"]) == 1000 and float(r["equity"]) == 800
    assert r["grid"][1]["cells"][1]["per_share"] == r["per_share"] == "8.000000"
    assert r["deviation"] == 0 and not r["notes"]
    assert sum(float(x["pv"]) for x in r["rows"]) + float(
        r["pv_terminal"]
    ) == pytest.approx(1000)
    for g in (0.1, 0.11):
        with pytest.raises(HTTPException, match="terminal_growth"):
            dcf(Scenario(**(BASE | {"terminal": g})), 800)
    cap = {
        "risk_free": 0.03,
        "beta": 1.2,
        "premium": 0.05,
        "debt_weight": 0.25,
        "debt_cost": 0.04,
        "tax": 0.25,
    }
    r = dcf(Scenario(**(BASE | {"capital": cap, "wacc": None, "terminal": 0.07})), 800)
    assert r["wacc"] == pytest.approx(0.075)
    assert r["grid"][0]["cells"][2]["per_share"] is None and len(r["notes"]) == 2


def test_valuation_api(cfg):
    command.downgrade(Config("alembic.ini"), "030")
    with cfg.db() as db:
        db.execute("""INSERT INTO job(kind,request_key,payload) VALUES ('collection','finance','{}');
        INSERT INTO income_statement(market,symbol,business_date,provider,identity_key,job_id,updated_at,report_id,extra,revenue,net_income)
        VALUES ('SH','SH.600000','2024-12-31','csv','a',1,'2025-01-01','a','{"currency":"CNY","standard":"CAS","filing_date":"2025-02-10"}',100,10),
        ('SH','SH.600000','2025-12-31','csv','b',1,'2026-01-01','b','{"currency":"CNY","standard":"CAS","filing_date":"2099-01-01"}',100,20)""")
        rows = [
            {
                "s": f"SH.60000{i}",
                "k": str(i),
                "d": day,
                "b": {"market_cap": 800, "basis": basis, "pe": pe},
            }
            for i, (day, basis, pe) in enumerate(
                [
                    ("2025-02-10", "ttm", 10),
                    ("2025-02-10", "ttm", 8),
                    ("2025-02-09", "ttm", 6),
                    ("2025-02-10", "static", 4),
                ]
            )
        ]
        store(db, {"id": 1}, "估值", "SH", "csv", rows)
    command.upgrade(Config("alembic.ini"), "head")
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        path = "research/valuation/SH.600000"
        assert c.get(path).status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert not c.post(path, json={"as_of": "2025-02-09"}).json()["annuals"]
        data = {
            "as_of": date.today().isoformat(),
            "peers": ["SH.600001", "SH.600002", "SH.600003", "SH.600001"],
        }
        preview = c.post(path, json=data).json()
        assert preview["health"]["dupont"]["margin"] == 0.1
        assert preview["comparison"]["stats"]["pe"] == {
            "n": 1,
            "median": 8,
            "percentile": 1,
        }
        assert not c.get(path).json()
        assert (
            c.post(path, json=data | {"scenario": BASE | {"wacc": 0}}).status_code
            == 422
        )
        saved = c.post(path, json=data | {"scenario": BASE}).json()
        assert saved["dcf"]["deviation"] == 0
        assert c.post(path, json=data | {"scenario": BASE}).json()["id"] == saved["id"]
        assert len(c.get(path).json()) == 1
        with cfg.db() as db:
            db.execute("UPDATE income_statement SET net_income=99")
        assert c.get(path + "/" + str(saved["id"])).json() == saved
        assert (
            c.get("research/valuation/SH.600001/" + str(saved["id"])).status_code == 404
        )
