"""使用模拟东财和隔离数据库验证识别范围、版本及六项原始字段。"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.collection.engine import normalize, store
from guanlan.collection.events import collect
from guanlan.dragon import seat_directory as directory
from guanlan.dragon.profiles import profile_labels, save_profile
from guanlan.dragon.recognition import update_profiles
from guanlan.market.windows import ZONE
from guanlan.review.seats import disclosures
from test_dragon import seed

DAY = date(2026, 12, 31)
BRANCH = "联储证券股份有限公司浙江分公司"


def offline(*args):
    raise httpx.ConnectError("offline")


def test_reference(monkeypatch):
    monkeypatch.setattr(directory, "_download", offline)
    assert not directory.load_directory(date(2026, 1, 1)).matches
    index = directory.load_directory(DAY)
    assert "内置名录" in index.source
    assert directory.classify(BRANCH, index)[0].name == "上塘路"
    assert directory.classify("浙江分公司", index) == (None, False)
    assert directory.classify("沪股通专用", index)[0].kind == "陆股通"
    assert directory.classify("高盛(中国)证券", index) == (None, False)
    assert directory.classify("QFII专用", index)[0].kind == "外资"
    assert directory.classify("证券自营", index)[0].kind == "券商自营"
    assert directory.classify("基金专用", index)[0].kind == "机构"
    index.matches[BRANCH].append(directory.Match("游资", "第二候选", "证据", 80))
    assert directory.classify(BRANCH, index) == (None, True)


def test_online_directory(monkeypatch):
    """只取不晚于观察日的版本，不接受低置信、无效、未来和单次记录。"""

    def get(client, url):
        if "api.github.com" in url:
            return b'[{"name":"youzi-seat-label-collection-2027-01-02.csv"},{"name":"youzi-seat-label-collection-2026-10-01.csv"}]'
        assert url.endswith("2026-10-01.csv")
        return """当前元数据有效,置信度,游资标签,营业部全称,最近观测,独立观测次数,标签类型
