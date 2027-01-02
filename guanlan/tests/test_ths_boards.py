"""隔离验证同花顺目录、分页拒绝、独立提交和概念指数身份。"""

from datetime import date, datetime

import httpx
import pytest
from guanlan.collection import query, ths_boards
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
        if url.endswith(("/308760/", "/gn/")):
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
    (row,) = ths_boards.extract(call, "同花顺概念日线", day, day, {})
    assert row["subject"] == "绿色电力"
    assert row["original"]["收盘"] == "11"
    assert "涨跌幅" not in row["original"]
    assert candidates("auto", "同花顺概念成员", "SH") == ["ths"]
    assert candidates("auto", "同花顺板块目录", "SH") == ["ths"]


@pytest.mark.parametrize(
    "ds",
    [
        "六类池",
        "龙虎榜",
        "席位",
    ],
)
def test_fixed_eastmoney(ds):
    """自动和手选共用东财路由，旧计划及逐项覆盖都不能切换分类。"""
    route = "eastmoney"
    catalog = query.catalog()
    assert catalog["eastmoney_routes"][ds] == route
    assert set(catalog["options"][ds]) - {"csv"} == {"auto", route}
    for source in ("auto", route):
        assert candidates(source, ds, "SH", prefer_tushare=True) == [route]
    for source in ("ths", "sina", "tushare_pro"):
        assert not candidates(source, ds, "SH")
        with pytest.raises(ValueError, match="invalid_input"):
            Selection(source=source, years=1, datasets=[ds])
        with pytest.raises(ValueError, match="invalid_input"):
            Selection(
                source="auto",
                years=1,
                datasets=[ds],
                rules={ds: {"source": source, "years": 1}},
            )


def test_bad_page():
    def call(*args, **kwargs):
        return httpx.Response(
            200,
            content=page_html("半导体", "881121", "thshy", [("881121", "半导体")], 20),
        )

    with pytest.raises(ValueError, match="incomplete"):
        list(
            ths_boards.extract(
                call, "同花顺行业成员", date.today(), datetime.now(ZONE).date(), {}
            )
        )


def test_missing_years():
    first, last = date(2026, 12, 31), date(2027, 1, 1)
    assert ths_boards.missing_years(first, last, {first}, {}) == {2027}
    assert not ths_boards.missing_years(first, last, {first}, {last: False})
    assert ths_boards.missing_years(first, last, set(), {last: False}) == {2026}


def test_legacy_full_members_rejected():
    with pytest.raises(ValueError, match="all_members"):
        Selection(source="ths", years=1, datasets=["行业成员"], all_members=True)


def fund_page(count=50):
    """构造净额与逐项舍入差值不同的即时榜。"""
    header = "序号 行业 行业指数 涨跌幅 流入资金(亿) 流出资金(亿) 净额(亿) 公司家数 领涨股 涨跌幅 当前价(元)"
    html = '<a class="cur J-board-item">即时</a><span class="page_info">1/8</span><table class="J-ajax-table"><thead><tr>'
    html += "".join(f"<th>{v}</th>" for v in header.split()) + "</tr></thead><tbody>"
    for i in range(count):
        name = f"板块{i}" if i else "绿色电力"
        board = (
            f'<a href="https://q.10jqka.com.cn/gn/detail/code/{308760 + i}/">{name}</a>'
        )
        leader = '<a href="https://stockpage.10jqka.com.cn/600519/">测试</a>'
        cells = [i + 1, board, 110, "2%", 547.79, 440.68, 107.10, 20, leader, "3%", 15]
        html += "<tr>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>"
    return (html + "</tbody></table>").encode("gb18030")


def test_fund_incomplete():
    from guanlan.collection.ths_funds import first_page

    for content in (
        fund_page(49),
        fund_page().replace(b"308761", b"308760"),
        fund_page().replace(b"1/8", b"2/8"),
    ):
        with pytest.raises(ValueError):
            first_page(
                lambda *a, content=content, **kw: httpx.Response(200, content=content),
                "同花顺概念资金首页",
            )


