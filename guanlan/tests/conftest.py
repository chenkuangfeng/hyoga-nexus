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
def cfg(monkeypatch):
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