是,A-高,量化基金,甲,2026-09-09,6,策略/量化集群
是,B-中,样本,乙,2026-09-09,3,游资别名/路线席位
否,A-高,样本,丙,2026-09-09,3,游资别名/路线席位
是,A-高,样本,丁,2026-11-09,3,游资别名/路线席位
是,A-高,样本,戊,2026-09-09,1,游资别名/路线席位""".encode()

    monkeypatch.setattr(directory, "_download", get)
    index = directory.load_directory(DAY)
    assert list(index.matches) == ["甲"]
    assert index.matches["甲"][0].kind == "量化"


def test_legacy_columns_and_facts(cfg):
    config = Config("alembic.ini")
    command.downgrade(config, "059")
    with cfg.db() as db:
        task = db.execute(
            "INSERT INTO job(kind,request_key,payload,state) VALUES ('collection','seat060','{}','succeeded') RETURNING id"
        ).fetchone()
        db.execute(
            """INSERT INTO lhb_seat(market,business_date,provider,identity_key,job_id,dept_name)
                      VALUES('SH',%s,'csv','old',%s,'旧样本')""",
            (DAY, task["id"]),
        )
    command.upgrade(config, "head")
    command.upgrade(config, "head")

    def call(url, params):
        record = {
            "TRADE_DATE": str(DAY),
            "SECURITY_CODE": "600001",
            "OPERATEDEPT_CODE": "99999",
            "OPERATEDEPT_NAME": "沪股通",
            "OPERATEDEPT_CODE_OLD": "0012",
            "TRADE_ID": "0034",
            "CHANGE_TYPE": "001",
            "ACCUM_VOLUME": 98765,
            "RISE_PROBABILITY_3DAY": 37.5,
            "TOTAL_BUYER_SALESTIMES_3DAY": 8,
            "BUY": 0,
            "SELL": None,
        }
        return SimpleNamespace(
            json=lambda: {"result": {"pages": 1, "count": 1, "data": [record]}}
        )

    records = []
    for row in collect(call, "席位", ["SH"], DAY, DAY):
        k, d, s, b = normalize("席位", "SH", row)
        records.append({"k": k, "d": d, "s": s, "b": b})
    with cfg.db() as db:
        assert (
            db.execute(
                "SELECT trade_id FROM lhb_seat WHERE identity_key='old'"
            ).fetchone()["trade_id"]
            is None
        )
        store(db, task, "席位", "SH", "eastmoney", records)
        rows = db.execute(
            "SELECT * FROM lhb_seat WHERE provider='eastmoney'"
        ).fetchall()
        assert len(rows) == 2
        r = rows[0]
        assert (r["dept_code_old"], r["trade_id"], r["reason_code"]) == (
            "0012",
            "0034",
            "001",
        )
        assert r["accum_volume"] == 98765 and r["rise_probability_3day"] == Decimal(
            "0.375"
        )
        assert (
            r["total_buyer_salestimes_3day"] == 8
            and r["buy"] == 0
            and r["sell"] is None
        )
        assert all(row["code"] is None for row in disclosures([], rows))


def test_recognize_api(cfg, monkeypatch):
    monkeypatch.setattr(directory, "_download", offline)
    day = datetime.now(ZONE).date() - timedelta(days=1)
    with cfg.db() as db:
        seed(db, day)
        db.execute(
            "UPDATE lhb_seat SET dept_name=CASE dept_code WHEN 'A' THEN %s ELSE '深股通专用' END",
            (BRANCH,),
        )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        params = {"market": "SH", "day": str(day), "window": 20}
        url = "dragon/recognize"
        assert client.post(url, json=params).status_code == 401
        assert client.post("login", json={"password": "test-password"}).is_success
        assert client.post(url, json={**params, "window": 7}).status_code == 422
        assert client.post(url, json={**params, "market": "SZ"}).json()["total"] == 0
        result = client.post(url, json=params).json()
        assert result["counts"] == {"created": 2}
        assert result["kinds"] == {"游资": 1, "陆股通": 1}
        assert client.post(url, json=params).json()["counts"] == {"unchanged": 2}
        profile = client.get("overview?section=profiles&window=20").json()["profiles"]
        assert any(p["label"] == "游资：上塘路" and p["automatic"] for p in profile)
        assert not client.get(f"dragon/aliases?day={day - timedelta(days=1)}").json()
        manual = {
            "code": "A",
            "since": str(day),
            "until_day": str(day),
            "label": "游资：人工",
            "confidence": 90,
            "evidence": "校对",
        }
        assert client.put("dragon/alias", json=manual).is_success
        assert client.post(url, json=params).json()["counts"]["protected"] == 1
        assert (
            client.get(f"dragon/aliases?day={day}").json()["A"]["label"] == "游资：人工"
        )
        assert (
            client.put("dragon/alias", json={**manual, "code": "99999"}).status_code
            == 422
        )


def test_change_and_conflict(cfg):
    idx = directory.Directory(
        DAY, "测试", {"甲": [directory.Match("游资", "甲组", "原资料", 80)]}
    )
    names = {"A": {"甲"}, "B": {"一", "二"}, "C": {"丙"}}
    with cfg.db() as db:
        save_profile(
            db, "A", DAY + timedelta(days=3), date.max, "机构：人工", "依据", 90
        )
        counts = update_profiles(db, names, DAY, idx)["counts"]
        assert counts == {"created": 1, "conflicts": 1, "unknown": 1}
        idx.matches["甲"] = [directory.Match("游资", "乙组", "新资料", 80)]
        assert (
            update_profiles(db, names, DAY + timedelta(days=1), idx)["counts"][
                "updated"
            ]
            == 1
        )
        assert [
            profile_labels(db, d, d)[0]["label"]
            for d in (DAY, DAY + timedelta(days=1), DAY + timedelta(days=3))
        ] == ["游资：甲组", "游资：乙组", "机构：人工"]
