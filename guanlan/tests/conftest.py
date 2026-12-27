"""使用专用 PostgreSQL 空库，所有测试在独立 schema 内迁移。"""

import os
import uuid

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from guanlan.config import Settings
from pwdlib import PasswordHash


@pytest.fixture()
def cfg(monkeypatch, tmp_path):
    monkeypatch.setenv("GUANLAN_WAREHOUSE_DIR", str(tmp_path / "warehouse"))
    url = os.getenv("GUANLAN_TEST_URL")
    if not url:
        pytest.skip("请指定 GUANLAN_TEST_URL 独立测试库")
    monkeypatch.setenv("GUANLAN_DATABASE_URL", url)
    schema = "test_" + uuid.uuid4().hex
    settings = Settings(master_key=Fernet.generate_key().decode(), secure_cookie=False)
    with settings.db() as db:
        db.execute(f"CREATE SCHEMA {schema}")
    try:
        monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")
        command.upgrade(Config("alembic.ini"), "head")
        with settings.db() as db:
            db.execute(
                "INSERT INTO owner_account(password_hash) VALUES(%s)",
                (PasswordHash.recommended().hash("test-password"),),
            )
        command.upgrade(Config("alembic.ini"), "head")
        yield settings
    finally:
        with settings.db() as db:
            db.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture()
def local_plan(cfg, tmp_path):
    """隔离 CSV 任务供调度、租约及幂等测试使用。"""
    from datetime import datetime

    from guanlan import schedules
    from guanlan.collection.catalog import Selection
    from guanlan.market import ZONE

    cfg.inbox = str(tmp_path)
    (tmp_path / "日历-SH.csv").write_text(
        f"exchange,calendar_date,is_open\nSH,{datetime.now(ZONE).date()},1\n"
    )
    plan = Selection(
        source="csv", datasets=["日历"], markets=["SH"], symbols=[], years=1
    )
    with cfg.db() as db:
        schedules.update_task(db, "reference", collection=plan)
    return plan


@pytest.fixture()
def daily_plan(cfg):
    """配置停用的腾讯日线，测试中仅使用替身。"""
    from guanlan import schedules
    from guanlan.collection.catalog import Selection

    plan = Selection(
        source="tencent",
        datasets=["日线"],
        markets=["HK"],
        symbols=["HK.00700"],
        years=3,
    )
    with cfg.db() as db:
        schedules.update_task(db, "prices", collection=plan)
    return plan
