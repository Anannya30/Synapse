"""Caller owns the transaction. Use one AsyncSession per independent task."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from packages.runtime.integration_service import (
    DuplicateIntegrationError,
    IntegrationNotFoundError,
    Status,
    metadata_for_storage,
    provider_name,
    validate_transition,
)
from packages.runtime.models import UserIntegration


def validate_owner(user_id: str) -> None:
    if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 200:
        raise ValueError("Invalid owner")


def owned(user_id: str) -> Select[tuple[UserIntegration]]:
    validate_owner(user_id)
    return select(UserIntegration).where(UserIntegration.user_id == user_id)


def by_id(user_id: str, integration_id: UUID) -> Select[tuple[UserIntegration]]:
    if not isinstance(integration_id, UUID):
        raise ValueError("Invalid integration id")
    return owned(user_id).where(UserIntegration.id == integration_id)


class IntegrationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_integration(
        self,
        user_id: str,
        provider: str,
        *,
        provider_metadata: dict[str, object] | None = None,
    ) -> UserIntegration:
        validate_owner(user_id)
        stmt = (
            insert(UserIntegration)
            .values(
                user_id=user_id,
                provider=provider_name(provider),
                provider_metadata=metadata_for_storage(provider_metadata),
            )
            .on_conflict_do_nothing(constraint="uq_user_integrations_owner_provider")
            .returning(UserIntegration)
        )
        row = await self.session.scalar(stmt)
        if row is None:
            raise DuplicateIntegrationError("Integration already exists")
        return row

    async def get_by_id(
        self, user_id: str, integration_id: UUID
    ) -> UserIntegration | None:
        return await self.session.scalar(
            by_id(user_id, integration_id).execution_options(populate_existing=True)
        )

    async def get_by_provider(
        self, user_id: str, provider: str
    ) -> UserIntegration | None:
        return await self.session.scalar(
            owned(user_id)
            .where(UserIntegration.provider == provider_name(provider))
            .execution_options(populate_existing=True)
        )

    async def list_for_user(self, user_id: str) -> list[UserIntegration]:
        rows = await self.session.scalars(
            owned(user_id)
            .order_by(UserIntegration.created_at, UserIntegration.id)
            .execution_options(populate_existing=True)
        )
        return list(rows)

    async def update_integration(
        self,
        user_id: str,
        integration_id: UUID,
        *,
        status: Status | None = None,
        provider_metadata: dict[str, object] | None = None,
    ) -> UserIntegration:
        return await self._change(
            user_id, integration_id, status, provider_metadata, verified=False
        )

    async def record_verified_connection(
        self, user_id: str, integration_id: UUID
    ) -> UserIntegration:
        """Reserved for trusted verification code. Called after provider access checks."""
        return await self._change(
            user_id, integration_id, Status.ACTIVE, None, verified=True
        )

    async def disconnect_integration(
        self, user_id: str, integration_id: UUID
    ) -> UserIntegration:
        return await self.update_integration(
            user_id, integration_id, status=Status.DISCONNECTED
        )

    async def _change(
        self,
        user_id: str,
        integration_id: UUID,
        status: Status | None,
        data: dict[str, object] | None,
        *,
        verified: bool,
    ) -> UserIntegration:
        metadata = metadata_for_storage(data) if data is not None else None
        stmt = (
            by_id(user_id, integration_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        row = await self.session.scalar(stmt)
        if row is None:
            raise IntegrationNotFoundError()
        if status is not None and not (status == row.status == Status.DISCONNECTED):
            validate_transition(row.status, status, verified=verified)
            row.status = status
            if status == Status.ACTIVE:
                row.connected_at = datetime.now(UTC)
            if status == Status.DISCONNECTED:
                row.disconnected_at = datetime.now(UTC)
            if status == Status.PENDING:
                row.connected_at = row.disconnected_at = None
        if metadata is not None:
            row.provider_metadata = metadata
        if self.session.is_modified(row):
            await self.session.flush()
            await self.session.refresh(row, attribute_names=["updated_at"])
        return row
