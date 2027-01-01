"""独立部署配置。数据库地址不使用 Nexus 或 libpq 默认连接。"""

from pathlib import Path
from typing import TYPE_CHECKING

from psycopg.rows import dict_row
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from .warehouse import WarehouseConnection


class Settings(BaseSettings):
    """地址和加密主密钥仅由部署方提供。"""

    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="GUANLAN_", extra="ignore"
    )
    database_url: str = Field(pattern="^postgresql://", repr=False)
    inbox: str = "inbox"
    warehouse_dir: Path = Path("data/warehouse")
    master_key: SecretStr | None = None
    secure_cookie: bool = False
    worker_enabled: bool = True
    scheduler_enabled: bool = True
    dragon_model: str = ""
    worker_concurrency: int = Field(default=1, ge=1, le=8)
    tushare_daily_batch_size: int = Field(default=32, ge=1, le=5500)

    min_free_mb: int = Field(default=512, ge=0)
    job_detail_days: int = Field(default=7, ge=0)

    def db(self) -> "WarehouseConnection":
        """返回按事务使用的连接，离开上下文自动提交或回滚。"""
        from .warehouse import WarehouseConnection

        db = WarehouseConnection.connect(self.database_url, row_factory=dict_row, connect_timeout=5)
        db.warehouse = self.warehouse_dir.resolve()
        return db
