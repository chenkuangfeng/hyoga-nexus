"""我的自选、自定义分组、自选驱动采集解析与个股综合总览测试。"""

from datetime import UTC, date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from guanlan import jobs
from guanlan.api import create_app
from guanlan.collection import feeds
from guanlan.collection.catalog import (
    FEEDS,
    GROUPS,
    OWNER,
    OWNERS,
    Selection,
    markets,
    resolve_targets,
    supported,
)
from guanlan.collection.engine import normalize
from guanlan.collection.tables import (
    DATASET_TABLES,
    create_table_ddl,
    incremental_ranges,
)
from guanlan.market import routing
from guanlan.market.contracts import RawDaily
from guanlan.market.providers import tencent
from guanlan.watchlist import WatchlistAddRequest, WatchlistGroupRequest
from pydantic import ValidationError


def test_selection_without_markets_and_symbols():
    """新版计划配置无需手工填写市场和股票范围，且支持自动推导目标。"""
    plan = Selection(source="auto", datasets=["日线", "指数"], years=3)
    assert plan.markets == [] and plan.symbols == []

    # 实时类数据独立在 realtime 组，不与低频盘后组混在一起
    assert "realtime" in GROUPS
    assert OWNER["行情快照"] == "realtime"
    assert OWNER["热榜"] == "realtime"
    assert OWNER["市场汇总"] == "realtime"
    assert OWNERS["汇率"] == {"macro"}
    assert OWNER["日线"] == "prices"
    # 「分钟」允许同时在「实时与盘中」和「日线与分钟」两边配置，由用户自主决定
    assert OWNERS["分钟"] == {"realtime", "prices"}

    # 103 张独立表映射完整且每张表可生成合法 DDL
    assert len(DATASET_TABLES) == 103 and len(set(DATASET_TABLES.values())) == 103
    for ds in DATASET_TABLES:
        if ds != "日线":
            ddl = create_table_ddl(ds)
            assert f'CREATE TABLE IF NOT EXISTS "{DATASET_TABLES[ds]}"' in ddl
            assert "UNIQUE (market, identity_key)" in ddl

    # 联网来源下「暂不支持联网」的数据集应被拒绝
    with pytest.raises(ValidationError):
        Selection(source="auto", datasets=["盘口档位"], years=3)

    # 扩展联网数据集（如股本、席位、研报预测、汇率等）均可直接免市场配置
    assert Selection(source="auto", datasets=["股本", "同花顺板块目录"], years=3).markets == []
    assert Selection(source="auto", datasets=["席位", "两融"], years=1).markets == []
    assert Selection(source="auto", datasets=["汇率", "热榜"], years=1).markets == []
    assert Selection(source="auto", datasets=["宏观发布"], years=3).markets == []
    online_count = sum(1 for ds in OWNER if markets("auto", ds))
    offline_only = sorted(ds for ds in OWNER if not markets("auto", ds))
    assert online_count == 93
    assert offline_only == [
        "交易时段状态",
        "交易规则",
        "交易费用",
        "代码沿革",
        "成分变更",
        "指数估值",
        "沽空",
        "盘口档位",
        "逐笔成交",
        "集合竞价",
    ]
    assert set(FEEDS) <= set(feeds.ADAPTERS)

    # 个股数据集自动按「我的自选」推导市场与标的，公共数据集自动按支持市场推导
    assert supported(plan.model_dump())
    targets = resolve_targets(
        plan.model_dump(), ["SH.600519", "HK.00700", "SZ.300750"]
    )
    assert targets == [
        ("日线", "HK", ["HK.00700"]),
        ("日线", "SH", ["SH.600519"]),
        ("日线", "SZ", ["SZ.300750"]),
        ("指数", "HK", []),
        ("指数", "SH", []),
        ("指数", "SZ", []),
    ]

    # 行情快照跨日使用同一业务键，汇率仍按日折叠
    k1 = normalize(
        "行情快照",
        "SH",
        {"security_id": "SH.600519", "quote_at": "2026-12-25T10:00:00+08:00", "last": "1500"},
    )[0]
    k2 = normalize(
        "行情快照",
        "SH",
        {"security_id": "SH.600519", "quote_at": "2026-12-26T14:55:00+08:00", "last": "1520"},
    )[0]
    assert k1 == k2

    fx1 = normalize(
        "汇率",
        "SH",
        {"base": "USD", "quote": "CNY", "fix_at": "2026-12-25T09:30:00+08:00", "rate": "7.18"},
    )[0]
    fx2 = normalize(
        "汇率",
        "SH",
        {"base": "USD", "quote": "CNY", "fix_at": "2026-12-25T16:30:00+08:00", "rate": "7.19"},
    )[0]
    assert fx1 == fx2

    # 增量水位窗口策略验证
    assert incremental_ranges(
        "行情快照", date(2024, 1, 1), date(2026, 12, 25), date(2025, 1, 1), date(2026, 12, 24)
    ) == [(date(2026, 12, 25), date(2026, 12, 25))]
    assert incremental_ranges(
        "龙虎榜", date(2025, 1, 1), date(2026, 12, 25), date(2025, 1, 1), date(2026, 12, 20)
    ) == [(date(2026, 12, 21), date(2026, 12, 25))]
    assert incremental_ranges(
        "龙虎榜", date(2024, 1, 1), date(2026, 12, 25), date(2025, 1, 1), date(2026, 12, 20)
    ) == [
        (date(2024, 1, 1), date(2024, 12, 31)),
        (date(2026, 12, 21), date(2026, 12, 25)),
    ]
    assert (
        incremental_ranges(
            "日历", date(2025, 1, 1), date(2026, 12, 25), date(2024, 1, 1), date(2026, 12, 31)
        )
        == []
    )

    # 资金分档按内地自选匹配，公共龙虎榜覆盖沪深京
    flow_plan = Selection(source="eastmoney", datasets=["资金分档", "龙虎榜"], years=1)
    flow_targets = resolve_targets(
        flow_plan.model_dump(), ["SH.600519", "HK.00700"]
    )
    assert flow_targets == [
        ("资金分档", "SH", ["SH.600519"]),
        ("龙虎榜", "SH", []),
        ("龙虎榜", "SZ", []),
        ("龙虎榜", "BJ", []),
    ]

    assert supported(Selection(source="tencent", datasets=["日线"], years=3).model_dump())
    assert supported(flow_plan.model_dump())
    assert not supported(dict(flow_plan.model_dump(), markets=["HK"]))


