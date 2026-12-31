"""板块目录与网络错误回归，不访问外部网络。"""

from datetime import date

import httpx
import pytest
from guanlan.collection import board_directory, feeds
from guanlan.collection.catalog import Selection

DAY = date(2026, 12, 31)
PAGE = """<div class="bkselectorpop"><ul class="pop_slider">
<li class="at">行业</li><li>概念</li><li>地域</li></ul>
<div class="pop-cont"><a href="/bkzj/BK0475.html">银行Ⅱ</a></div>
<div class="pop-cont" style="display:none"><a href="/bkzj/BK1234.html">DRG/DIP</a></div>
<div class="pop-cont"><a href="/bkzj/BK0149.html">安徽板块</a></div></div>"""


def test_directory_disconnect():
    """第二类断开时整批切换，避免两份目录串用。"""
    calls = []

    def call(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return httpx.Response(200, json={"data": {"total": 1, "diff": [{"f12": "BK1111", "f14": "旧"}]}})
        if len(calls) == 2:
            raise httpx.RemoteProtocolError("disconnect")
        assert url == board_directory.PAGE
        return httpx.Response(200, text=PAGE)

    cache = {}
    for market in ("SH", "SZ"):
        rows = list(feeds.eastmoney(call, "板块目录", market, [], DAY, DAY, cache))
        assert [(r["group_type"], r["group_id"], r["name"]) for r in rows] == [
            ("industry", "BK0475", "银行Ⅱ"), ("concept", "BK1234", "DRG/DIP")
        ]
    assert len(calls) == 3
    Selection(source="auto", years=1, datasets=["行业成员", "概念成员"],
              targets={"industry": ["银行Ⅱ"], "concept": ["DRG/DIP", "HS300_"]})


@pytest.mark.parametrize("bad", [PAGE[:160], PAGE.replace("BK1234", "BK0475"), PAGE.replace("概念", "其他")])
def test_invalid_directory(bad):
    with pytest.raises(ValueError):
        board_directory.parse_page(bad)


def test_limits():
    def limited(*args):
        raise ValueError("rate_limited")

    with pytest.raises(ValueError, match="rate_limited"):
        list(board_directory.fetch(lambda *_: pytest.fail("不应切换"), limited, DAY, {}))


@pytest.mark.parametrize(("name", "kind"), [("行业资金历史", "industry"), ("概念资金历史", "concept")])
def test_fund_code_lookup(name, kind, monkeypatch, tmp_path):
    """运行已安装的 AKShare，只允许请求已匹配的资金代码，不再调用远端目录。"""
    from guanlan.collection import public

    (tmp_path / "sitecustomize.py").write_text("""
import requests
def offline(self, request, **kwargs):
    assert '/fflow/daykline/get?' in request.url and 'secid=90.BK1036' in request.url
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"data":{"klines":["2026-12-31,1,2,3,4,5,6,7,8,9,10,11,12,13,14"]}}'
    return response
requests.adapters.HTTPAdapter.send = offline
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    gates = []
    cache = {"board_codes": {kind: {"示例": "BK1036"}}, "targets": {kind: ["示例"]}}
    rows = list(public.extract(gates.append, name, "SH", [], DAY, DAY, cache))
    assert gates == [None]
    assert len(rows) == 1 and rows[0]["subject"] == "示例"
