"""Run against DATABASE_URL; never put a connection string in alembic.ini."""

import asyncio
from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.auth import models as auth_models  # noqa: F401
from app.db.models import Base
from app.db.session import db_config
from app.core.config import settings


def migrate(connection):
    context.configure(
        connection=connection, target_metadata=Base.metadata, compare_type=True
    )
    with context.begin_transaction():
        context.run_migrations()


async def main():
    if settings.environment == "production" and not db_config.is_postgres:
        raise RuntimeError("Production migrations require PostgreSQL")
    engine = create_async_engine(
        db_config.url,
        poolclass=NullPool,
        connect_args=db_config.pg_args,
        hide_parameters=True,
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


asyncio.run(main())