def test_extended_online_feeds_normalize():
    """离线校验新增公开联网适配器的字段契约与 normalize 合法性。"""
    day = date(2026, 12, 25)

    def ok(payload):
        return httpx.Response(200, json=payload)

    # 龙虎榜席位
    seats = list(
        feeds.eastmoney(
            lambda url, **k: ok(
                {
                    "result": {
                        "pages": 1,
                        "data": [
                            {
                                "SECUCODE": "600519.SH",
                                "SECURITY_CODE": "600519",
                                "TRADE_DATE": "2026-12-25 00:00:00",
                                "EXPLANATION": "涨幅偏离值达7%",
                                "OPERATEDEPT_CODE": "1001",
                                "OPERATEDEPT_NAME": "机构专用",
                                "BUY": 12000000,
                                "SELL": 1000000,
                                "NET": 11000000,
                                "TOTAL_BUYRIO": 5.2,
                            }
                        ],
                    }
                }
            ),
            "席位",
            "SH",
            [],
            day,
            day,
            {},
        )
    )
    assert len(seats) == 2 and {s["side"] for s in seats} == {"buy", "sell"}
    assert normalize("席位", "SH", dict(seats[0]))[1] == "2026-12-25"

    # 热榜 & 市场汇总 & 指数
    hot = list(
        feeds.eastmoney(
            lambda url, **k: ok({"data": [{"sc": "SH600519", "rk": 1, "rc": 3}]}),
            "热榜",
            "SH",
            [],
            day,
            day,
            {},
        )
    )
    assert normalize("热榜", "SH", dict(hot[0]))[2] == "SH.600519"

    summary = list(
        feeds.eastmoney(
            lambda url, **k: ok(
                {"data": {"total": 2, "diff": [{"f12": "600001", "f124": int(datetime(2026, 12, 25, tzinfo=UTC).timestamp()), "f2": 10, "f3": 2.5, "f6": 1000},
                {"f12": "600002", "f124": int(datetime(2026, 12, 25, tzinfo=UTC).timestamp()), "f2": 8, "f3": -1.2, "f6": 500}]}}
            ),
            "市场汇总",
            "SH",
            [],
            day,
            day,
            {},
        )
    )
    assert summary[0]["up"] == 1 and summary[0]["down"] == 1
    assert normalize("市场汇总", "SH", dict(summary[0]))[1] == "2026-12-25"

    idx = list(
        feeds.eastmoney(
            lambda url, **k: ok(
                {"data": {"code": k["params"]["secid"].split(".")[1], "market": 1, "klines": ["2026-12-25,3300,3320,3330,3290,1000,20000"]}}
            ),
            "指数",
            "SH",
            [],
            day,
            day,
            {},
        )
    )
    assert normalize("指数", "SH", dict(idx[0]))[1] == "2026-12-25"

    # 股本 / 指标 / 研报预测 / 宏观发布 / 外汇交易中心汇率
    eq = list(
        feeds.eastmoney(
            lambda url, **k: ok(
                {"result": {"pages": 1, "data": [{"END_DATE": "2026-12-25", "TOTAL_SHARES": 1256197800}]}}
            ),
            "股本",
            "SH",
            ["SH.600519"],
            day,
            day,
            {},
        )
    )
    assert normalize("股本", "SH", dict(eq[0]))[1] == "2026-12-25"

    ind = list(
        feeds.eastmoney(
            lambda url, **k: ok(
                {"result": {"data": [{"REPORT_DATE": "2026-09-30", "ROEJQ": 24.5, "XSMLL": 91.2, "EPSJB": 48.5, "PARENTNETPROFIT": 200, "KCFJCXSYJLR": 180, "KCFJCXSYJLRTZ": -2.5}]}}
            ),
            "指标",
            "SH",
            ["SH.600519"],
            day,
            day,
            {},
        )
    )
    assert ind[0]["parent_profit"] == 200
    assert ind[0]["adjusted_profit"] == 180
    assert ind[0]["adjusted_profit_yoy"] == "-0.025"
    assert normalize("指标", "SH", dict(ind[0]))[1] == "2026-09-30"

    rep = list(
        feeds.eastmoney(
            lambda url, **k: ok(
                {
                    "data": [
                        {
                            "infoCode": "AP20261225001",
                            "publishDate": "2026-12-25",
                            "orgSName": "中信证券",
                            "researcher": "张三",
                            "emRatingName": "买入",
                            "predictThisYear": "2026",
                            "predictThisYearEps": 70.2,
                        }
                    ]
                }
            ),
            "研报预测",
            "SH",
            ["SH.600519"],
            day,
            day,
            {},
        )
    )
    assert normalize("研报预测", "SH", dict(rep[0]))[1] == "2026-12-25"

    fx = list(
        feeds.ADAPTERS["chinamoney"](
            lambda url, **k: ok({"records": [{"ccyPair": "USD/CNY", "midprice": "7.1850"}]}),
            "汇率",
            "SH",
            [],
            day,
            day,
            {},
        )
    )
    assert fx[0]["base"] == "USD" and fx[0]["quote"] == "CNY"
    assert normalize("汇率", "SH", dict(fx[0]))[0]


