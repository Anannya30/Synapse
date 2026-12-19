"""Process-local tokens for internal callers only. No workflow or HTTP consumer."""

import asyncio
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from packages.runtime.database import SessionLocal
from packages.runtime.github_client import (
    GitHub,
    GitHubError,
    InstallationToken,
    InstallationUnavailable,
)
from packages.runtime.integration_repository import IntegrationRepository, owned
from packages.runtime.integration_service import Status
from packages.runtime.models import UserIntegration

Key = tuple[str, UUID, str, datetime]


class InstallationTokens:
    def __init__(self, factory: async_sessionmaker[AsyncSession] = SessionLocal):
        self.factory = factory
        self.cache: OrderedDict[Key, InstallationToken] = OrderedDict()
        self.locks = [asyncio.Lock() for _ in range(64)]

    def invalidate(self, owner: str) -> None:
        for k in list(self.cache):
            if k[0] == owner:
                del self.cache[k]

    async def current(self, owner: str) -> Key:
        async with self.factory() as db:
            row = await IntegrationRepository(db).get_by_provider(owner, "github")
            if (
                not row
                or row.status != Status.ACTIVE
                or not row.installation_id
                or not row.installation_id.isdecimal()
                or not row.connected_at
                or not row.provider_account_id
            ):
                raise InstallationUnavailable()
            return owner, row.id, row.installation_id, row.connected_at

    async def get(self, owner: str, github: GitHub) -> str:
        async with self.locks[hash(owner) % len(self.locks)]:
            try:
                key = await self.current(owner)
                installation = int(key[2])
                try:
                    # Fail closed even on a cache hit if the installation is stale.
                    await github.verify(installation)
                    value = self.cache.get(key)
                    if value is None or value.expires_at <= datetime.now(
                        UTC
                    ) + timedelta(seconds=60):
                        value = await github.mint(installation)
                except InstallationUnavailable:
                    async with self.factory.begin() as db:
                        row = await db.scalar(
                            owned(owner)
                            .where(UserIntegration.id == key[1])
                            .with_for_update()
                        )
                        if (
                            row
                            and row.status == Status.ACTIVE
                            and row.connected_at == key[3]
                        ):
                            await IntegrationRepository(db).update_integration(
                                owner, row.id, status=Status.ERROR
                            )
                    raise
                if await self.current(owner) != key:
                    raise InstallationUnavailable()
                self.invalidate(owner)
                self.cache[key] = value
                if len(self.cache) > 256:
                    self.cache.popitem(last=False)
                return value.token.get_secret_value()
            except GitHubError:
                self.invalidate(owner)
                raise


tokens = InstallationTokens()