def test_ths_pipeline(cfg, monkeypatch):
    """真实任务、迁移与 API。隔离数据，成员绝不向过去填充，重采替换退榜成员。"""
    from datetime import timedelta

    from fastapi.testclient import TestClient
    from guanlan import jobs, schedules
    from guanlan.api import create_app
    from guanlan.collection import engine
    from guanlan.collection.plans import dispatch

    now = datetime.now(ZONE)
    count = 2

    def request(self, method, url, **kw):
        if "/funds/gnzjl/" in url:
            content = fund_page()
        elif url.endswith("/600519/concept.html"):
            content = """<meta charset="utf-8"><title>测试(600519)</title>
            <table class="gnContent"><thead><tr><th>序号</th><th>概念名称</th></tr></thead>
            <tbody><tr><td>1</td><td clid="885936">绿色电力</td></tr>
            <tr><td>2</td><td cid="300888">未收录</td></tr></tbody></table>
            <ul class="otherList"><li><a class="J_popLink" tag="绿色电力" cid="308760">绿色电力</a></li>
            <li><a class="J_popLink" tag="未收录" cid="300888">未收录</a></li></ul>""".encode()
        elif "/thshy/" in url:
            content = page_html(
                "半导体", "881121", "thshy", [("881121", "半导体")], count
            )
        elif "/gn/" in url:
            content = page_html(
                "绿色电力", "885936", "gn", [("308760", "绿色电力")], count
            )
        elif "/bk_885936/01/" in url:
            year = int(url.rsplit("/", 1)[1][:4])
            data = f"{year}0101,10,12,9,11,100,1200"
            if year == now.year:
                data = f"{now:%Y%m%d},10,12,9,11,100,1200"
            content = (
                f'quotebridge_v4_line_bk_885936_01_{year}({{"data":"{data}"}})'.encode()
            )
        else:
            raise AssertionError(url)
        return httpx.Response(200, request=httpx.Request(method, url), content=content)

    monkeypatch.setattr(engine.CollectionClient, "request", request)
    monkeypatch.setattr(engine, "reserve", lambda *_: True)
    with cfg.db() as db:
        schedules.update_task(
            db,
            "flows",
            collection=Selection(
                source="auto", years=1, datasets=["同花顺概念资金首页"]
            ),
        )
        schedules.update_task(
            db,
            "reference",
            collection=Selection(source="auto", years=1, datasets=["同花顺板块目录"]),
        )
        schedules.update_task(
            db,
            "boards",
            collection=Selection(
                source="auto",
                years=1,
                datasets=["同花顺行业成员", "同花顺概念日线", "同花顺个股概念"],
                all_boards=["同花顺行业成员", "同花顺概念日线"],
                rules={"同花顺个股概念": {"scope": "stocks", "stocks": ["SH.600519"]}},
            ),
        )
    for key, plan in [("a", "base"), ("b", "capital"), ("c", "base"), ("d", "close")]:
        with cfg.db() as db:
            ids = dispatch(db, plan, key, now, manual=True)
            assert ids
        for job in ids:
            assert jobs.run_one(cfg)
            with cfg.db() as db:
                state = db.execute(
                    "SELECT state,result FROM job WHERE id=%s", (job,)
                ).fetchone()
                assert state["state"] == "succeeded", str(state)
        count = 1
    with cfg.db() as db:
        assert query.catalog(db)["target_choices"]["ths_concept"] == ["绿色电力"]
        assert (
            db.execute("SELECT count(*) n FROM public_ths_industry_members").fetchone()[
                "n"
            ]
            == 2  # 同日第二次执行复用首次完整名单。
        )
        assert "板块目录" not in query.catalog(db)["options"]
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        path = "dragon/boards?symbol=SH.600519&day="
        assert client.get(path + str(now.date())).status_code == 401
        assert client.post("login", json={"password": "test-password"}).is_success
        assert client.get(path + str(now.date() - timedelta(days=1))).json() == []
        rows = client.get(path + str(now.date())).json()
        assert len(rows) == 2, rows
        assert (
            float(rows[0]["flow_net_yi"]) == 107.10 and rows[1]["flow_net_yi"] is None
        )
        assert rows[0]["flow_leader"] == "测试"
        assert float(rows[0]["closing"]) == 11
        assert float(rows[0]["amount"]) == 1200
        assert "gain_rank" not in rows[0]
        assert rows[1]["name"] == "未收录" and rows[1]["code"] == "300888"
        industry = client.get(
            "dragon/boards?symbol=SH.600001&day=" + str(now.date())
        ).json()
        assert [(r["kind"], r["name"]) for r in industry] == [("行业", "半导体")]
        assert industry[0]["closing"] is None


def test_concept_pagination_and_missing_page():
    """概念每页十条，末页缺失不能输出已读取的头十条。"""
    first = page_html(
        "绿色电力",
        "885936",
        "gn",
        [("308760", "绿色电力")],
        10,
        '<span class="page_info">1/2</span>',
    )
    last = '<table class="m-pager-table"><tbody><tr><td>11</td><td>600011</td><td>测试</td><td>1</td><td>0</td></tr></tbody></table><span class="page_info">2/2</span>'
    day = datetime.now(ZONE).date()

    def call(url, **kwargs):
        return httpx.Response(
            200, content=last.encode("gb18030") if "/page/2/" in url else first
        )

    assert len(list(ths_boards.extract(call, "同花顺概念成员", day, day, {}))) == 11
    last = last.replace("2/2", "1/2")
    with pytest.raises(ValueError, match="incomplete"):
        next(ths_boards.extract(call, "同花顺概念成员", day, day, {}))