def test_watchlist_request_validation():
    req = WatchlistAddRequest(symbols=["SH.600519", "HK.00700"], group_ids=[1], note="核心")
    assert req.symbols == ["SH.600519", "HK.00700"]
    with pytest.raises(ValidationError):
        WatchlistAddRequest(symbols=["600519"])
    with pytest.raises(ValidationError):
        WatchlistGroupRequest(name="   ")


def test_watchlist_crud_and_schedule_integration(cfg, monkeypatch):
    """验证自选股增删改、自定义多对多分组、自动驱动计划采集以及个股综合总览接口。"""

    def fake_daily(client, symbol, start, end):
        return RawDaily(
            symbol,
            "腾讯控股" if symbol == "HK.00700" else "贵州茅台",
            "HKD" if symbol == "HK.00700" else "CNY",
            [[end.isoformat(), "100", "105", "108", "99"]],
        )

    monkeypatch.setattr(tencent, "primary", fake_daily)
    monkeypatch.setattr(tencent, "secondary", fake_daily)
    monkeypatch.setattr(routing, "sleep", lambda _: None)

    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("watchlist").status_code == 401
        c.headers.update({"X-Guanlan": "1"})
        assert c.post("login", json={"password": "test-password"}).is_success

        # 新建与重命名自定义分组
        g1 = c.post("watchlist/groups", json={"name": "核心观察"}).json()
        g2 = c.post("watchlist/groups", json={"name": "港股科技"}).json()
        assert c.post("watchlist/groups", json={"name": "核心观察"}).status_code == 409
        renamed = c.patch(f"watchlist/groups/{g2['id']}", json={"name": "港股精选"}).json()
        assert renamed["name"] == "港股精选"

        # 批量添加自选股（多对多分组）
        added = c.post(
            "watchlist/items",
            json={
                "symbols": ["SH.600519", "HK.00700", "SH.600519"],
                "group_ids": [g1["id"]],
                "note": "长期跟踪",
            },
        )
        assert added.status_code == 201 and added.json() == {"added": 2, "total": 2}
        assert c.patch(
            "watchlist/items/HK.00700",
            json={"group_ids": [g1["id"], g2["id"]], "note": "互联网龙头"},
        ).is_success

        wl = c.get("watchlist").json()
        assert len(wl["items"]) == 2
        assert wl["markets"] == ["HK", "SH"]
        hk_item = next(i for i in wl["items"] if i["symbol"] == "HK.00700")
        assert hk_item["group_ids"] == [g1["id"], g2["id"]]

        # 计划任务不填市场和股票范围，自动按「我的自选」同步日线
        assert c.patch(
            "schedules/prices",
            json={
                "collection": {
                    "source": "tencent",
                    "datasets": ["日线"],
                    "years": 1,
                }
            },
        ).is_success
        run_resp = c.post(
            "schedules/prices/run", headers={"Idempotency-Key": "wl-sync-1"}
        )
        assert run_resp.status_code == 202
        assert jobs.run_one(cfg)
        log = c.get("schedules/prices/logs").json()[0]
        assert log["state"] == "succeeded" and len(log["result"]) == 2

        # 行情源名称不能替代证券主表。名录到达后自选和详情自动读取。
        with cfg.db() as db:
            db.execute("""INSERT INTO security_master
                (market,symbol,business_date,provider,identity_key,job_id,name)
                VALUES ('HK','HK.00700',current_date,'csv','hk',%s,'腾讯控股')""", (log["id"],))
        # 个股综合总览聚合已入库日线、自选分组与覆盖统计
        overview = c.get("analysis/stocks/HK.00700").json()
        assert overview["minutes"] == []
        assert "个股新闻" in overview["events"]
        assert overview["item"]["name"] == "腾讯控股"
        assert overview["item"]["in_watchlist"] is True
        assert [g["name"] for g in overview["item"]["groups"]] == ["核心观察", "港股精选"]
        assert overview["daily"]["summary"]["bars_count"] >= 1
        assert any(
            cov["dataset"] == "日线" and cov["count"] >= 1
            for cov in overview["coverage"]
        )
        assert c.get("analysis/stocks/SZ.000001").status_code == 404

        # 删除分组保留股票；移出后仍可查看本地总览
        assert c.delete(f"watchlist/groups/{g2['id']}").is_success
        assert len(c.get("watchlist").json()["items"]) == 2
        assert c.delete("watchlist/items/SH.600519").is_success
        assert len(c.get("watchlist").json()["items"]) == 1
        archived = c.get("watchlist/archived").json()
        assert len(archived) == 1 and archived[0]["groups"] == ["核心观察"]
        assert archived[0]["note"] == "长期跟踪"
        assert archived[0]["latest_day"]
        item = c.get("analysis/stocks/SH.600519").json()["item"]
        assert item["archived_at"] and not item["in_watchlist"]
        assert item["group_ids"] == [g1["id"]]
        assert c.post("watchlist/items/SH.600519/collect").status_code == 404
        assert c.delete("watchlist/items/SH.600519").status_code == 404
        payload = {"symbols": ["SH.600519"]}
        assert c.post("watchlist/items", json=payload).json()["added"] == 1
        assert c.get("watchlist/archived").json() == []
        restored = c.get("analysis/stocks/SH.600519").json()["item"]
        assert restored["in_watchlist"] and not restored["archived_at"]
        assert restored["group_ids"] == [g1["id"]] and restored["note"] == "长期跟踪"
        assert c.delete("watchlist/items/SH.600519").is_success
        assert c.delete(f"watchlist/groups/{g1['id']}").is_success
        assert c.post("watchlist/items", json=payload).is_success
        assert c.get("analysis/stocks/SH.600519").json()["item"]["group_ids"] == []

        # 当前自选、旧归档页面均不允许清除新一代数据。
        path = "watchlist/archived/SH.600519"
        old = {"archived_at": archived[0]["archived_at"]}
        assert c.delete(path, params=old).status_code == 409
        jid = c.post("watchlist/items/SH.600519/collect").json()["job_id"]
        assert c.delete("watchlist/items/SH.600519").is_success
        current = {"archived_at": c.get("watchlist/archived").json()[0]["archived_at"]}
        assert c.delete(path, params=old).status_code == 409
        assert c.delete(path, params=current).json()["detail"] == "archive_busy"
        assert c.get("analysis/stocks/SH.600519").json()["daily"]["summary"]["bars_count"]
        with cfg.db() as db:
            db.execute("UPDATE job SET state='cancelled' WHERE id=%s", (jid,))
        assert c.delete(path, params=current).is_success
        assert c.delete(path, params=current).status_code == 409
        assert c.get("analysis/stocks/SH.600519").status_code == 404
        assert c.get("watchlist/archived").json() == []
        assert c.get("analysis/stocks/HK.00700").json()["daily"]["summary"]["bars_count"]
        with cfg.db() as db:
            for table in ("daily_bar", "collection_cursor", "research_revision"):
                assert not db.facts(
                    table, f"SELECT 1 FROM {table} WHERE symbol='SH.600519'"
                ).fetchone()
            assert not db.execute("SELECT FROM job WHERE id=%s", (jid,)).fetchone()
            assert not db.execute(
                "SELECT FROM job WHERE payload::text LIKE '%SH.600519%' OR result::text LIKE '%SH.600519%'"
            ).fetchone()


