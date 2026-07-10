from sqlalchemy.ext.asyncio import (AsyncSession , async_sessionmaker , create_async_engine)
from sqlalchemy.orm import DeclarativeBase
from packages.shared.config import config


class Base(DeclarativeBase): #base class for all orm models , every model inherits from this class
    pass

engine = create_async_engine(
    config.DATABASE_URL,
    echo = False,
)

SessionLocal = async_sessionmaker( #defines each session
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def get_session():
    async with SessionLocal() as session:
        yield session