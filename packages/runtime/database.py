import json
import os 
from sqlalchemy.ext.asyncio import (AsyncSession , async_sessionmaker , create_async_engine)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase): #base class for all orm models , every model inherits from this class
    pass

def _json_default(obj): #tool results (e.g. mcp CallToolResult) are pydantic objects, not plain dicts
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if hasattr(obj, "dict"):
        return obj.dict()
    return str(obj)

def _json_serializer(obj):
    return json.dumps(obj, default=_json_default)

url = os.getenv("DATABASE_URL", "").replace(
    "postgresql://", "postgresql+asyncpg://"
).replace(
    "sslmode=require", "ssl=require"
)
engine = create_async_engine(
    url,
    echo = False,
    json_serializer=_json_serializer,
)

SessionLocal = async_sessionmaker( #defines each session
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def get_session():
    async with SessionLocal() as session:
        yield session