def test_missing_quote_refresh(cfg, monkeypatch):
    """仅补取当前自选中的指定股票，快照独立字段在列表中可见。"""
    calls = []

    def fetch(client, method, url, **kwargs):
        calls.append(url)
        parts = [""] * 50
        for key, value in {
            1: "贵州茅台", 2: "600519", 3: "1500", 4: "1490", 5: "1495",
            6: "100", 30: "20261225150000", 33: "1510", 34: "1480", 37: "1500",
            31: "10", 32: "0.67", 38: "2", 39: "18", 43: "3", 46: "1.2",
        }.items():
            parts[key] = value
        return httpx.Response(
            200, request=httpx.Request("GET", url),
            content=('v_sh600519="' + "~".join(parts) + '";').encode("gb18030"),
        )

    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.post("watchlist/items", json={"symbols": ["SH.600519", "HK.00700"]}).is_success
        assert all(i["latest_close"] is None for i in c.get("watchlist").json()["items"])
        with monkeypatch.context() as patch:
            from guanlan.collection.engine import CollectionClient
            patch.setattr(CollectionClient, "request", fetch)
            result = c.post("watchlist/refresh", json={"symbols": ["SH.600519", "SZ.000001"]})
            assert result.status_code == 202 and not calls
            assert jobs.run_one(cfg)
        assert c.get(f"jobs/{result.json()['job_id']}").json()["state"] == "succeeded"
        assert calls == ["https://qt.gtimg.cn/q=sh600519"]
        items = {r["symbol"]: r for r in c.get("watchlist").json()["items"]}
        assert items["SH.600519"]["latest_close"] == 1500
        assert items["SH.600519"]["volume"] == 10000
        assert items["SH.600519"]["amount"] == 15000000
        quote = items["SH.600519"]
        assert quote["pe_ttm"] == 18 and quote["pb"] == 1.2
        assert quote["change_pct"] == 0.67 and quote["change"] == 10
        assert quote["turnover"] == 0.02 and quote["amplitude"] == 0.03
        with cfg.db() as db:
            assert db.execute("SELECT extra FROM quote_snapshot").fetchone()["extra"] == {}
        assert items["HK.00700"]["latest_close"] is None

        # 快照有独立任务外键，清理后同一股票重新加入不得复用旧快照或旧备注。
        assert c.delete("watchlist/items/SH.600519").is_success
        archived = c.get("watchlist/archived").json()[0]
        assert c.delete(
            "watchlist/archived/SH.600519", params={"archived_at": archived["archived_at"]}
        ).is_success
        with cfg.db() as db:
            assert not db.execute("SELECT 1 FROM quote_snapshot").fetchone()
            assert not db.execute("SELECT 1 FROM job WHERE payload ? 'symbols'").fetchone()
        assert c.post("watchlist/items", json={"symbols": ["SH.600519"]}).is_success
        fresh = next(i for i in c.get("watchlist").json()["items"] if i["symbol"] == "SH.600519")
        assert fresh["latest_close"] is None and not fresh["note"] and not fresh["group_ids"]


