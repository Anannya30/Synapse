import pytest_asyncio
from packages.runtime.database import SessionLocal

@pytest_asyncio.fixture(loop_scope="session")
async def db_session():
    async with SessionLocal() as session:
        yield session
        await session.rollback()