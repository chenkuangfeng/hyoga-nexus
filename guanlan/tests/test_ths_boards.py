"""隔离验证同花顺目录、分页拒绝、独立提交和概念指数身份。"""

from datetime import date, datetime

import httpx
import pytest
from guanlan import jobs, schedules
from guanlan.collection import engine, query, ths_boards
from guanlan.collection.catalog import Selection, candidates
from guanlan.market.windows import ZONE


def page_html(name, quote, kind, items, count=2, pager=""):
    links = "".join(
        f'<a href="http://q.10jqka.com.cn/{kind}/detail/code/{code}/">{title}</a>'
        for code, title in items
    )
    rows = "".join(
        f"<tr><td>{i}</td><td>{600000 + i}</td><td>股票</td><td>10</td><td>2</td></tr>"
        for i in range(1, count + 1)
    )
    return (
        f'<div class="cate_inner">{links}</div><div class="board-hq"><h3>{name}<span>{quote}</span></h3></div>'
        f'<input id="clid" value="{quote}"><table class="m-pager-table"><tbody>{rows}</tbody></table>{pager}'
    ).encode("gb18030")


def test_concept_line():
    """概念详情代码与指数代码不同，按日期截取，不能按行业代码拼接。"""

    def call(url, **kwargs):
        if url.endswith("/308760/"):
            return httpx.Response(
                200,
                content=page_html("绿色电力", "885936", "gn", [("308760", "绿色电力")]),
            )
        assert url.endswith("/bk_885936/01/2026.js")
        return httpx.Response(
            200,
            text='quotebridge_v4_line_bk_885936_01_2026({"data":"20260105,10,11,9,10,10,100;20260106,10,12,10,11,15,165"})',
        )

    day = date(2026, 1, 6)
    (row,) = ths_boards.extract(call, "概念日线", day, day, {})
    assert row["subject"] == "同花顺 · 绿色电力"
    assert row["original"]["收盘"] == "11"
    assert row["original"]["涨跌幅"] == "10.0000"
    assert candidates("auto", "概念成员", "SH") == ["akshare"]
    assert candidates("auto", "板块目录", "SH") == ["eastmoney"]


def test_qualified_members(cfg, monkeypatch):
    """同花顺成员只落完整名单；分页被拒的板块不覆盖其他股票。"""
    codes = [("881121", "半导体"), ("881169", "贵金属")]

    def request(self, method, url, **kwargs):
        req = httpx.Request(method, url)
        if "/page/2/" in url:
            return httpx.Response(401, request=req)
        if url.endswith("/881121/"):
            data = page_html(
                "半导体",
                "881121",
                "thshy",
                codes,
                20,
                '<span class="page_info">1/2</span>',
            )
        elif url.endswith("/881169/"):
            data = page_html("贵金属", "881169", "thshy", codes)
        else:
            assert url.endswith("/308760/")
            data = page_html("绿色电力", "885936", "gn", [("308760", "绿色电力")])
        return httpx.Response(200, request=req, content=data)

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    for owner, ds in [("reference", "板块目录"), ("boards", "行业成员")]:
        with cfg.db() as db:
            schedules.update_task(
                db,
                owner,
                collection=Selection(
                    source="ths",
                    years=1,
                    datasets=[ds],
                    targets={"industry": ["贵金属", "半导体"]},
                ),
            )
            job = engine.enqueue(
                db, owner, ds, "manual", operation="history", now=datetime.now(ZONE)
            )
        assert jobs.run_one(cfg)
        with cfg.db() as db:
            state = db.execute(
                "SELECT state,result FROM job WHERE id=%s", (job,)
            ).fetchone()
            if ds == "板块目录":
                assert state["state"] == "succeeded", state
                options = query.catalog(db)["target_choices"]
                assert set(options["ths_industry"]) == {"贵金属", "半导体"}
                assert options["industry"] == []
            else:
                assert state["state"] == "partial", state
                assert state["result"][1]["error"] == "source_rejected"
                assert query.records(db, ds, "", None, None, 1)["total"] == 2


def test_bad_page():
    def call(*args, **kwargs):
        return httpx.Response(
            200,
            content=page_html("半导体", "881121", "thshy", [("881121", "半导体")], 20),
        )

    with pytest.raises(ValueError, match="incomplete"):
        list(
            ths_boards.extract(
                call, "行业成员", date.today(), datetime.now(ZONE).date(), {}
            )
        )


def test_missing_years():
    first, last = date(2026, 12, 31), date(2027, 1, 1)
    assert ths_boards.missing_years(first, last, {first}, {}) == {2027}
    assert not ths_boards.missing_years(first, last, {first}, {last: False})
    assert ths_boards.missing_years(first, last, set(), {last: False}) == {2026}


def test_legacy_full_members_requires_eastmoney():
    with pytest.raises(ValueError, match="invalid_input"):
        Selection(source="ths", years=1, datasets=["行业成员"], all_members=True)
