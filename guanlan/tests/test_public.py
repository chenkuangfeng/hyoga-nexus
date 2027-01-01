"""公开来源的 SDK 参数、交易日、任务范围与授权浏览回归。"""

import inspect
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.collection import public
from guanlan.collection.catalog import OWNER, PUBLIC, SCHEMA, Selection, markets
from guanlan.collection.engine import normalize
from guanlan.collection.public_catalog import DATASETS
from guanlan.market.windows import ZONE

DAY = date(2026, 6, 30)


def test_catalog_sdk_contract():
    """全部入口均可绑定锁定版 SDK，字典与投影名称一一对应。"""
    import akshare

    assert len(DATASETS) == 55
    for name, spec in DATASETS.items():
        assert OWNER[name] == spec.group
        assert (name in PUBLIC) == (spec.scope != "stock")
        assert set(spec.markets.split()) == set(markets("auto", name))
        assert (
            tuple(v[0] for v in SCHEMA[name]["fields"].values() if v[2] == "来源原值")
            == spec.columns
        )
        market = spec.markets.split()[0]
        symbol = market + (".00700" if market == "HK" else ".600519")
        if spec.scope != "notice" and not spec.function.startswith("ths_"):
            fn = getattr(akshare, spec.function)
            requests = list(public.requests_for(name, [symbol], DAY, DAY, {}))
            assert requests
            for _, _, kwargs in requests:
                inspect.signature(fn).bind(**kwargs)
        row = dict.fromkeys(spec.columns, 1)
        if spec.dimension not in ("-", "*"):
            row[spec.dimension] = "1"
        if spec.day != "-":
            row[spec.day] = {"月份": "202606", "季度": "2026年2季度"}.get(
                spec.day, DAY.isoformat()
            )
        fact = public.map_row(name, symbol if spec.scope == "stock" else name, DAY, row)
        assert normalize(name, market, fact)[1] == DAY.isoformat(), name


