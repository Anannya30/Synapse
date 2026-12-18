from collections.abc import AsyncIterator
from datetime import datetime
from uuid import UUID

from asyncpg import PostgresError  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from packages.runtime.database import get_session
from packages.runtime.integration_repository import IntegrationRepository
from packages.runtime.integration_service import Status
from services.api.auth import require_user

router = APIRouter(prefix="/integrations", tags=["integrations"])


class IntegrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    provider: str
    status: Status
    created_at: datetime
    updated_at: datetime
    connected_at: datetime | None
    disconnected_at: datetime | None


class IntegrationListResponse(BaseModel):
    integrations: list[IntegrationResponse]


async def repository(
    session: AsyncSession = Depends(get_session),
) -> AsyncIterator[IntegrationRepository]:
    try:
        yield IntegrationRepository(session)
    except (SQLAlchemyError, PostgresError, OSError):
        raise HTTPException(503, "Integration storage unavailable") from None


@router.get("")
async def list_integrations(
    user_id: str = Depends(require_user),
    repo: IntegrationRepository = Depends(repository),
) -> IntegrationListResponse:
    rows = await repo.list_for_user(user_id)
    return IntegrationListResponse(
        integrations=[IntegrationResponse.model_validate(row) for row in rows]
    )


@router.get("/{integration_id}")
async def get_integration(
    integration_id: UUID,
    user_id: str = Depends(require_user),
    repo: IntegrationRepository = Depends(repository),
) -> IntegrationResponse:
    row = await repo.get_by_id(user_id, integration_id)
    if row is None:
        raise HTTPException(404, "Integration not found")
    return IntegrationResponse.model_validate(row)