def test_collect_one_stock(cfg, monkeypatch):
    """单股任务只冻结可联网个股项，移出重加不能继续旧任务。"""
    from guanlan.collection import engine
    from guanlan.collection.catalog import DERIVED, PUBLIC, available_markets

    path = "watchlist/items/SH.600519/collect"
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post(path).status_code == 401
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.post(path).status_code == 404
        assert c.post("watchlist/items", json={"symbols": ["SH.600519", "HK.00700"]}).is_success
        assert c.post(path, json={"groups": []}).status_code == 422
        assert c.post(path, json={"groups": ["unknown"]}).status_code == 422
        for code, names in GROUPS.items():
            if code in ("universe", "quotes"):
                continue
            configured = [ds for ds in names.split() if available_markets("auto", ds)]
            if configured:
                assert c.patch("schedules/" + code, json={"collection": {
                    "source": "auto", "datasets": configured, "years": 1,
                }}).is_success, code
        first = c.post(path)
        assert first.status_code == 202
        jid = first.json()["job_id"]
        assert c.post(path).json() == {"job_id": jid, "reused": True}
        assert c.post(path, json={"groups": ["prices"]}).status_code == 409
        assert c.get(f"jobs/{jid}").json()["stock_symbol"] == "SH.600519"
        with cfg.db() as db:
            task = jobs.claim(db)
            assert task["id"] == jid and task["schedule_code"] is None
            plan = task["payload"]["selection"]
            assert plan["years"] == 1
            assert resolve_targets(plan, ["HK.00700"]) == [
                (ds, "SH", ["SH.600519"]) for ds in OWNER
                if ds not in PUBLIC and "SH" in available_markets("auto", ds)
            ]
            engine.guard(db, task, 12)
        assert c.delete("watchlist/items/SH.600519").is_success
        assert c.post("watchlist/items", json={"symbols": ["SH.600519"]}).is_success
        with cfg.db() as db, pytest.raises(engine.Stopped):
            engine.guard(db, task, 15)

        # 用空响应跑完港股队列，检查工作进程实际传给各来源的范围。
        seen = set()

        def fetch(call, ds, market, symbols, start, end, cache):
            assert market == "HK" and symbols == ["HK.00700"]
            seen.add(ds)
            return []

        def daily(settings, task, client, symbol, result, check, authorize):
            assert symbol == "HK.00700"
            seen.add("日线")

        for provider in feeds.ADAPTERS:
            monkeypatch.setitem(feeds.ADAPTERS, provider, fetch)
        monkeypatch.setattr(engine.sync, "collect", daily)
        hk = c.post("watchlist/items/HK.00700/collect").json()
        # 手动领取的旧任务尚未发布终态，重叠数据集必须等它释放后才能采集。
        with cfg.db() as db:
            assert jobs.claim(db) is None
            assert jobs.publish(db, task, 100, error="scope_changed")
        assert jobs.run_one(cfg)
        assert seen == {
            ds for ds in OWNER if ds not in PUBLIC | DERIVED and "HK" in available_markets("auto", ds)
        }
        assert c.get(f"jobs/{hk['job_id']}").json()["progress"] == 100


