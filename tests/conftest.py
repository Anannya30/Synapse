import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import pytest_asyncio
from sqlalchemy.pool import NullPool
from packages.shared.config import config
from packages.runtime.database import _json_serializer
from sqlalchemy.ext.asyncio import AsyncSession , async_sessionmaker , create_async_engine

@pytest_asyncio.fixture
async def db_session():
    test_engine = create_async_engine(
        config.async_database_url,
        echo=False,
        poolclass=NullPool,
    )
    TestSessionLocal = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    session = TestSessionLocal()
    try:
        yield session
    finally:
        try:
            await session.close()
        except Exception:
            pass
        try:
            await test_engine.dispose()
        except Exception:
            pass


@pytest_asyncio.fixture
async def session_factory():
    test_engine = create_async_engine(
        config.async_database_url,
        echo=False,
        poolclass=NullPool,
        json_serializer=_json_serializer,
    )
    factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    try:
        yield factory
    finally:
        await test_engine.dispose()