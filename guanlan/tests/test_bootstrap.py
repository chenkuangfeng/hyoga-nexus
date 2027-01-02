"""系统基础记录只在隔离 schema 验证，包含数据库真实事务和并发连接。"""

import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from guanlan import __main__, api
from guanlan.bootstrap import BootstrapError, bootstrap
from guanlan.collection.catalog import GROUPS
from guanlan.collection.plans import NAMES


def snapshot(db):
    """排除迁移时间戳，保留所有授权、启用位和下次运行时间。"""
    return db.execute("""
        SELECT 'task' AS kind, to_jsonb(t)-'updated_at' AS data FROM schedule_task t
        UNION ALL SELECT 'clock',to_jsonb(p) FROM collection_plan p WHERE code<>'quality'
        UNION ALL SELECT 'source',to_jsonb(s) FROM collection_sources s
        UNION ALL SELECT 'window',to_jsonb(w) FROM collection_settings w
        UNION ALL SELECT 'selection',to_jsonb(s) FROM selection_settings s
        ORDER BY 1,2""").fetchall()


def test_bootstrap_defaults(cfg):
    """新库和全部默认记录删除后恢复出的配置必须等价。"""
    with cfg.db() as db:
        original = snapshot(db)
        assert {
            r["code"] for r in db.execute("SELECT code FROM collection_plan")
        } == set(NAMES)
        assert {r["code"] for r in db.execute("SELECT code FROM schedule_task")} == set(
            GROUPS
        )
        db.execute("""DELETE FROM schedule_task; DELETE FROM collection_plan;
            DELETE FROM collection_settings; DELETE FROM selection_settings;
            DELETE FROM collection_sources""")
    pending = bootstrap(cfg, check=True)
    assert len(pending.items) == len(NAMES) + len(GROUPS) + 4
    with cfg.db() as db:
        assert not snapshot(db)
    assert bootstrap(cfg).items == pending.items
    assert not bootstrap(cfg).items
    with cfg.db() as db:
        assert snapshot(db) == original
        row = db.execute(
            "SELECT * FROM collection_plan WHERE code='quality'"
        ).fetchone()
        assert row["config"] == {"time": "02:00"}
        assert not row["enabled"] and not row["managed"] and row["next_run_at"] is None
        assert not db.execute("SELECT id FROM job").fetchone()
        assert not db.execute("SELECT id FROM quality_run").fetchone()


def test_bootstrap_concurrent(cfg):
    """两个实例补同一批记录，保留用户和额外计划。"""
    with cfg.db() as db:
        db.execute("""UPDATE collection_plan SET config='{"time":"09:01"}',enabled=true,
                managed=true,revision=11,next_run_at=now() WHERE code='base';
            UPDATE collection_sources SET options='{"disabled":["eastmoney"]}';
            UPDATE schedule_task SET schedule_config=schedule_config||'{"collection":{"source":"csv","datasets":["日线"]}}'
                WHERE code='prices';
            INSERT INTO collection_plan(code,schedule_type,config) VALUES ('custom','daily','{"time":"12:00"}')""")
        original = snapshot(db)
        db.execute("DELETE FROM collection_plan WHERE code='close'")
    barrier = Barrier(2)

    def run(_):
        barrier.wait(timeout=10)
        return bootstrap(cfg).items

    with ThreadPoolExecutor(max_workers=2) as pool:
        batches = list(pool.map(run, range(2)))
    assert sorted(map(len, batches)) == [0, 2]
    with cfg.db() as db:
        assert snapshot(db) == original


def test_bootstrap_failure(cfg):
    """在后续插入制造真实约束错误，不得提交前面补回的时钟。"""
    with cfg.db() as db:
        db.execute("""DELETE FROM collection_plan; DELETE FROM collection_settings;
            ALTER TABLE collection_settings ADD CHECK(pick_days>5)""")
    with pytest.raises(BootstrapError, match="23514"):
        bootstrap(cfg)
    with cfg.db() as db:
        assert not db.execute("SELECT code FROM collection_plan").fetchone()
        db.execute("ALTER TABLE collection_plan RENAME COLUMN revisions TO missing")
    with pytest.raises(BootstrapError, match="42703"):
        bootstrap(cfg, check=True)
    with cfg.db() as db:
        db.execute("UPDATE alembic_version SET version_num='000'")
    with (
        pytest.raises(BootstrapError, match="版本 000"),
        TestClient(api.create_app(cfg, embedded=True)),
    ):
        pytest.fail("版本不匹配时不应启动后台服务")


def test_bootstrap_cli(cfg, monkeypatch, capsys):
    """CLI 返回码与修复后的只读检查一致。"""
    monkeypatch.setattr(sys, "argv", ["guanlan", "bootstrap", "--check"])
    with pytest.raises(SystemExit) as error:
        __main__.main()
    assert error.value.code == 1
    assert "collection_plan.quality" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["guanlan", "bootstrap"])
    __main__.main()
    assert "补齐 1 项" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["guanlan", "bootstrap", "--check"])
    __main__.main()
    assert "缺失 0 项" in capsys.readouterr().out
    with cfg.db() as db:
        db.execute("UPDATE collection_plan SET config='{}' WHERE code='base'")
    with pytest.raises(SystemExit) as error:
        __main__.main()
    assert error.value.code == 2
    assert "collection_plan.base" in capsys.readouterr().err


def test_bootstrap_startup(cfg):
    """模拟误删计划后重启，首次登录能读取六个统一计划和独立质量时钟。"""
    with cfg.db() as db:
        db.execute("DELETE FROM collection_plan")
    with TestClient(
        api.create_app(cfg), base_url="http://testserver/api/v1/"
    ) as client:
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        rows = client.get("plans").json()
        assert {p["code"] for p in rows} == set(NAMES)
        assert all(not p["enabled"] and not p["active"] for p in rows)
        assert not client.get("monitor/schedule").json()["enabled"]


@pytest.mark.parametrize("role", ["worker", "scheduler"])
def test_split_entry_before_threads(cfg, monkeypatch, role):
    """独立进程遇到不可修复的配置时不创建任何后台线程。"""
    with cfg.db() as db:
        db.execute("ALTER TABLE collection_plan DROP CONSTRAINT collection_plan_pkey")
    monkeypatch.setattr(sys, "argv", ["guanlan", role])
    monkeypatch.setattr(
        "threading.Thread.start", lambda self: pytest.fail("异常库启动了线程")
    )
    with pytest.raises(BootstrapError, match="缺少必要主键"):
        __main__.main()