@pytest.mark.parametrize("installed", [False, True])
def test_deployed_collection_catalog(monkeypatch, installed):
    """验证页面实际收到的分组、来源和可执行范围，并区分可选 SDK 与内置适配器。"""
    from guanlan.collection import catalog, query

    monkeypatch.setattr(catalog, "HAS_BAOSTOCK", installed)
    result = query.catalog()
    expected = {ds for ds in OWNER if markets("auto", ds)}
    if not installed:
        expected.remove("历史成分")
    assert result["options"]["日历"]["exchange_calendars"] == ["SH", "HK"]
    assert set(result["tables"]) == set(OWNER)
    assert len(result["groups"]) == 13
    for group, datasets in result["groups"].items():
        assert result["online_groups"][group] == [ds for ds in datasets if ds in expected]
    for ds, options in result["options"].items():
        assert ("auto" in options) == (ds in expected)
        capability = "日线" if ds in catalog.DERIVED else ds
        assert ("baostock" in options) == (installed and capability in FEEDS["baostock"])
        assert supported({"source": "auto", "datasets": [ds]}) == (ds in expected)


@pytest.mark.parametrize("selected", [["realtime"], ["prices"], ["realtime", "prices"]])
def test_sync_selected_group(cfg, selected):
    """仅所选分组的本市场个股数据进入队列。"""
    from guanlan.collection import engine

    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        assert c.post("watchlist/items", json={"symbols": ["SH.600519"]}).is_success
        path = "watchlist/items/SH.600519/collect"
        request = {"groups": selected}
        for code, datasets in (("prices", ["日线", "分钟"]), ("realtime", ["分钟", "行情快照"])):
            assert c.patch("schedules/" + code, json={"collection": {
                "source": "auto", "datasets": datasets, "years": 1,
            }}).is_success
        assert c.post(path, json=request).status_code == 202
        assert c.post(path, json=request).json()["reused"]
        assert c.post(path, json={**request, "force": True}).status_code == 409
        with cfg.db() as db:
            task = jobs.claim(db)
            datasets = task["payload"]["selection"]["datasets"]
            assert datasets.count("分钟") == 1
            assert ("日线" in datasets) == ("prices" in selected)
            assert ("行情快照" in datasets) == ("realtime" in selected)
            assert len(datasets) == len(selected) + 1
        for code in selected:
            assert c.patch("schedules/" + code, json={"collection": {
                "source": "auto", "datasets": ["日线" if code == "prices" else "行情快照"], "years": 1,
            }}).is_success
        with cfg.db() as db, pytest.raises(engine.Stopped):
            engine.guard(db, task, 10)