def test_isolated_sdk(tmp_path, monkeypatch):
    """使用 SDK 替身验证管道限流握手和输出，禁止真实联网。"""
    (tmp_path / "akshare.py").write_text("""
import pandas as pd
import requests
def stock_news_em(symbol):
    def offline(self,request,**kwargs):
        response=requests.Response()
        response.status_code=200
        response._content=b"{}"
        return response
    requests.adapters.HTTPAdapter.send=offline
    requests.get("https://offline.invalid")
    return pd.DataFrame([{"关键词":symbol,"发布时间":"2026-06-30"}])
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    gates = []
    rows = list(public.sdk(gates.append, "个股新闻", [{"symbol": "600519"}]))
    assert rows == [[0, {"关键词": "600519", "发布时间": "2026-06-30"}]]
    assert gates == [None]


def test_public_scope():
    """不同交易时刻独立，禁止混入其他证券，基金代码必须是六位数字。"""
    with pytest.raises(ValueError):
        Selection(source="auto", datasets=["基金股票组合"], targets={"fund": ["bad"]})
    with pytest.raises(ValueError, match="identity"):
        public.map_row(
            "深市互动问答",
            "SZ.000001",
            DAY,
            {
                "股票代码": "000002",
                "问题编号": "2",
                "提问时间": str(DAY),
                "问题": "测试",
            },
        )
    keys = []
    for minute in ("09:15", "09:16"):
        row = public.map_row(
            "盘前分钟", "SH.600519", DAY, {"时间": f"{DAY} {minute}", "开盘": 1}
        )
        keys.append(normalize("盘前分钟", "SH", row)[0])
    assert len(set(keys)) == 2


def test_public_schedule(cfg, monkeypatch):
    """计划范围驱动真实队列、写入与浏览，同一板块日期重复运行幂等。"""

    def sdk(call, name, params):
        assert name == "行业日线"
        assert [p["symbol"] for p in params] == ["电池", "银行"]
        for i in range(2):
            yield (
                i,
                {
                    "日期": str(datetime.now(ZONE).date()),
                    "收盘": 12.34,
                    "额外字段": "原值",
                },
            )

    monkeypatch.setattr(public, "sdk", sdk)
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        path = "schedules/boards"
        plan = {
            "source": "auto",
            "datasets": ["行业日线"],
            "years": 1,
            "targets": {"industry": ["电池", "银行"]},
        }
        assert client.patch(path, json={"collection": plan}).is_success
        for i in range(2):
            assert client.post(
                path + "/run", headers={"Idempotency-Key": str(i)}
            ).is_success
            assert jobs.run_one(cfg)
            log = client.get(path + "/logs").json()[0]
            assert log["state"] == "succeeded", log
            result = client.get("datasets/行业日线").json()
            assert result["total"] == 2
            assert result["rows"][0]["body"]["closing"] == "12.34"
        plan["targets"]["industry"] = ["银行"]
        assert client.patch(path, json={"collection": plan}).is_success
        result = client.get("datasets/行业日线").json()
        assert result["total"] == 1 and result["rows"][0]["body"]["subject"] == "银行"

        coverage = client.get("datasets/行业日线/coverage").json()
        assert coverage["rows"][0]["records"] == 1
        assert client.put(
            "research/options", json={"disabled": ["eastmoney", "ths"]}
        ).is_success
        assert client.post(
            path + "/run", headers={"Idempotency-Key": "disabled"}
        ).is_success
        assert jobs.run_one(cfg)
        assert (
            client.get(path + "/logs").json()[0]["result"][0]["error"]
            == "source_disabled"
        )


def test_notice_fields_and_pending_ipo(monkeypatch):
    """兼容中证检索高亮及旧字段，未上会的空日期不能冲掉已上会记录。"""
    from types import SimpleNamespace

    items = [
        {"id": 1, "headline": "<b>关于调整沪深300</b>等指数", "itemDate": "2026-06-01"},
        {"id": 2, "title": "调样公告", "publishDate": "2026-06-02"},
    ]
    result = SimpleNamespace(json=lambda: {"total": 2, "data": items})
    notices = list(public.notices(lambda *a, **kw: result))
    assert notices[0]["标题"] == "关于调整沪深300等指数"
    assert [row["公告日期"] for row in notices] == ["2026-06-01", "2026-06-02"]
    rows = [
        (0, {"上会日期": None, "审核状态": "未上会"}),
        (0, {"上会日期": str(DAY), "企业名称": "测试", "审核状态": "通过"}),
    ]
    monkeypatch.setattr(public, "sdk", lambda *args: rows)
    facts = list(public.extract(None, "IPO审核进度", "SH", [], DAY, DAY, {}))
    assert [f["record_id"] for f in facts] == ["测试"]


def test_sdk_empty_period_and_excel(tmp_path, monkeypatch):
    """首个空期允许继续，非首响应缺页必须失败，Excel 字节流在子进程读取。"""
    (tmp_path / "akshare.py").write_text("""
from io import BytesIO
import pandas as pd
import requests

def offline(self, request, **kwargs):
    response = requests.Response()
    response.status_code = 200
    response.url = request.url
    response._content = (b'{"code":9201,"result":null}' if "empty" in request.url
                         else b'{"code":0,"result":{"pages":1}}')
    return response

requests.adapters.HTTPAdapter.send = offline

def stock_sy_jz_em(date):
    url = "https://datacenter-web.eastmoney.com/api/data/v1/get?date="
    requests.get(url + date).json()["result"]["pages"]
    if date == "broken":
        requests.get(url + "empty").json()["result"]["pages"]
    return pd.DataFrame([{"period": date}])

def fund_etf_scale_szse():
    buf = BytesIO()
    pd.DataFrame([{"code": 123}]).to_excel(buf, index=False, engine="openpyxl")
    return pd.read_excel(buf.getvalue(), engine="openpyxl")
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    gates = []
    params = [{"date": "empty"}, {"date": "valid"}]
    assert list(public.sdk(gates.append, "商誉减值专题", params)) == [[1, {"period": "valid"}]]
    assert gates == [None, None]
    with pytest.raises(ValueError, match="invalid_response"):
        list(public.sdk(gates.append, "商誉减值专题", [{"date": "broken"}]))
    assert list(public.sdk(gates.append, "深市ETF份额", [{}])) == [[0, {"code": 123}]]


@pytest.mark.parametrize("name", ["北交所两融汇总", "北交所两融明细"])
def test_margin_empty_monday(monkeypatch, name):
    """周一无数据时允许查询上周五，单日修复不能跨出请求区间。"""
    calls = []

    def sdk(call, dataset, params):
        calls.append(params[0]["date"])
        if calls[-1] == "20261225":
            yield 0, {"证券代码": "920001", "融资余额": 100}

    monkeypatch.setattr(public, "sdk", sdk)
    monday = date(2026, 12, 28)
    friday = date(2026, 12, 25)
    rows = list(public.extract(None, name, "BJ", [], friday, monday, {}))
    assert [row["trade_date"] for row in rows] == [str(friday)]
    assert calls == ["20261228", "20261225"]
    calls.clear()
    assert not list(public.extract(None, name, "BJ", [], monday, monday, {}))
    assert calls == ["20261228"]


def test_sse_chinese_dates_and_directory(tmp_path, monkeypatch):
    """隔离进程首次读取目录，下一只股票从任务内复用，原始时间仍可追查。"""
    root = tmp_path / "akshare"
    sub = root / "stock_feature"
    sub.mkdir(parents=True)
    (root / "__init__.py").write_text("from .stock_feature.stock_sns_sseinfo import stock_sns_sseinfo")
    (sub / "stock_sns_sseinfo.py").write_text("""
from pathlib import Path
import pandas as pd

def _fetch_stock_uid():
    Path(__file__).with_suffix(".seen").touch(exist_ok=False)
    return {"600006": "181", "600000": "65"}

def stock_sns_sseinfo(symbol):
    return pd.DataFrame([{"股票代码": symbol, "问题": _fetch_stock_uid()[symbol],
                          "问题时间": "2026年06月17日 16:42", "回答时间": "2026年06月24日 10:43"}])
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    cache = {}
    for code in ("600006", "600000"):
        row, = public.extract(None, "沪市互动问答", "SH", ["SH." + code], DAY.replace(day=1), DAY, cache)
        assert row["trade_date"] == "2026-06-17"
        assert row["replied_time"] == "2026-06-24T10:43"
        assert row["original"]["回答时间"] == "2026年06月24日 10:43"
