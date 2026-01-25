from sqlmodel import SQLModel, create_engine
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker
import os
from ..domain.models import Monitor, NotificationLog, Setting

# Default to local sqlite file if not specified
DB_URL = os.getenv("DB_URL", "sqlite+aiosqlite:///news_sentinel.db")

engine = create_async_engine(DB_URL, echo=False)

async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db():
    async with engine.begin() as conn:
        # await conn.run_sync(SQLModel.metadata.drop_all)
        await conn.run_sync(SQLModel.metadata.create_all)