def test_stock_heat_latest_membership_and_ranks(cfg):
    """分市场读取最新榜，不把旧成分、旧名次或缺榜当作当前名次。"""
    from guanlan.watchlist import _stock_heat

    with cfg.db() as db:
        assert _stock_heat(db, "SZ.000001")["popularity"] is None
        db.execute("""
            INSERT INTO job(kind,request_key,payload,state)
            VALUES ('collection','heat','{}','succeeded');
            INSERT INTO public_ths_concept_members
                (market,business_date,provider,identity_key,job_id,subject,stock_code,board_code) VALUES
                ('SH','2026-01-01','ths','a',1,'旧概念','000001','1'),
                ('SH','2026-01-02','ths','b',1,'旧概念','000002','1'),
                ('SH','2026-01-01','ths','c',1,'银行科技','000001','2'),
                ('SH','2026-01-02','ths','d',1,'数字金融','000001','3'),
                ('SH','2026-01-02','ths','e',1,'无排名','000001','4');
            INSERT INTO public_ths_concept_daily
                (market,business_date,provider,identity_key,job_id,board_code,subject,closing) VALUES
                ('SH','2026-01-01','ths','a',1,'4','无排名',1),
                ('SH','2026-01-02','ths','b',1,'3','数字金融',2),
                ('SH','2026-01-02','ths','c',1,'2','银行科技',8),
                ('SH','2026-01-02','ths','d',1,'5','无排名',9);
            INSERT INTO hot_rank
                (market,business_date,provider,identity_key,job_id,list_id,snapshot_at,object_id,rank) VALUES
                ('SZ','2026-01-01','csv','a',1,'eastmoney_hot_SZ','2026-01-01 12:00+08','SZ.000001',9),
                ('SZ','2026-01-01','csv','b',1,'eastmoney_hot_SZ','2026-01-01 13:00+08','SZ.000002',1);
            INSERT INTO public_stock_hk_hot_rank_em
                (market,business_date,provider,identity_key,job_id,record_id,rank)
                VALUES ('HK','2026-01-01','csv','a',1,'00001',5)
        """)
        result = _stock_heat(db, "SZ.000001")
        assert result["popularity"]["rank"] is None
        assert _stock_heat(db, "SZ.000002")["popularity"]["rank"] == 1
        assert {c["name"]:c["closing"] for c in result["concepts"]} == {
            "数字金融":2,"银行科技":8,"无排名":None
        }
        hk = _stock_heat(db, "HK.00001")
        assert hk["popularity"]["rank"] == 5
        assert hk["concepts"] == []


