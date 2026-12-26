"""观澜独立迁移，连接只从本项目配置取得。"""

from alembic import context
from guanlan.config import Settings
from sqlalchemy import create_engine

with create_engine(
    Settings().database_url.replace("postgresql://", "postgresql+psycopg://", 1)
).connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
