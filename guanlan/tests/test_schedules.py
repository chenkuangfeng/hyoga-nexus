"""统一计划任务频率解析（每日定时/固定间隔/5位Cron）与接口调度测试。"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from guanlan import schedules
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
        assert c.get("plans").status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success

        items = c.get("plans").json()
        assert len(items) == 6 and not any(t["enabled"] for t in items)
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

        data = {"schedule_type":"interval","config":{"every":2,"unit":"hours"},
                "enabled":True,"revision":0,"datasets":{"日历":{"source":"csv","markets":["SH"],"years":1,"datasets":["日历"]}}}
        assert c.put("plans/base", json=data).is_success
        assert c.put("plans/base", json=data).status_code == 409
        clock = next(p for p in c.get("plans").json() if p["code"] == "base")
        assert clock["next_run_at"] and clock["config"] == data["config"]
        result = c.post("plans/base/run", headers={"Idempotency-Key":"one"}).json()
        assert len(result["ids"]) == 1
        assert c.post("plans/base/stop").json() == result
        assert c.post("plans/base/stop").status_code == 409
        assert c.get("plans/base/logs").json()[0]["state"] == "cancelled"
        assert c.get("plans/close/logs").json() == []


def test_independent_scope(cfg):
    """共享的数据集在不同计划保留独立范围。"""
    from guanlan.collection import plans
    from guanlan.collection.catalog import Selection
    with cfg.db() as db:
        plans.save_datasets(db, "base", {"股本":Selection(source="auto",datasets=["股本"],years=1)})
        batch = {d:Selection(source="auto",datasets=[d],years=3,exchanges=["SH"]) for d in ("日线","股本")}
        plans.save_datasets(db, "close", batch)
        assert len(plans.selected(db,"close")) == 2
        plans.save_datasets(db,"close",{})
        assert not plans.selected(db,"close")
        assert plans.selected(db,"base") == {"base/股本":"股本"}
        with pytest.raises(ValueError):
            plans.save_datasets(db,"close",{"股本":batch["股本"]})


def test_split_upgrade(cfg):
    """存在在途任务时拒绝升级，结束后保留选择、频率、授权与历史日志。"""
    from alembic import command
    from alembic.config import Config
    config = Config("alembic.ini")
    command.downgrade(config, "060")
    with cfg.db() as db:
        db.execute("""UPDATE schedule_task SET schedule_config='{"collection":{"datasets":["日线","分钟"],
            "source":"auto","years":3,"rules":{"分钟":{"years":1}}},"requests_per_minute":42}' WHERE code='prices';
            UPDATE collection_plan SET managed=true,enabled=true,config='{"time":"15:17"}' WHERE code='close';
            INSERT INTO job(kind,schedule_code,request_key,payload,state)
            VALUES('collection','prices','one','{"plan_code":"close","unit_dataset":"日线"}','queued')""")
    with pytest.raises(RuntimeError,match="采集任务"):
        command.upgrade(config,"head")
    with cfg.db() as db:
        db.execute("UPDATE job SET state='cancelled'")
    command.upgrade(config,"head")
    command.upgrade(config,"head")
    with cfg.db() as db:
        items = {r["code"]:r["settings"] for r in db.execute("SELECT * FROM collection_dataset")}
        assert set(items)=={"live/分钟","close/日线"}
        assert items["live/分钟"]["collection"]["rules"] == {"分钟":{"years":1}}
        assert not items["close/日线"]["collection"]["rules"]
        assert items["close/日线"]["requests_per_minute"] == 42
        assert db.execute("SELECT dataset_key FROM job").fetchone()["dataset_key"] == "close/日线"
        assert db.execute("SELECT config FROM collection_plan WHERE code='close' AND enabled").fetchone()["config"]["time"] == "15:17"