def test_stock_capital_window(cfg):
    """按完整业务日而非行数取数，历史截止日和可见证券范围均生效。"""
    from guanlan.collection.engine import store

    with cfg.db() as db:
        db.execute("INSERT INTO watchlist_item(symbol,market) VALUES('SH.600001','SH')")
        task = db.execute(
            """INSERT INTO job(kind,request_key,payload,state)
               VALUES ('collection','capital-test','{}','succeeded') RETURNING id"""
        ).fetchone()
        store(db, task, "资金分档", "SH", "csv", [
            {"s": "SH.600001", "k": f"{day}-{bucket}", "d": date(2026, 1, day).isoformat(),
             "b": {"bucket": bucket, "net": day}}
            for day in range(1, 13) for bucket in ("主力", "大单", "中单")
        ])
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        path = "analysis/stocks/SH.600001/capital"
        args = {"dataset": "资金分档", "days": 10, "until": "2026-01-11"}
        assert c.get(path, params=args).status_code == 401
        c.headers.update({"X-Guanlan": "1"})
        assert c.post("login", json={"password": "test-password"}).is_success
        rows = c.get(path, params=args).json()
        assert len(rows) == 30
        assert rows[0]["business_date"] == "2026-01-11"
        assert rows[-1]["business_date"] == "2026-01-02"
        assert len(c.get(path, params={"dataset": "资金分档"}).json()) == 15
        assert c.get(path, params={**args, "days": 61}).status_code == 422
        assert c.get(path, params={"dataset": "日线"}).status_code == 422
        assert c.get(path.replace("600001", "600002"), params=args).status_code == 404