def test_observation_date_and_source():
    """旧日期不能用当前页面补齐，同花顺不降级到其他平台。"""
    from datetime import timedelta

    from guanlan.collection.public_catalog import THS_DATASETS

    old = datetime.now(ZONE).date() - timedelta(days=1)
    for ds, spec in THS_DATASETS.items():
        assert candidates("auto", ds, "SH", prefer_tushare=True) == ["ths"]
        assert candidates("eastmoney", ds, "SH") == []
        if spec.day == "-":
            with pytest.raises(ValueError, match="invalid_period"):
                next(ths_boards.extract(None, ds, old, old, {}))


def test_industry_levels():
    """行业名后缀不能删减，冲突分类和错股页面拒收。"""
    from guanlan.collection.ths_observations import stock_industry

    def read(extra="", symbol="SH.600519"):
        html = (
            '<meta charset="utf-8"><title>贵州茅台(600519) 行业对比</title><p class="threecate fl">三级行业分类：<span>食品饮料 -- 白酒Ⅱ -- 白酒Ⅲ （共<strong>20</strong>家）</span></p>'
            + extra
        )
        return stock_industry(
            lambda *a, **kw: httpx.Response(200, content=html.encode()), symbol
        )

    assert read() == {"一级行业": "食品饮料", "二级行业": "白酒Ⅱ", "三级行业": "白酒Ⅲ"}
    with pytest.raises(ValueError, match="incomplete"):
        read('<p class="threecate">二级行业分类：食品饮料 -- 白酒 （共20家）</p>')
    with pytest.raises(ValueError, match="identity"):
        read(symbol="SH.600001")


@pytest.mark.parametrize("fault", ["missing", "duplicate", "wrong_stock"])
def test_f10_concept_incomplete(fault):
    """对比列表缺行、代码复用或串股时拒绝发布整份观测。"""
    from guanlan.collection.ths_observations import stock_concepts

    extra = '<a class="J_popLink" tag="乙" cid="300001">乙</a>'
    if fault == "missing":
        extra = ""
    html = f"""<meta charset="utf-8"><title>测试(600519)</title>
        <table class="gnContent"><thead><tr><th>序号</th><th>概念名称</th></tr></thead>
        <tbody><tr><td>1</td><td>甲</td></tr></tbody></table>
        <ul class="otherList"><a class="J_popLink" tag="甲" cid="300001">甲</a>{extra}</ul>"""
    if fault == "missing":
        html = html.replace("</tbody>", "<tr><td>2</td><td>乙</td></tr></tbody>")
    if fault == "wrong_stock":
        html = html.replace(extra, "").replace("600519", "600518")
    with pytest.raises(ValueError):
        stock_concepts(
            lambda *a, **kw: httpx.Response(200, content=html.encode()), "SH.600519"
        )


def test_retire_snapshots(cfg):
    """从旧计划升级时仅取消快照任务，保留成员、日线与配置范围。"""
    from alembic import command
    from alembic.config import Config
    from psycopg.types.json import Jsonb

    command.downgrade(Config("alembic.ini"), "050")
    retired = "同花顺行业快照"
    kept = ["同花顺个股行业", "同花顺行业日线"]
    old = {
        "source": "auto",
        "years": 1,
        "datasets": kept + [retired],
        "all_boards": [retired, kept[1]],
        "rules": {retired: {"source": "ths"}},
    }
    with cfg.db() as db:
        db.execute(
            "UPDATE schedule_task SET schedule_config=%s WHERE code='boards'",
            (Jsonb({"collection": old}),),
        )
        for ds in (retired, kept[1]):
            db.execute(
                """INSERT INTO job(kind,request_key,payload,state)
                    VALUES ('collection',%s,%s,'queued')""",
                (ds, Jsonb({"selection": {"datasets": [ds]}})),
            )
    command.upgrade(Config("alembic.ini"), "head")
    with cfg.db() as db:
        result = db.execute(
            "SELECT schedule_config FROM schedule_task WHERE code='boards'"
        ).fetchone()["schedule_config"]["collection"]
        assert result["datasets"] == kept
        assert result["all_boards"] == [kept[1]]
        assert result["rules"] == {}
        assert {
            r["request_key"]: r["state"]
            for r in db.execute("SELECT request_key,state FROM job")
        } == {retired: "cancelled", kept[1]: "queued"}
