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


def test_schedules_api_lifecycle(cfg, tmp_path):
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        assert c.get("schedules").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success

        items = c.get("schedules").json()
        assert len(items) == 13 and all(
            not t["enabled"] and t["kind"] == "collection" for t in items
        )
        assert (
            c.patch("schedules/daily_sync", json={"enabled": True}).status_code == 404
        )
        assert (
            c.post(
                "schedules/plan_preview/run", headers={"Idempotency-Key": "retired"}
            ).status_code
            == 404
        )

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

        updated = c.patch(
            "schedules/prices",
            json={
                "enabled": True,
                "collection": {
                    "source": "tencent",
                    "markets": ["HK"],
                    "symbols": ["HK.00700"],
                    "years": 3,
                    "datasets": ["日线"],
                },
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
                "schedules/reference/run",
                headers={"Idempotency-Key": "empty-run"},
            ).status_code
            == 409
        )

        cfg.inbox = str(tmp_path)
        (tmp_path / "日历-SH.csv").write_text(
            f"exchange,calendar_date,is_open\nSH,{datetime.now(SHANGHAI).date()},1\n"
        )
        assert c.patch(
            "schedules/reference",
            json={
                "collection": {
                    "source": "csv",
                    "markets": ["SH"],
                    "symbols": [],
                    "years": 1,
                    "datasets": ["日历"],
                }
            },
        ).is_success
        run_resp = c.post(
            "schedules/reference/run",
            headers={"Idempotency-Key": "run-1"},
        )
        assert run_resp.status_code == 202
        job_id = run_resp.json()["id"]

        stop_resp = c.post("schedules/reference/stop")
        assert stop_resp.is_success
        assert stop_resp.json()["cancelled"] == [job_id]
        assert c.post("schedules/reference/stop").status_code == 409

        # 再次立即执行并运行完成，按计划编码查询历史日志
        run2 = c.post(
            "schedules/reference/run",
            headers={"Idempotency-Key": "run-2"},
        )
        assert run2.status_code == 202
        assert jobs.run_one(cfg)
        logs = c.get("schedules/reference/logs").json()
        assert len(logs) == 2
        assert logs[0]["state"] == "succeeded"
        assert logs[0]["trigger_type"] == "manual"
        summary = logs[0]["dataset_progress"]
        assert summary[0]["dataset"] == "日历" and summary[0]["success"] == 1
        assert c.get(f"jobs/{logs[0]['id']}").json()["dataset_progress"] == summary
        assert c.get("workspace").json()["jobs"][0]["dataset_progress"] == summary
        assert logs[1]["state"] == "cancelled"
        assert c.get("schedules/prices/logs").json() == []


def test_independent_scope(cfg):
    """独立配置不派发，移除日线后不再授权图表。"""
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        c.headers["X-Guanlan"] = "1"
        c.post("login", json={"password": "test-password"})
        plan = {
            "source": "tencent",
            "markets": ["HK"],
            "symbols": ["HK.00700"],
            "years": 5,
            "datasets": ["日线"],
        }
        for symbols, years in [(["600519"], 3), (["HK.00700"], 0), ([], 11)]:
            assert (
                c.patch(
                    "schedules/prices",
                    json={"collection": dict(plan, symbols=symbols, years=years)},
                ).status_code
                == 422
            )
        assert c.patch("schedules/prices", json={"collection": plan}).is_success
        assert (
            c.patch(
                "schedules/prices", json={"schedule_config": {"time": "19:00"}}
            ).json()["collection"]
            == plan
        )
        assert c.get("market").json()["rows"][0]["symbol"] == "HK.00700"
        with cfg.db() as db:
            jobs.schedule(db, datetime(2090, 1, 1, tzinfo=UTC))
            assert not jobs.claim(db)
        assert c.patch(
            "schedules/prices", json={"collection": dict(plan, source="eastmoney", datasets=["指数"])}
        ).is_success
        assert c.get("market/HK.00700").status_code == 404
