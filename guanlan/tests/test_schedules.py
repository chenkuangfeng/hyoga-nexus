"""统一计划任务频率解析（每日定时/固定间隔/5位Cron）与接口调度测试。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from guanlan import jobs, schedules
from guanlan.api import create_app

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_daily_schedule_validation_and_next_runs():
    cfg = schedules.validate_schedule("daily", {"time": "18:05", "weekdays_only": True})
    assert cfg == {"time": "18:05", "weekdays_only": True}
    assert schedules.describe_schedule("daily", cfg) == "工作日 18:05"

    # 2026-12-25 为周五 18:10（北京时间），下一次工作日触发应跳过周六、周日落到周一 2026-12-28 18:05
    friday_evening = datetime(2026, 12, 25, 18, 10, tzinfo=SHANGHAI)
    runs = schedules.next_runs("daily", cfg, after=friday_evening, count=2)
    local_runs = [dt.astimezone(SHANGHAI) for dt in runs]
    assert local_runs == [
        datetime(2026, 12, 28, 18, 5, tzinfo=SHANGHAI),
        datetime(2026, 12, 29, 18, 5, tzinfo=SHANGHAI),
    ]

    for bad in [
        {"time": "24:00"},
        {"time": "18:60"},
        {"time": "9:00"},
        {"time": "18:00", "weekdays_only": "yes"},
    ]:
        with pytest.raises(schedules.ScheduleError, match="invalid_schedule"):
            schedules.validate_schedule("daily", bad)


def test_interval_schedule_validation_and_next_runs():
    cfg = schedules.validate_schedule("interval", {"every": 30, "unit": "minutes"})
    assert schedules.describe_schedule("interval", cfg) == "每 30 分钟"

    base = datetime(2026, 12, 26, 10, 15, 22, tzinfo=UTC)
    runs = schedules.next_runs("interval", cfg, after=base, count=3)
    assert runs == [
        datetime(2026, 12, 26, 10, 45, tzinfo=UTC),
        datetime(2026, 12, 26, 11, 15, tzinfo=UTC),
        datetime(2026, 12, 26, 11, 45, tzinfo=UTC),
    ]

    hours_cfg = schedules.validate_schedule("interval", {"every": 4, "unit": "hours"})
    assert schedules.describe_schedule("interval", hours_cfg) == "每 4 小时"

    for bad in [
        {"every": 5, "unit": "minutes"},  # 低于 15 分钟安全下限
        {"every": 0, "unit": "hours"},
        {"every": 200, "unit": "hours"},
        {"every": True, "unit": "hours"},
        {"every": 30, "unit": "seconds"},
    ]:
        with pytest.raises(schedules.ScheduleError, match="invalid_schedule"):
            schedules.validate_schedule("interval", bad)


def test_cron_schedule_validation_and_next_runs():
    cfg = schedules.validate_schedule("cron", {"expression": "15 18 * * 1-5"})
    assert cfg == {"expression": "15 18 * * 1-5"}
    assert schedules.describe_schedule("cron", cfg) == "Cron · 15 18 * * 1-5"

    # 周五 18:15 整触发后，下一次应为下周一 18:15
    friday_exact = datetime(2026, 12, 25, 18, 15, tzinfo=SHANGHAI)
    runs = schedules.next_runs("cron", cfg, after=friday_exact, count=2)
    assert [dt.astimezone(SHANGHAI) for dt in runs] == [
        datetime(2026, 12, 28, 18, 15, tzinfo=SHANGHAI),
        datetime(2026, 12, 29, 18, 15, tzinfo=SHANGHAI),
    ]

    # 周日支持 0 和 7 等价写法
    sun_cfg = schedules.validate_schedule("cron", {"expression": "0 9 * * 7"})
    sat = datetime(2026, 12, 26, 12, 0, tzinfo=SHANGHAI)
    sun_run = schedules.next_runs("cron", sun_cfg, after=sat, count=1)[0]
    assert sun_run.astimezone(SHANGHAI) == datetime(2026, 12, 27, 9, 0, tzinfo=SHANGHAI)

    # 步进语法 */30 与列表 9,15
    step_cfg = schedules.validate_schedule("cron", {"expression": "*/30 9,15 * * *"})
    morning = datetime(2026, 12, 26, 9, 0, tzinfo=SHANGHAI)
    step_runs = [
        dt.astimezone(SHANGHAI)
        for dt in schedules.next_runs("cron", step_cfg, after=morning, count=3)
    ]
    assert step_runs == [
        datetime(2026, 12, 26, 9, 30, tzinfo=SHANGHAI),
        datetime(2026, 12, 26, 15, 0, tzinfo=SHANGHAI),
        datetime(2026, 12, 26, 15, 30, tzinfo=SHANGHAI),
    ]

    for bad_expr in [
        "0 18 * *",  # 仅 4 段
        "0 0 18 * * *",  # 6 段
        "60 18 * * *",  # 分钟越界
        "0 24 * * *",  # 小时越界
        "0 0 31 2 *",  # 2 月 31 日永不触发
        "0 */0 * * *",  # 步长为 0
    ]:
        with pytest.raises(schedules.ScheduleError, match="invalid_schedule"):
            schedules.validate_schedule("cron", {"expression": bad_expr})


def test_schedules_api_lifecycle(cfg):
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("schedules").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success

        items = c.get("schedules").json()
        assert [i["code"] for i in items[:2]] == ["plan_preview", "daily_sync"]
        assert items[0]["enabled"] is True
        assert items[1]["enabled"] is False
        assert len(items)==8 and all(not t["enabled"] for t in items[2:])

        # 频率预览校验（Cron 与非法值）
        preview = c.post(
            "schedules/preview",
            json={
                "schedule_type": "cron",
                "schedule_config": {"expression": "0 18 * * 1-5"},
            },
        )
        assert preview.is_success
        assert len(preview.json()["next_runs"]) == 3
        assert (
            c.post(
                "schedules/preview",
                json={
                    "schedule_type": "interval",
                    "schedule_config": {"every": 1, "unit": "minutes"},
                },
            ).status_code
            == 422
        )

        # 修改 daily_sync 为固定间隔并启用，验证与 /market automatic 同步
        updated = c.patch(
            "schedules/daily_sync",
            json={
                "enabled": True,
                "schedule_type": "interval",
                "schedule_config": {"every": 2, "unit": "hours"},
            },
        )
        assert updated.is_success
        assert updated.json()["enabled"] is True
        assert updated.json()["schedule_summary"] == "每 2 小时"
        assert c.get("market").json()["automatic"] is True

        # 空清单时立即执行返回 409
        assert (
            c.post(
                "schedules/plan_preview/run",
                headers={"Idempotency-Key": "empty-run"},
            ).status_code
            == 409
        )

        # 添加清单后立即执行并停止在途任务
        c.post(
            "pools",
            json={"name": "观察", "mode": "light", "symbols": ["SH.600519"]},
        )
        run_resp = c.post(
            "schedules/plan_preview/run",
            headers={"Idempotency-Key": "run-1"},
        )
        assert run_resp.status_code == 202
        job_id = run_resp.json()["id"]

        stop_resp = c.post("schedules/plan_preview/stop")
        assert stop_resp.is_success
        assert stop_resp.json()["cancelled"] == [job_id]
        assert c.post("schedules/plan_preview/stop").status_code == 409

        # 再次立即执行并运行完成，按计划编码查询历史日志
        run2 = c.post(
            "schedules/plan_preview/run",
            headers={"Idempotency-Key": "run-2"},
        )
        assert run2.status_code == 202
        assert jobs.run_one(cfg)
        logs = c.get("schedules/plan_preview/logs").json()
        assert len(logs) == 2
        assert logs[0]["state"] == "succeeded"
        assert logs[0]["trigger_type"] == "manual"
        assert logs[1]["state"] == "cancelled"
        assert c.get("schedules/daily_sync/logs").json() == []


def test_independent_scope(cfg):
    """分别配置两个任务，无清单也能预览和排队，全程不启动联网 worker。"""
    from guanlan import sync

    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        daily = "schedules/daily_sync"
        for symbols, years in [(["600519"], 3), (["HK.00700"], 0), ([], 11)]:
            assert (
                c.patch(
                    daily, json={"scope": {"symbols": symbols, "years": years}}
                ).status_code
                == 422
            )
        scope = {"symbols": ["HK.00700"], "years": 5}
        assert c.patch(daily, json={"scope": scope}).json()["scope"] == scope
        assert (
            c.patch(daily, json={"schedule_config": {"time": "19:00"}}).json()["scope"]
            == scope
        )
        assert [x["symbol"] for x in c.get("market").json()["rows"]] == scope["symbols"]
        plan = {"symbols": ["SH.600519"] * 2, "years": 2}
        assert c.patch("schedules/plan_preview", json={"scope": plan}).is_success
        assert not c.get("workspace").json()["jobs"]
        with cfg.db() as db:
            jobs.schedule(db, datetime(2090, 1, 1, tzinfo=UTC))
            assert db.execute("SELECT count(*) n FROM job").fetchone()["n"] == 1
        assert jobs.run_one(cfg)
        assert c.get("workspace").json()["jobs"][0]["result"] == [
            {"symbol": "SH.600519", "mode": "custom", "years": 2}
        ]
        assert (
            c.post(daily + "/run", headers={"Idempotency-Key": "scoped"}).status_code
            == 202
        )
        with cfg.db() as db:
            assert sync.eligible(db, "HK.00700", 5)
            assert not sync.eligible(db, "HK.00700", 6)
            assert not sync.eligible(db, "SH.600519", 1)
            assert db.execute("SELECT payload FROM job WHERE kind='daily'").fetchone()[
                "payload"
            ] == [{"symbol": "HK.00700", "mode": "custom", "years": 5}]
        assert c.post(
            "pools", json={"name": "旧", "mode": "deep", "symbols": ["HK.00700"]}
        ).is_success
        assert c.patch(daily, json={"scope": {"symbols": [], "years": 1}}).is_success
        assert not c.get("market").json()["rows"]
        assert c.get("market/HK.00700").status_code == 404
        with cfg.db() as db:
            assert not sync.eligible(db, "HK.00700", 5)
