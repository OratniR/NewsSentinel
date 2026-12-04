import asyncio

from sqlmodel import select
from src.database import async_session
from src.models import Monitor


async def inspect_monitors():
    async with async_session() as session:
        result = await session.exec(select(Monitor))
        monitors = result.all()
        for m in monitors:
            print(
                f"ID: {m.id}, Name: {m.name}, Min Score: {m.min_score}, Type: {type(m.min_score)}"
            )


if __name__ == "__main__":
    asyncio.run(inspect_monitors())
