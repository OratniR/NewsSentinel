import os
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

# Default to local sqlite file if not specified
DB_URL = os.getenv("DB_URL", "sqlite+aiosqlite:///news_sentinel.db")


def attach_sqlite_foreign_keys(target_engine: AsyncEngine) -> None:
    """Enable SQLite foreign key constraint enforcement on every connection."""
    if not str(target_engine.url).startswith("sqlite"):
        return

    @event.listens_for(target_engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


engine = create_async_engine(DB_URL, echo=False)
attach_sqlite_foreign_keys(engine)

async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)  # type: ignore[call-overload]


async def init_db() -> None:
    # Ensure all SQLModel table definitions are registered on metadata.
    import src.domain.models

    _ = src.domain.models
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
