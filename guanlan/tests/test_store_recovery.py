"""模拟清库后丢失 parquet_store 的文件读取与保护边界。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from shutil import copytree
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.market.windows import ZONE
from guanlan.warehouse import vacuum
from test_dragon import seed


def test_empty_store(cfg):
    with cfg.db() as db:
        db.execute("DELETE FROM parquet_store")
    barrier = Barrier(2)

    def read(_):
        with cfg.db() as db:
            barrier.wait(timeout=10)
            assert not db.facts("daily_bar", "SELECT * FROM daily_bar")
            return db.execute("SELECT id FROM parquet_store").fetchone()["id"]

    with ThreadPoolExecutor(2) as pool:
        assert len(set(pool.map(read, range(2)))) == 1
    with cfg.db() as db:
        assert len(db.execute("SELECT id FROM parquet_store").fetchall()) == 1


def test_dragon_store(cfg):
    day = datetime.now(ZONE).date() - timedelta(days=1)
    with cfg.db() as db:
        seed(db, day)
        key = db.execute("SELECT id FROM parquet_store").fetchone()["id"]
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as client:
        client.headers["X-Guanlan"] = "1"
        assert client.post("login", json={"password": "test-password"}).is_success
        for path, field in [
            ("dragon/radar", "rows"),
            (f"overview?section=profiles&market=SH&day={day}&window=20", "profiles"),
        ]:
            with cfg.db() as db:
                db.execute("DELETE FROM parquet_store")
            response = client.get(path)
            assert response.status_code == 200 and response.json()[field]
            with cfg.db() as db:
                assert (
                    db.execute("SELECT id FROM parquet_store").fetchone()["id"] == key
                )

    with cfg.db() as db:
        db.execute("DELETE FROM parquet_store")
    with pytest.raises(RuntimeError, match="parquet_store_unresolved"), cfg.db() as db:
        vacuum(db)
    root = cfg.warehouse_dir / key
    other = cfg.warehouse_dir / ("1" * 32)
    copytree(root, other)
    with pytest.raises(RuntimeError, match="parquet_store_unresolved"), cfg.db() as db:
        db.facts("daily_bar", "SELECT * FROM daily_bar")
    other.rename(cfg.warehouse_dir / "ignored")
    path = next(root.rglob("*.parquet"))
    path.write_bytes(bytes(path.stat().st_size))
    with pytest.raises(RuntimeError, match="parquet_store_unresolved"), cfg.db() as db:
        db.facts("daily_bar", "SELECT * FROM daily_bar")
    with cfg.db() as db:
        assert not db.execute("SELECT id FROM parquet_store").fetchall()
        assert db.execute("SELECT file_id FROM parquet_file").fetchone()
