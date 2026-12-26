"""独立部署配置。数据库地址不使用 Nexus 或 libpq 默认连接。"""

from psycopg import Connection, connect
from psycopg.rows import dict_row
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """地址和加密主密钥仅由部署方提供。"""

    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="GUANLAN_", extra="ignore"
    )
    database_url: str = Field(pattern="^postgresql://", repr=False)
    inbox: str = "inbox"
    master_key: SecretStr | None = None
    secure_cookie: bool = False
    worker_enabled: bool = True
    scheduler_enabled: bool = True
    worker_concurrency: int = Field(default=1, ge=1, le=8)

    def db(self) -> Connection:
        """返回按事务使用的连接，离开上下文自动提交或回滚。"""
        return connect(self.database_url, row_factory=dict_row, connect_timeout=5)

    # 订阅预算只约束新增研究需求，原有自选和公共任务沿用原配置。
    research_budget_gb: float = Field(default=300, gt=0)
    research_reserve_gb: float = Field(default=50, ge=0)
    research_volume: str = "."
